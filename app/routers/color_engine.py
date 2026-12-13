"""M2 现代色貌、感知 GMA、跨媒介软打样与 DeviceLink / .cube 3D LUT 路由。"""

from __future__ import annotations

import base64
from typing import Any, Optional

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..algorithms.appearance import (
    WHITE_POINT_XYZ100,
    adapt_xyz_bradford,
    cam16_ucs_to_xyz,
    cross_media_adapt_xyz,
    lab_d50_to_xyz100,
    list_viewing_presets,
    resolve_viewing_condition,
    rgb_to_xyz100,
    viewing_condition_from_display,
    xyz100_to_lab_d50,
    xyz_d65_to_oklab,
    xyz_to_cam16,
    xyz_to_jzazbz,
)
from ..algorithms.gma import GMA_LABELS, SUPPORTED_GMAS, evaluate_gma_comparison
from ..models.schemas import MAX_B64_CHARS
from ..services.devicelink import (
    SUPPORTED_CUBE_MODES,
    SUPPORTED_CUBE_SIZES,
    SUPPORTED_INPUT_SPACES,
    export_cube_lut,
    get_cached_process_gbd,
    softproof_and_convert_image,
)
from ..services.displays import DisplayStore
from ..services.flywheel import (
    SUPPORTED_RESIDUAL_MODES,
    FlywheelStore,
    extract_patches_from_cgats,
    extract_patches_from_session,
    recommend_active_patches,
)
from ..services.lifecycle import archived_detail, is_archived
from ..services.measurements import MeasurementStore
from ..services.processes import ProcessStore
from ..services.separation import GCR_LABELS, SUPPORTED_GCR_STRATEGIES
from ._http import content_disposition, read_icc_or_409

router = APIRouter(prefix="/api/engine", tags=["color-engine"])

_processes = ProcessStore()
_displays = DisplayStore()
_flywheels = FlywheelStore()
_measurements = MeasurementStore()


def _ensure_active(proc: dict) -> None:
    if is_archived(proc):
        raise HTTPException(409, detail=archived_detail())


def _resolve_proof_vc(display_id: str, fallback_vc: Any) -> Any:
    """若指定了显示器档案 id 或存在激活显示器，则派生实测显示器观察条件。"""
    if display_id:
        doc = _displays.get(display_id)
        if doc is not None:
            return viewing_condition_from_display(doc)
    return fallback_vc


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------


class AppearanceRequest(BaseModel):
    lab_d50: Optional[tuple[float, float, float]] = Field(None, description="PCS D50 CIELAB [L, a, b]")
    xyz100: Optional[tuple[float, float, float]] = Field(None, description="CIE XYZ（Y=100 标度）")
    rgb: Optional[tuple[float, float, float]] = Field(None, description="标准 RGB（0–1 或 0–255）")
    rgb_space: str = Field("srgb", description="当提供 rgb 时的源空间（srgb/dci-p3/adobe-rgb/rec2020/prophoto）")
    src_vc: Any = Field("display_srgb_d65", description="源观察条件（预设名或参数字典）")
    dst_vc: Any = Field("print_booth_d50", description="跨媒介目标观察条件（预设名或参数字典）")
    reference_white_nits: float = Field(203.0, gt=1.0, le=10000.0, description="JzAzBz 漫反射白亮度 cd/m²")


class GmaCompareRequest(BaseModel):
    process_id: str
    labs: Optional[list[tuple[float, float, float]]] = Field(
        None, max_length=256, description="待测 D50 Lab 列表；省略时使用默认广色域评测色组"
    )
    probe_space: str = Field("dci-p3", description="省略 labs 时生成默认评测色组的源 RGB 空间")
    dst_vc: Any = Field("print_booth_d50", description="目标印刷观察条件")
    intent: str = Field("relative", description="ICC 色域意图：relative / absolute")
    use_flywheel: bool = Field(True, description="是否启用该工艺已激活的 M3 生产校准飞轮")


class CubeExportRequest(BaseModel):
    process_id: str = Field(..., description="目标输出工艺 id")
    src_space: str = Field("srgb", description="输入标准色彩空间（如 srgb / dci-p3 / adobe-rgb / pq-rec2020）")
    src_process_id: Optional[str] = Field(None, description="可选：绑定工艺库中某个 3 通道 RGB 工艺作为输入设备 ICC")
    src_vc: Any = Field("display_srgb_d65", description="输入设备观察条件")
    dst_vc: Any = Field("print_booth_d50", description="印刷品观色条件")
    proof_vc: Any = Field(None, description="可选：软打样监视器观察条件（缺省继承 src_vc 或由 display_id 派生）")
    display_id: str = Field("", description="可选：绑定 DisplayStore 显示器档案派生实测软打样观察条件")
    proof_display_space: str = Field("srgb", description="软打样监视器 RGB 空间（srgb / dci-p3）")
    gma: str = Field("cam16_ucs", description="感知 GMA：hpmin_de / cusp / sgck / cam16_ucs")
    grid_size: int = Field(17, description="3D LUT 网格尺寸（9 / 17 / 33）")
    mode: str = Field("softproof_rgb", description="softproof_rgb（含印刷机往返）或 gma_pcs_rgb（纯 GMA）")
    tac_limit: Optional[float] = Field(None, ge=0.0, le=400.0, description="可选 CMYK 总墨量上限 %")
    hdr_max_nits: float = Field(1000.0, gt=100.0, le=10000.0, description="pq-rec2020 源峰值亮度")
    use_flywheel: bool = Field(True, description="是否启用激活的 M3 生产校准飞轮")
    download: bool = Field(False, description="True 直接返回 .cube 附件流，False 返回 JSON（含 stats 与 cube_text）")


class EngineSoftproofRequest(BaseModel):
    image_b64: str = Field(..., max_length=MAX_B64_CHARS)
    process_id: str
    src_space: str = Field("srgb", description="源空间（图像无嵌入 ICC 时使用）")
    src_vc: Any = Field("display_srgb_d65")
    dst_vc: Any = Field("print_booth_d50")
    display_id: str = Field("", description="可选显示器档案 id（同步返回软打样门禁并派生观察条件）")
    proof_display_space: str = Field("srgb")
    gma: str = Field("cam16_ucs")
    grid_size: int = Field(17)
    tac_limit: Optional[float] = Field(None, ge=0.0, le=400.0)
    oog_threshold_ucs: float = Field(3.0, gt=0.0, le=50.0)
    hdr_max_nits: float = Field(1000.0, gt=100.0, le=10000.0)
    use_flywheel: bool = Field(True, description="是否启用激活的 M3 生产校准飞轮")


class FlywheelPatchInput(BaseModel):
    device: list[float] = Field(..., description="设备通道值（0–1 或 0–100%）")
    lab: tuple[float, float, float] = Field(..., description="实测 D50 CIELAB [L, a, b]")
    label: str = ""


class FlywheelFitRequest(BaseModel):
    process_id: str
    session_id: str = Field("", description="可选：直接消费可信测量会话中的 verified 色块")
    cgats_text: str = Field("", description="可选：直接传入原始 CGATS.17 文本")
    patches: Optional[list[FlywheelPatchInput]] = Field(None, description="可选：直接传入色块数组")
    residual_mode: str = Field("gpr", description="第 3 层残差模型：gpr / tps / none")
    merge_existing: bool = Field(True, description="True 增量合并历史实测（v1→v2→v3）；False 全新重建")
    device_scale: str = Field("auto", description="设备值标度：auto / percent / unit / 255")


class ActivePatchesRequest(BaseModel):
    n_patches: int = Field(12, ge=1, le=64)
    tac_limit: float = Field(300.0, ge=100.0, le=400.0)
    min_spacing: float = Field(0.08, ge=0.01, le=0.5)


# ---------------------------------------------------------------------------
# 路由端点
# ---------------------------------------------------------------------------


@router.get("/viewing-conditions")
def list_engine_capabilities():
    """列出全部观察条件预设、当前激活显示器派生条件、GMA 与 GCR 能力目录。"""
    active_disp = _displays.active()
    active_vc = viewing_condition_from_display(active_disp).to_dict() if active_disp else None
    return {
        "viewing_presets": list_viewing_presets(),
        "active_display_viewing": active_vc,
        "gma_methods": [{"id": k, "label": GMA_LABELS[k]} for k in SUPPORTED_GMAS],
        "gcr_strategies": [{"id": k, "label": GCR_LABELS[k]} for k in SUPPORTED_GCR_STRATEGIES],
        "input_spaces": list(SUPPORTED_INPUT_SPACES),
        "cube_sizes": list(SUPPORTED_CUBE_SIZES),
        "cube_modes": list(SUPPORTED_CUBE_MODES),
        "residual_modes": list(SUPPORTED_RESIDUAL_MODES),
    }


@router.post("/appearance")
def evaluate_appearance(req: AppearanceRequest):
    """计算单个颜色的 CIECAM16 / CAM16-UCS / JzAzBz / Oklab 与跨媒介外观迁移结果。"""
    try:
        vc_s = resolve_viewing_condition(req.src_vc)
        vc_d = resolve_viewing_condition(req.dst_vc)

        if req.xyz100 is not None:
            xyz_src = np.asarray(req.xyz100, dtype=np.float64)
            xyz_d50 = adapt_xyz_bradford(xyz_src, vc_s.white_xyz_array, WHITE_POINT_XYZ100["D50"])
            lab_d50_out = [round(float(v), 3) for v in xyz100_to_lab_d50(xyz_d50)]
            xyz_d65 = adapt_xyz_bradford(xyz_src, vc_s.white_xyz_array, WHITE_POINT_XYZ100["D65"])
        elif req.lab_d50 is not None:
            lab_d50_out = [float(v) for v in req.lab_d50]
            xyz_d50 = lab_d50_to_xyz100(np.asarray(req.lab_d50, dtype=np.float64))
            xyz_src = adapt_xyz_bradford(xyz_d50, WHITE_POINT_XYZ100["D50"], vc_s.white_xyz_array)
            xyz_d65 = adapt_xyz_bradford(xyz_d50, WHITE_POINT_XYZ100["D50"], WHITE_POINT_XYZ100["D65"])
        elif req.rgb is not None:
            arr = np.asarray(req.rgb, dtype=np.float64)
            if float(np.max(arr)) > 1.0 + 1e-6:
                arr = arr / 255.0
            xyz_native, illum = rgb_to_xyz100(arr, req.rgb_space)
            native_w = WHITE_POINT_XYZ100[illum]
            xyz_d50 = adapt_xyz_bradford(xyz_native, native_w, WHITE_POINT_XYZ100["D50"])
            lab_d50_out = [round(float(v), 3) for v in xyz100_to_lab_d50(xyz_d50)]
            xyz_src = adapt_xyz_bradford(xyz_native, native_w, vc_s.white_xyz_array)
            xyz_d65 = adapt_xyz_bradford(xyz_native, native_w, WHITE_POINT_XYZ100["D65"])
        else:
            raise ValueError("必须提供 lab_d50 / xyz100 / rgb 之一")

        cam = xyz_to_cam16(xyz_src, vc_s)
        xyz_adapted = cross_media_adapt_xyz(xyz_src, vc_s, vc_d)
        xyz_adapted_d50 = adapt_xyz_bradford(xyz_adapted, vc_d.white_xyz_array, WHITE_POINT_XYZ100["D50"])
        lab_adapted_d50 = xyz100_to_lab_d50(xyz_adapted_d50)

        jz = xyz_to_jzazbz(xyz_d65, reference_white_nits=req.reference_white_nits)
        ok = xyz_d65_to_oklab(xyz_d65)
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e

    return {
        "src_viewing": vc_s.to_dict(),
        "dst_viewing": vc_d.to_dict(),
        "lab_d50": lab_d50_out,
        "xyz100_src": [round(float(v), 4) for v in xyz_src],
        "cam16": {
            "J": round(float(cam["J"]), 4),
            "C": round(float(cam["C"]), 4),
            "h": round(float(cam["h"]), 4),
            "Q": round(float(cam["Q"]), 4),
            "M": round(float(cam["M"]), 4),
            "s": round(float(cam["s"]), 4),
        },
        "cam16_ucs": [round(float(v), 4) for v in cam["ucs"]],
        "jzazbz": [round(float(v), 6) for v in jz],
        "oklab": [round(float(v), 6) for v in ok],
        "cross_media": {
            "xyz100_dst": [round(float(v), 4) for v in xyz_adapted],
            "lab_d50_dst": [round(float(v), 3) for v in lab_adapted_d50],
        },
    }


@router.post("/gma/compare")
def compare_gmas(req: GmaCompareRequest):
    """在目标印刷工艺非凸色域上横向量化对比四种感知 GMA（HPMINDE / CUSP / SGCK / CAM16-UCS）。"""
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    icc_bytes = read_icc_or_409(_processes, req.process_id)
    fw_model = (
        _flywheels.load_model(req.process_id, icc_bytes, proc["icc_meta"]["device_space"], proc["icc_sha256"])
        if req.use_flywheel
        else None
    )
    try:
        gbd = get_cached_process_gbd(
            icc_bytes,
            proc["icc_meta"]["device_space"],
            vc=req.dst_vc,
            intent=req.intent,
            flywheel_model=fw_model,
        )
        if req.labs:
            labs = np.asarray(req.labs, dtype=np.float64)
        else:
            # 默认评测色组：源空间 27 立方体格点 + 典型人像肤色与中性暖灰（共 30 组）
            cube = np.array(
                [[r, g, b] for r in (0.0, 0.5, 1.0) for g in (0.0, 0.5, 1.0) for b in (0.0, 0.5, 1.0)],
                dtype=np.float64,
            )
            extras = np.array([[0.82, 0.65, 0.55], [0.70, 0.50, 0.40], [0.30, 0.55, 0.78]], dtype=np.float64)
            rgb_pts = np.vstack([cube, extras])
            xyz_n, illum = rgb_to_xyz100(rgb_pts, req.probe_space)
            xyz_d50 = adapt_xyz_bradford(xyz_n, WHITE_POINT_XYZ100[illum], WHITE_POINT_XYZ100["D50"])
            labs = xyz100_to_lab_d50(xyz_d50)

        comparison = evaluate_gma_comparison(labs, gbd, vc=req.dst_vc)
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e

    return {
        "process_id": req.process_id,
        "process_name": proc["name"],
        "device_space": proc["icc_meta"]["device_space"],
        **comparison,
    }


@router.post("/devicelink/cube")
def generate_cube_lut(req: CubeExportRequest):
    """生成并导出输入设备 → 目标印刷工艺的工业标准 Adobe .cube 3D LUT。"""
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "目标工艺不存在")
    _ensure_active(proc)
    dst_icc = read_icc_or_409(_processes, req.process_id)

    src_icc: bytes | None = None
    if req.src_process_id:
        src_proc = _processes.get(req.src_process_id)
        if not src_proc:
            raise HTTPException(404, "源输入工艺不存在")
        if src_proc["icc_meta"]["channels"] != 3:
            raise HTTPException(422, "3D .cube LUT 的输入设备工艺须为 3 通道 RGB ICC")
        src_icc = read_icc_or_409(_processes, req.src_process_id)

    proof_vc = req.proof_vc if req.proof_vc is not None else _resolve_proof_vc(req.display_id, req.src_vc)
    fw_model = (
        _flywheels.load_model(req.process_id, dst_icc, proc["icc_meta"]["device_space"], proc["icc_sha256"])
        if req.use_flywheel
        else None
    )

    try:
        out = export_cube_lut(
            dst_icc,
            proc["icc_meta"]["device_space"],
            process_name=proc["name"],
            src_space=req.src_space,
            src_icc_bytes=src_icc,
            src_vc=req.src_vc,
            dst_vc=req.dst_vc,
            proof_vc=proof_vc,
            proof_display_space=req.proof_display_space,
            gma=req.gma,  # type: ignore[arg-type]
            grid_size=req.grid_size,
            mode=req.mode,
            tac_limit=req.tac_limit,
            hdr_max_nits=req.hdr_max_nits,
            flywheel_model=fw_model,
        )
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e

    if req.download:
        return Response(
            content=out["cube_text"].encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": content_disposition(out["filename"], fallback=out["filename"])},
        )
    return {
        "process_id": req.process_id,
        "process_name": proc["name"],
        **out,
    }


def _decode_b64_image(data_b64: str) -> bytes:
    if data_b64.startswith("data:"):
        if "," not in data_b64:
            raise HTTPException(400, "无效的 data URI 编码")
        data_b64 = data_b64.split(",", 1)[1]
    try:
        return base64.b64decode(data_b64)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, "无效的 base64 图像数据") from e


@router.post("/softproof")
def run_cross_media_softproof(req: EngineSoftproofRequest):
    """跨媒介 CAM16-UCS + SMGBD GMA 软打样与高速 DeviceLink 分色转换。"""
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    _ensure_active(proc)
    image_bytes = _decode_b64_image(req.image_b64)
    icc_bytes = read_icc_or_409(_processes, req.process_id)
    proof_vc = _resolve_proof_vc(req.display_id, req.src_vc)
    fw_model = (
        _flywheels.load_model(req.process_id, icc_bytes, proc["icc_meta"]["device_space"], proc["icc_sha256"])
        if req.use_flywheel
        else None
    )

    try:
        res = softproof_and_convert_image(
            image_bytes,
            icc_bytes,
            proc["icc_meta"]["device_space"],
            src_space=req.src_space,
            src_vc=req.src_vc,
            dst_vc=req.dst_vc,
            proof_vc=proof_vc,
            proof_display_space=req.proof_display_space,
            gma=req.gma,  # type: ignore[arg-type]
            grid_size=req.grid_size,
            tac_limit=req.tac_limit,
            oog_threshold_ucs=req.oog_threshold_ucs,
            hdr_max_nits=req.hdr_max_nits,
            flywheel_model=fw_model,
        )
        res["softproof"] = _displays.softproof_status(req.display_id)
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e
    return res


# ---------------------------------------------------------------------------
# M3 生产数据驱动小样本闭环飞轮路由（SCCA + 1D + 4D GPR/TPS + 主动采样）
# ---------------------------------------------------------------------------


def _flywheel_summary(doc: dict[str, Any]) -> dict[str, Any]:
    """裁剪大矩阵权重，返回前端/调用方可消费的结构化飞轮摘要。"""
    scca = doc.get("scca") or {}
    curves = doc.get("curves_1d") or {}
    res = doc.get("residual") or {}
    return {
        "process_id": doc.get("process_id", ""),
        "icc_sha256": doc.get("icc_sha256", ""),
        "device_space": doc.get("device_space", ""),
        "version": int(doc.get("version", 1)),
        "fingerprint": doc.get("fingerprint", ""),
        "n_unique": int(doc.get("n_unique", 0)),
        "fitted_at": doc.get("fitted_at", ""),
        "metrics": doc.get("metrics") or {},
        "scca": {
            "enabled": bool(scca.get("enabled")),
            "ref_white_lab": scca.get("ref_white_lab"),
            "meas_white_lab": scca.get("meas_white_lab"),
            "white_shift_de00": scca.get("white_shift_de00"),
            "black_source": scca.get("black_source"),
        },
        "curves_1d": {
            "enabled": bool(curves.get("enabled")),
            "channels": [
                {
                    "channel": c.get("channel"),
                    "enabled": bool(c.get("enabled")),
                    "n_ramp": c.get("n_ramp", 0),
                    "max_shift_pct": c.get("max_shift_pct"),
                    "curve_21": c.get("curve_21"),
                }
                for c in (curves.get("channels") or [])
            ],
        },
        "residual": {
            "enabled": bool(res.get("enabled")),
            "mode": res.get("mode", doc.get("residual_mode", "gpr")),
            "loocv_rmse": res.get("loocv_rmse"),
            "zero_rmse": res.get("zero_rmse"),
            "length_scale": res.get("length_scale"),
            "noise_ratio": res.get("noise_ratio"),
            "reason": res.get("reason"),
        },
        "history": doc.get("history") or [],
    }


@router.get("/flywheel/{process_id}")
def get_flywheel_status(process_id: str):
    """查询工艺当前的 M3 生产校准飞轮状态、激活层级与迭代收敛历史。"""
    proc = _processes.get(process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    doc = _flywheels.get_active(process_id, proc["icc_sha256"])
    if doc is None:
        return {
            "process_id": process_id,
            "process_name": proc["name"],
            "active": False,
            "version": 0,
            "message": "该工艺尚未建立生产飞轮校准模型（导入 28–54 色块即可启用）",
        }
    return {
        "process_name": proc["name"],
        "active": True,
        **_flywheel_summary(doc),
    }


@router.post("/flywheel/fit")
def fit_process_flywheel(req: FlywheelFitRequest):
    """用可信测量会话 / CGATS.17 / 色块列表拟合或增量更新三层生产校准飞轮。"""
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    _ensure_active(proc)
    icc_bytes = read_icc_or_409(_processes, req.process_id)
    space = proc["icc_meta"]["device_space"]

    try:
        if req.session_id:
            session = _measurements.get_session(req.session_id)
            if session is None:
                raise HTTPException(404, "测量会话不存在")
            devs, labs = extract_patches_from_session(session, space, verified_only=True)
            source = f"session:{req.session_id}"
            scale = "auto"
        elif req.cgats_text.strip():
            devs, labs = extract_patches_from_cgats(req.cgats_text.encode("utf-8"), space)
            source = "cgats"
            scale = "auto"
        elif req.patches:
            devs = np.asarray([p.device for p in req.patches], dtype=np.float64)
            labs = np.asarray([p.lab for p in req.patches], dtype=np.float64)
            source = "patches"
            scale = req.device_scale
        else:
            raise ValueError("必须提供 session_id / cgats_text / patches 之一")

        saved, _model = _flywheels.fit_and_save(
            proc,
            icc_bytes,
            devs,
            labs,
            residual_mode=req.residual_mode,  # type: ignore[arg-type]
            merge_existing=req.merge_existing,
            device_scale=scale,
            source=source,
        )
    except HTTPException:
        raise
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e)) from e

    return {
        "process_name": proc["name"],
        "active": True,
        **_flywheel_summary(saved),
    }


@router.post("/flywheel/{process_id}/active-patches")
def get_active_sampling_patches(process_id: str, req: ActivePatchesRequest):
    """基于 GPR 后验不确定度与 Kriging Believer 序贯推荐下一轮待测增补色块。"""
    proc = _processes.get(process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    icc_bytes = read_icc_or_409(_processes, process_id)
    space = proc["icc_meta"]["device_space"]
    model = _flywheels.load_model(process_id, icc_bytes, space, proc["icc_sha256"])
    if model is None:
        # 尚未建飞轮时构造空先验模型，仍可推荐首轮覆盖色块
        from ..services.flywheel import CalibrationModel
        from ..services.processes import SPACE_CHANNELS
        from ..services.recipe import _build_forward

        ch = SPACE_CHANNELS.get(space, 3)
        model = CalibrationModel(_build_forward(icc_bytes, ch), ch, {"x_observed": []})

    rec = recommend_active_patches(
        model,
        n_patches=req.n_patches,
        tac_limit=req.tac_limit,
        min_spacing=req.min_spacing,
    )
    return {
        "process_id": process_id,
        "process_name": proc["name"],
        "flywheel_version": model.version if model.doc.get("version") else 0,
        **rec,
    }


@router.delete("/flywheel/{process_id}")
def reset_process_flywheel(process_id: str):
    """重置并清除该工艺的 M3 生产飞轮校准模型，回退至纯 ICC 基线。"""
    proc = _processes.get(process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在")
    _ensure_active(proc)
    deleted = _flywheels.reset(process_id)
    try:
        from ..services.devicelink import evict_devicelink_cache
        evict_devicelink_cache(proc["icc_sha256"])
    except Exception:  # noqa: BLE001
        pass
    return {"process_id": process_id, "reset": deleted}
