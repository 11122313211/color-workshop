"""输入设备 ↔ 输出设备直连映射、跨媒介软打样与 Adobe .cube 3D LUT 引擎（M2）。

面向印刷色彩工程的真实生产链路，将输入设备（设计/打样显示器、标准广色域 RGB、
HDR PQ 或自定义输入 ICC）与输出工艺（四色 CMYK 印刷机 / RGB 喷墨打样机 ICC）直接耦合：

1. **跨媒介色貌与感知 GMA 流水线**：
   ``Input RGB → XYZ_src(vc_src) → [可选 JzAzBz HDR 高光滚降] → CIECAM16 / CAM16-UCS``
   ``→ 非凸 SMGBD 感知色域映射 (HPMINDE / CUSP / SGCK / CAM16-UCS)``
   ``→ XYZ_dst(vc_dst) → PCS D50 Lab``
2. **输出直连分支**：
   - **DeviceLink 3D LUT（RGB → CMYK/RGB）**：基于 M1 float64 ``IccEvaluator``
     ``lab_to_device`` 与可选 TAC 约束局部修正构建 17³ 四面体查表，毫秒级完成整图分色；
   - **跨媒介软打样（Soft-Proofing）**：印刷输出经 ``vc_print → vc_display``
     CIECAM16 跨媒介迁移还原至打样显示器 RGB，并输出 CAM16-UCS 感知色域越界热图；
   - **工业标准 Adobe/Iridas ``.cube`` 3D LUT（17³ / 33³）导出与解析**：
     严格遵守 Cube LUT 1.0 规范（R 最快、G 次之、B 最慢），可直接导入 Photoshop、
     DaVinci Resolve 或校色盒执行高精度跨媒介软打样。
"""

from __future__ import annotations

import base64
import hashlib
import io
import threading
from collections import OrderedDict
from typing import Any, Final

import numpy as np
from PIL import Image

from ..algorithms.appearance import (
    WHITE_POINT_XYZ100,
    ViewingCondition,
    adapt_xyz_bradford,
    cam16_ucs_to_xyz,
    delta_e_cam16_ucs,
    hdr_to_sdr_rolloff_jzazbz,
    lab_d50_to_xyz100,
    resolve_viewing_condition,
    rgb_to_xyz100,
    xyz100_to_lab_d50,
    xyz100_to_rgb,
    xyz_to_cam16_ucs,
)
from ..algorithms.core import delta_e_batch
from ..algorithms.gma import (
    GMA_LABELS,
    SUPPORTED_GMAS,
    GamutBoundary,
    GmaMethod,
    build_process_gamut_boundary,
    gamut_map_ucs,
)
from .icc.eval import get_evaluator, interpolate_clut
from .processes import SPACE_CHANNELS
from .recipe import _build_forward
from .separation import _project_box_tac

__all__ = [
    "SUPPORTED_INPUT_SPACES",
    "SUPPORTED_CUBE_SIZES",
    "SUPPORTED_CUBE_MODES",
    "evict_devicelink_cache",
    "get_cached_process_gbd",
    "map_input_rgb_to_target",
    "build_devicelink_lut",
    "format_cube_lut",
    "parse_cube_lut",
    "apply_cube_lut_rgb",
    "export_cube_lut",
    "softproof_and_convert_image",
]

SUPPORTED_INPUT_SPACES: Final[tuple[str, ...]] = (
    "srgb",
    "dci-p3",
    "adobe-rgb",
    "rec2020",
    "prophoto",
    "pq-rec2020",
)
SUPPORTED_CUBE_SIZES: Final[tuple[int, ...]] = (9, 17, 33)
SUPPORTED_CUBE_MODES: Final[tuple[str, ...]] = ("softproof_rgb", "gma_pcs_rgb")

_CACHE_LOCK = threading.RLock()
_GBD_CACHE: OrderedDict[str, GamutBoundary] = OrderedDict()
_DL_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_CACHE_MAX = 24


def _sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _vc_fingerprint(vc: ViewingCondition) -> str:
    w = ",".join(f"{v:.2f}" for v in vc.white_xyz)
    return f"{vc.name}:{w}:{vc.adapting_luminance:.2f}:{vc.background_luminance:.1f}:{vc.surround}:{int(vc.discount_illuminant)}"


def evict_devicelink_cache(sha16: str) -> None:
    """按 ICC 内容哈希清理对应的 CAM16 SMGBD 与 DeviceLink 3D LUT 缓存。"""
    if not sha16:
        return
    with _CACHE_LOCK:
        for k in [key for key in _GBD_CACHE if key.startswith(f"{sha16}:")]:
            _GBD_CACHE.pop(k, None)
        for k in [key for key in _DL_CACHE if sha16 in key]:
            _DL_CACHE.pop(k, None)


def get_cached_process_gbd(
    icc_bytes: bytes,
    device_space: str,
    *,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    intent: str = "relative",
    flywheel_model=None,
) -> GamutBoundary:
    """获取或构建并缓存目标工艺（或激活的 M3 飞轮校准实机）在指定观察条件下的 CAM16-UCS 非凸 SMGBD。"""
    cond = resolve_viewing_condition(vc)
    fw_tag = f":fw:{flywheel_model.fingerprint}" if flywheel_model is not None else ""
    key = f"{_sha16(icc_bytes)}:{device_space}:{intent}:{_vc_fingerprint(cond)}{fw_tag}"
    with _CACHE_LOCK:
        hit = _GBD_CACHE.get(key)
        if hit is not None:
            _GBD_CACHE.move_to_end(key)
            return hit
    gbd = build_process_gamut_boundary(
        icc_bytes,
        device_space,
        vc=cond,
        intent=intent,
        forward_override=(flywheel_model.predict if flywheel_model is not None else None),
    )
    with _CACHE_LOCK:
        _GBD_CACHE[key] = gbd
        _GBD_CACHE.move_to_end(key)
        while len(_GBD_CACHE) > _CACHE_MAX:
            _GBD_CACHE.popitem(last=False)
    return gbd


def _input_rgb_to_src_xyz100(
    rgb: np.ndarray,
    *,
    src_space: str = "srgb",
    src_icc_bytes: bytes | None = None,
    src_vc: ViewingCondition,
    hdr_max_nits: float = 1000.0,
    hdr_diffuse_white_nits: float = 203.0,
) -> np.ndarray:
    """将输入 RGB（0–1，形状 (N, 3)）转换为源观察条件 ``src_vc`` 下的 CIE XYZ（Y=100）。"""
    arr = np.clip(np.asarray(rgb, dtype=np.float64).reshape(-1, 3), 0.0, 1.0)
    if src_icc_bytes is not None:
        ev = get_evaluator(src_icc_bytes)
        if ev.supports_forward and ev.channels == 3:
            lab_d50 = ev.device_to_lab(arr, intent="relative", interpolation="simplex")
            xyz_d50 = lab_d50_to_xyz100(lab_d50)
            d50_w = np.asarray(WHITE_POINT_XYZ100["D50"], dtype=np.float64)
            if np.max(np.abs(src_vc.white_xyz_array - d50_w)) > 1e-2:
                return adapt_xyz_bradford(xyz_d50, d50_w, src_vc.white_xyz_array)
            return xyz_d50

    space_key = src_space.strip().lower()
    if space_key == "pq-rec2020":
        # HDR ST 2084 PQ：先转绝对 cd/m²，经 JzAzBz 色相线性高光滚降压入漫反射白 (Y=100)
        xyz_rel, _ = rgb_to_xyz100(arr, "pq-rec2020", reference_white_nits=hdr_diffuse_white_nits)
        xyz_nits = xyz_rel * (float(hdr_diffuse_white_nits) / 100.0)
        xyz_d65 = hdr_to_sdr_rolloff_jzazbz(
            xyz_nits,
            max_source_nits=hdr_max_nits,
            target_white_nits=hdr_diffuse_white_nits,
        )
        d65_w = np.asarray(WHITE_POINT_XYZ100["D65"], dtype=np.float64)
        if np.max(np.abs(src_vc.white_xyz_array - d65_w)) > 1e-2:
            return adapt_xyz_bradford(xyz_d65, d65_w, src_vc.white_xyz_array)
        return xyz_d65

    xyz_native, native_illum = rgb_to_xyz100(arr, space_key)
    native_w = np.asarray(WHITE_POINT_XYZ100[native_illum], dtype=np.float64)
    if np.max(np.abs(src_vc.white_xyz_array - native_w)) > 1e-2:
        return adapt_xyz_bradford(xyz_native, native_w, src_vc.white_xyz_array)
    return xyz_native


def map_input_rgb_to_target(
    rgb: np.ndarray,
    dst_icc_bytes: bytes,
    dst_device_space: str,
    *,
    src_space: str = "srgb",
    src_icc_bytes: bytes | None = None,
    src_vc: str | dict[str, Any] | ViewingCondition = "display_srgb_d65",
    dst_vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    gma: GmaMethod = "cam16_ucs",
    intent: str = "relative",
    knee: float | None = None,
    skin_guard: bool = True,
    hdr_max_nits: float = 1000.0,
    hdr_diffuse_white_nits: float = 203.0,
    flywheel_model=None,
) -> dict[str, np.ndarray]:
    """核心跨媒介流水线：输入 RGB → 源 CAM16-UCS → GMA 映射 → 目标 PCS D50 Lab。

    返回字典：``src_ucs``、``mapped_ucs``、``src_lab_d50``、``mapped_lab_d50``、
    ``mapped_xyz_dst``、``de_ucs``、``in_gamut``。
    """
    vc_s = resolve_viewing_condition(src_vc)
    vc_d = resolve_viewing_condition(dst_vc)
    dst_gbd = get_cached_process_gbd(
        dst_icc_bytes,
        dst_device_space,
        vc=vc_d,
        intent=intent,
        flywheel_model=flywheel_model,
    )

    xyz_src = _input_rgb_to_src_xyz100(
        rgb,
        src_space=src_space,
        src_icc_bytes=src_icc_bytes,
        src_vc=vc_s,
        hdr_max_nits=hdr_max_nits,
        hdr_diffuse_white_nits=hdr_diffuse_white_nits,
    )
    src_ucs = xyz_to_cam16_ucs(xyz_src, vc_s)
    in_gamut = dst_gbd.is_in_gamut(src_ucs, tol=1e-4)
    mapped_ucs = gamut_map_ucs(src_ucs, dst_gbd, gma, knee=knee, skin_guard=skin_guard)

    # 将源与目标外观均反演到目标观察条件下的 XYZ → D50 Lab（用于一致 PCS 评估与分色）
    d50_w = np.asarray(WHITE_POINT_XYZ100["D50"], dtype=np.float64)
    xyz_src_as_dst = cam16_ucs_to_xyz(src_ucs, vc_d)
    xyz_map_dst = cam16_ucs_to_xyz(mapped_ucs, vc_d)
    if np.max(np.abs(vc_d.white_xyz_array - d50_w)) > 1e-2 and vc_d.illuminant_name != "Custom":
        xyz_src_d50 = adapt_xyz_bradford(xyz_src_as_dst, vc_d.white_xyz_array, d50_w)
        xyz_map_d50 = adapt_xyz_bradford(xyz_map_dst, vc_d.white_xyz_array, d50_w)
    else:
        xyz_src_d50 = xyz_src_as_dst
        xyz_map_d50 = xyz_map_dst

    src_lab_d50 = xyz100_to_lab_d50(xyz_src_d50)
    mapped_lab_d50 = xyz100_to_lab_d50(xyz_map_d50)
    de_ucs = np.asarray(delta_e_cam16_ucs(src_ucs, mapped_ucs), dtype=np.float64)

    return {
        "src_ucs": src_ucs,
        "mapped_ucs": mapped_ucs,
        "src_lab_d50": src_lab_d50,
        "mapped_lab_d50": mapped_lab_d50,
        "mapped_xyz_dst": xyz_map_dst,
        "de_ucs": de_ucs,
        "in_gamut": in_gamut,
    }


def _separate_labs_fast(
    labs_d50: np.ndarray,
    dst_icc_bytes: bytes,
    dst_device_space: str,
    *,
    intent: str = "relative",
    tac_limit: float | None = None,
    flywheel_model=None,
) -> tuple[np.ndarray, np.ndarray]:
    """将批量 PCS D50 Lab ``(N, 3)`` 高速分色为目标设备值 ``(N, C)`` 并返回真实前向验证 Lab。

    优先使用 M1 float64 ``IccEvaluator.lab_to_device``（B2A 表或解析 Matrix-TRC 逆）作为初值；
    - 当激活 M3 ``flywheel_model`` 时，在全部格点上对真实漂移前向模型 ``f_real(x)`` 执行
      批量向量化阻尼高斯-牛顿回修（5 轮），使 3D LUT 直接补偿纸白/TVI/叠印漂移；
    - 若 CMYK 指定了 ``tac_limit``，同步施加精确单纯形投影约束，确保 100% 满足总墨量上限。
    """
    channels = SPACE_CHANNELS.get(dst_device_space, 3)
    ev = get_evaluator(dst_icc_bytes)
    forward = flywheel_model.predict if flywheel_model is not None else _build_forward(dst_icc_bytes, channels, intent=intent)

    if ev.supports_inverse and ev.channels == channels:
        dev = ev.lab_to_device(labs_d50, intent=intent, interpolation="simplex")
    else:
        # 极少数缺少 B2A 表的私有 ICC：经 Pillow lcms2 回退求初值
        from PIL import ImageCms

        lab_prof = ImageCms.createProfile("LAB")
        dst_prof = ImageCms.getOpenProfile(io.BytesIO(dst_icc_bytes))
        out_mode = "CMYK" if channels == 4 else ("L" if channels == 1 else "RGB")
        xform = ImageCms.buildTransform(
            lab_prof, dst_prof, "LAB", out_mode, renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC
        )
        n = len(labs_d50)
        enc = np.empty((n, 3), dtype=np.uint8)
        enc[:, 0] = np.clip(labs_d50[:, 0] * 2.55, 0, 255).round().astype(np.uint8)
        enc[:, 1:] = np.clip(labs_d50[:, 1:], -128, 127).round().astype(np.int8).view(np.uint8)
        img = Image.fromarray(enc.reshape(n, 1, 3), mode="LAB")
        out_img = ImageCms.applyTransform(img, xform)
        dev = np.asarray(out_img, dtype=np.float64).reshape(n, channels) / 255.0

    dev = np.clip(dev, 0.0, 1.0)
    tac_unit = (
        float(np.clip(tac_limit, 0.0, 400.0)) / 100.0
        if (channels == 4 and tac_limit is not None and float(tac_limit) < 399.5)
        else None
    )

    if flywheel_model is not None and channels in (3, 4):
        idx = np.arange(len(dev), dtype=np.int64)
        n_iters = 5
    elif tac_unit is not None:
        idx = np.where(np.sum(dev, axis=1) > tac_unit + 1e-6)[0]
        n_iters = 4
    else:
        idx = np.zeros(0, dtype=np.int64)
        n_iters = 0

    if len(idx) > 0:
        x = dev[idx].copy()
        if tac_unit is not None:
            x = _project_box_tac(x, tac_unit, fix_k=False)
        tgt = labs_d50[idx]
        cur_lab = forward(x)
        res = cur_lab - tgt
        err2 = np.sum(res * res, axis=1)
        eps = 2e-3
        m = len(idx)
        n_opt = 3
        eye3 = np.eye(n_opt, dtype=np.float64)
        lam = np.full(m, 2.0, dtype=np.float64)
        for _ in range(n_iters):
            pert = np.repeat(x, n_opt, axis=0)
            deltas = np.empty((m, n_opt), dtype=np.float64)
            for ch in range(n_opt):
                step = np.where(x[:, ch] + eps <= 1.0, eps, -eps)
                deltas[:, ch] = step
                pert[ch::n_opt, ch] = np.clip(x[:, ch] + step, 0.0, 1.0)
            pl = forward(pert).reshape(m, n_opt, 3)
            jac = np.transpose(pl - cur_lab[:, None, :], (0, 2, 1)) / deltas[:, None, :]
            jt = np.transpose(jac, (0, 2, 1))
            lhs = jt @ jac + lam[:, None, None] * eye3[None, :, :]
            rhs = -np.einsum("mij,mj->mi", jt, res)
            try:
                du = np.linalg.solve(lhs, rhs[..., None])[..., 0]
            except np.linalg.LinAlgError:
                break
            cand = x.copy()
            cand[:, :n_opt] = np.clip(x[:, :n_opt] + np.clip(du, -0.15, 0.15), 0.0, 1.0)
            if tac_unit is not None:
                cand = _project_box_tac(cand, tac_unit, fix_k=False)
            cl = forward(cand)
            ce2 = np.sum((cl - tgt) ** 2, axis=1)
            imp = ce2 < err2
            x = np.where(imp[:, None], cand, x)
            cur_lab = np.where(imp[:, None], cl, cur_lab)
            res = cur_lab - tgt
            err2 = np.where(imp, ce2, err2)
            lam = np.where(imp, np.maximum(lam * 0.5, 0.05), np.minimum(lam * 3.0, 200.0))
        dev[idx] = x

    verified_labs = forward(dev)
    return dev, verified_labs


def _make_rgb_grid(size: int) -> np.ndarray:
    """生成 (size, size, size, 3) 的 0–1 RGB 网格（轴序 R, G, B）。"""
    axes = np.linspace(0.0, 1.0, size, dtype=np.float64)
    r, g, b = np.meshgrid(axes, axes, axes, indexing="ij")
    return np.stack([r, g, b], axis=-1)


def build_devicelink_lut(
    dst_icc_bytes: bytes,
    dst_device_space: str,
    *,
    src_space: str = "srgb",
    src_icc_bytes: bytes | None = None,
    src_vc: str | dict[str, Any] | ViewingCondition = "display_srgb_d65",
    dst_vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    proof_vc: str | dict[str, Any] | ViewingCondition | None = None,
    proof_display_space: str = "srgb",
    gma: GmaMethod = "cam16_ucs",
    intent: str = "relative",
    grid_size: int = 17,
    tac_limit: float | None = None,
    roundtrip_press: bool = True,
    knee: float | None = None,
    skin_guard: bool = True,
    hdr_max_nits: float = 1000.0,
    flywheel_model=None,
) -> dict[str, Any]:
    """构建（并缓存）输入 RGB ↔ 目标印刷工艺的 3D DeviceLink + 跨媒介软打样 LUT。

    返回字典包含：
    - ``device_lut``：形状 ``(N, N, N, C_out)``，用于整图高速四面体分色；
    - ``softproof_lut``：形状 ``(N, N, N, 3)``，用于跨媒介软打样预览与 ``.cube`` 导出；
    - ``gma_pcs_rgb_lut``：形状 ``(N, N, N, 3)``，纯 GMA 映射后的标准 RGB；
    - ``de_ucs_lut``：形状 ``(N, N, N, 1)``，每节点的 CAM16-UCS 感知色差（用于整图 OOG 热图）；
    - ``stats``：格点级色域映射与分色往返精度摘要。
    """
    if grid_size not in SUPPORTED_CUBE_SIZES:
        raise ValueError(f"grid_size 仅支持 {SUPPORTED_CUBE_SIZES}，得到 {grid_size}")
    if str(gma).strip().lower() not in SUPPORTED_GMAS:
        raise ValueError(f"不支持的 GMA: {gma!r}")

    vc_s = resolve_viewing_condition(src_vc)
    vc_d = resolve_viewing_condition(dst_vc)
    vc_p = resolve_viewing_condition(proof_vc) if proof_vc is not None else vc_s
    src_key = f"icc:{_sha16(src_icc_bytes)}" if src_icc_bytes else f"space:{src_space.lower()}"
    fw_tag = f"fw:{flywheel_model.fingerprint}" if flywheel_model is not None else "icc"
    cache_key = (
        f"{src_key}|{_sha16(dst_icc_bytes)}:{dst_device_space}|{fw_tag}|{gma}|{intent}|"
        f"{grid_size}|{tac_limit}|{int(roundtrip_press)}|{knee}|{int(skin_guard)}|"
        f"{hdr_max_nits:.0f}|{_vc_fingerprint(vc_s)}|{_vc_fingerprint(vc_d)}|"
        f"{_vc_fingerprint(vc_p)}|{proof_display_space.lower()}"
    )
    with _CACHE_LOCK:
        hit = _DL_CACHE.get(cache_key)
        if hit is not None:
            _DL_CACHE.move_to_end(cache_key)
            return hit

    grid = _make_rgb_grid(grid_size)
    flat_rgb = grid.reshape(-1, 3)
    mapped = map_input_rgb_to_target(
        flat_rgb,
        dst_icc_bytes,
        dst_device_space,
        src_space=src_space,
        src_icc_bytes=src_icc_bytes,
        src_vc=vc_s,
        dst_vc=vc_d,
        gma=gma,
        intent=intent,
        knee=knee,
        skin_guard=skin_guard,
        hdr_max_nits=hdr_max_nits,
        flywheel_model=flywheel_model,
    )

    dev_vals, press_labs_d50 = _separate_labs_fast(
        mapped["mapped_lab_d50"],
        dst_icc_bytes,
        dst_device_space,
        intent=intent,
        tac_limit=tac_limit,
        flywheel_model=flywheel_model,
    )

    # 跨媒介软打样预览：印刷实样（可选经过 ICC 往返分色）在 dst_vc 下外观 → proof_vc 显示器 RGB
    d50_w = np.asarray(WHITE_POINT_XYZ100["D50"], dtype=np.float64)
    disp_w = np.asarray(
        WHITE_POINT_XYZ100["D50" if proof_display_space.lower() == "prophoto" else "D65"],
        dtype=np.float64,
    )

    def _lab_d50_to_proof_rgb(labs_d50: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        xyz_d50 = lab_d50_to_xyz100(labs_d50)
        if np.max(np.abs(vc_d.white_xyz_array - d50_w)) > 1e-2 and vc_d.illuminant_name != "Custom":
            xyz_print = adapt_xyz_bradford(xyz_d50, d50_w, vc_d.white_xyz_array)
        else:
            xyz_print = xyz_d50
        ucs_print = xyz_to_cam16_ucs(xyz_print, vc_d)
        xyz_on_disp = cam16_ucs_to_xyz(ucs_print, vc_p)
        if np.max(np.abs(vc_p.white_xyz_array - disp_w)) > 1e-2:
            xyz_disp_native = adapt_xyz_bradford(xyz_on_disp, vc_p.white_xyz_array, disp_w)
        else:
            xyz_disp_native = xyz_on_disp
        return xyz100_to_rgb(xyz_disp_native, proof_display_space, clip=True), ucs_print

    proof_labs = press_labs_d50 if roundtrip_press else mapped["mapped_lab_d50"]
    softproof_rgb, press_ucs = _lab_d50_to_proof_rgb(proof_labs)
    gma_only_rgb, _ = _lab_d50_to_proof_rgb(mapped["mapped_lab_d50"])

    # 端到端感知色差（源外观 vs 印刷实样外观）
    de_ucs_total = np.asarray(delta_e_cam16_ucs(mapped["src_ucs"], press_ucs), dtype=np.float64)
    de00_sep = delta_e_batch(mapped["mapped_lab_d50"], press_labs_d50, "cie2000")
    channels = dev_vals.shape[1]

    max_tac = float(np.max(np.sum(dev_vals, axis=1) * 100.0)) if channels == 4 else None
    result: dict[str, Any] = {
        "grid_size": grid_size,
        "channels": channels,
        "device_lut": dev_vals.reshape(grid_size, grid_size, grid_size, channels),
        "softproof_lut": softproof_rgb.reshape(grid_size, grid_size, grid_size, 3),
        "gma_pcs_rgb_lut": gma_only_rgb.reshape(grid_size, grid_size, grid_size, 3),
        "de_ucs_lut": de_ucs_total.reshape(grid_size, grid_size, grid_size, 1),
        "stats": {
            "grid_size": grid_size,
            "nodes": int(grid_size ** 3),
            "gma": gma,
            "gma_label": GMA_LABELS[gma],
            "src_space": "custom_icc" if src_icc_bytes else src_space.lower(),
            "dst_space": dst_device_space,
            "src_viewing": vc_s.to_dict(),
            "dst_viewing": vc_d.to_dict(),
            "proof_viewing": vc_p.to_dict(),
            "in_gamut_node_ratio": round(float(np.mean(mapped["in_gamut"])), 4),
            "mean_de_ucs": round(float(np.mean(de_ucs_total)), 3),
            "p95_de_ucs": round(float(np.percentile(de_ucs_total, 95)), 3),
            "max_de_ucs": round(float(np.max(de_ucs_total)), 3),
            "separation_roundtrip_mean_de00": round(float(np.mean(de00_sep)), 3),
            "separation_roundtrip_p95_de00": round(float(np.percentile(de00_sep, 95)), 3),
            "tac_limit": round(float(tac_limit), 1) if tac_limit is not None else None,
            "max_tac_actual": round(max_tac, 1) if max_tac is not None else None,
            "flywheel_applied": flywheel_model is not None,
            "flywheel_version": flywheel_model.version if flywheel_model is not None else None,
        },
    }
    with _CACHE_LOCK:
        _DL_CACHE[cache_key] = result
        _DL_CACHE.move_to_end(cache_key)
        while len(_DL_CACHE) > _CACHE_MAX:
            _DL_CACHE.popitem(last=False)
    return result


# ---------------------------------------------------------------------------
# Adobe / Iridas .cube 3D LUT 规范序列化与解析
# ---------------------------------------------------------------------------


def format_cube_lut(
    lut_rgb: np.ndarray,
    *,
    title: str = "Color Workshop Cross-Media SoftProof LUT",
    comments: list[str] | None = None,
) -> str:
    """将形状 ``(N, N, N, 3)``（轴序 R, G, B）的 3D LUT 序列化为 Adobe .cube 1.0 文本。

    规范顺序：R 变化最快，G 次之，B 最慢（与 Photoshop / DaVinci Resolve / OCIO 完全兼容）。
    """
    arr = np.clip(np.asarray(lut_rgb, dtype=np.float64), 0.0, 1.0)
    if arr.ndim != 4 or arr.shape[3] != 3 or arr.shape[0] != arr.shape[1] or arr.shape[1] != arr.shape[2]:
        raise ValueError(f"lut_rgb 必须为 (N, N, N, 3)，得到 {arr.shape}")
    size = int(arr.shape[0])
    safe_title = str(title).replace('"', "'").replace("\n", " ").strip()[:120]

    lines = ["# Created by Color Workshop (M2 Cross-Media CAM16-UCS Engine)"]
    for c in (comments or []):
        clean = str(c).replace("\n", " ").strip()
        if clean:
            lines.append(f"# {clean}")
    lines.extend([
        f'TITLE "{safe_title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.000000 0.000000 0.000000",
        "DOMAIN_MAX 1.000000 1.000000 1.000000",
        "",
    ])
    # 轴序 (R, G, B, 3) → 转置为 (B, G, R, 3) 后按 C 行主序展平即为 R 最快、G 次之、B 最慢
    ordered = arr.transpose(2, 1, 0, 3).reshape(-1, 3)
    lines.extend(f"{row[0]:.6f} {row[1]:.6f} {row[2]:.6f}" for row in ordered)
    lines.append("")
    return "\n".join(lines)


def parse_cube_lut(text: str) -> dict[str, Any]:
    """解析标准 Adobe .cube 3D LUT 文本，还原 ``(N, N, N, 3)``（轴序 R, G, B）。"""
    title = ""
    size: int | None = None
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    rows: list[list[float]] = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        upper = line.upper()
        if upper.startswith("TITLE"):
            title = line[5:].strip().strip('"')
        elif upper.startswith("LUT_3D_SIZE"):
            size = int(line.split()[1])
        elif upper.startswith("DOMAIN_MIN"):
            domain_min = [float(v) for v in line.split()[1:4]]
        elif upper.startswith("DOMAIN_MAX"):
            domain_max = [float(v) for v in line.split()[1:4]]
        else:
            parts = line.split()
            if len(parts) == 3:
                rows.append([float(parts[0]), float(parts[1]), float(parts[2])])

    if size is None or size < 2:
        raise ValueError("无效 .cube 文件：缺少合法 LUT_3D_SIZE")
    expected = size ** 3
    if len(rows) != expected:
        raise ValueError(f".cube 数据行数不匹配：期望 {expected}（{size}³），实际 {len(rows)}")

    # 行序为 (B, G, R) → 还原为 (R, G, B, 3)
    lut = np.asarray(rows, dtype=np.float64).reshape(size, size, size, 3).transpose(2, 1, 0, 3)
    return {
        "title": title,
        "size": size,
        "domain_min": domain_min,
        "domain_max": domain_max,
        "lut": np.ascontiguousarray(lut),
    }


def apply_cube_lut_rgb(rgb: np.ndarray, lut_rgb: np.ndarray) -> np.ndarray:
    """使用 M1 广义 Kuhn 四面体插值将 3D LUT ``(N, N, N, C)`` 应用到 RGB 数组 ``(..., 3)``。"""
    arr = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    orig_shape = arr.shape[:-1]
    out_ch = int(lut_rgb.shape[-1])
    grid_shape = tuple(int(s) for s in lut_rgb.shape[:3])
    flat = arr.reshape(-1, 3)
    table = np.ascontiguousarray(lut_rgb, dtype=np.float64).reshape(-1, out_ch)
    mapped = interpolate_clut(table, grid_shape, flat, method="simplex")
    return np.clip(mapped, 0.0, 1.0).reshape(*orig_shape, out_ch)


def export_cube_lut(
    dst_icc_bytes: bytes,
    dst_device_space: str,
    *,
    process_name: str = "",
    src_space: str = "srgb",
    src_icc_bytes: bytes | None = None,
    src_vc: str | dict[str, Any] | ViewingCondition = "display_srgb_d65",
    dst_vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    proof_vc: str | dict[str, Any] | ViewingCondition | None = None,
    proof_display_space: str = "srgb",
    gma: GmaMethod = "cam16_ucs",
    grid_size: int = 17,
    mode: str = "softproof_rgb",
    tac_limit: float | None = None,
    hdr_max_nits: float = 1000.0,
    flywheel_model=None,
) -> dict[str, Any]:
    """一键生成并导出工业标准 ``.cube`` 3D LUT 文本及精度统计。"""
    if mode not in SUPPORTED_CUBE_MODES:
        raise ValueError(f"mode 仅支持 {SUPPORTED_CUBE_MODES}，得到 {mode!r}")

    dl = build_devicelink_lut(
        dst_icc_bytes,
        dst_device_space,
        src_space=src_space,
        src_icc_bytes=src_icc_bytes,
        src_vc=src_vc,
        dst_vc=dst_vc,
        proof_vc=proof_vc,
        proof_display_space=proof_display_space,
        gma=gma,
        grid_size=grid_size,
        tac_limit=tac_limit,
        roundtrip_press=(mode == "softproof_rgb"),
        hdr_max_nits=hdr_max_nits,
        flywheel_model=flywheel_model,
    )
    lut = dl["softproof_lut"] if mode == "softproof_rgb" else dl["gma_pcs_rgb_lut"]
    stats = dl["stats"]
    title = f"{process_name or dst_device_space} {src_space} {gma} {mode} {grid_size}x"
    comments = [
        f"Source: {stats['src_space']} | Viewing: {stats['src_viewing']['name']}",
        f"Target: {process_name or dst_device_space} ({dst_device_space}) | Viewing: {stats['dst_viewing']['name']}",
        f"GMA: {gma} | Mode: {mode} | Mean dE_CAM16-UCS: {stats['mean_de_ucs']}",
    ]
    if tac_limit is not None:
        comments.append(f"TAC Limit: {tac_limit:.1f}% | Max Actual TAC: {stats['max_tac_actual']}%")
    cube_text = format_cube_lut(lut, title=title, comments=comments)
    return {
        "cube_text": cube_text,
        "filename": f"colorworkshop-{src_space}-{gma}-{grid_size}.cube",
        "stats": stats,
    }


# ---------------------------------------------------------------------------
# 整图跨媒介 CAM16-UCS GMA 软打样与分色转换
# ---------------------------------------------------------------------------


def softproof_and_convert_image(
    image_bytes: bytes,
    dst_icc_bytes: bytes,
    dst_device_space: str,
    *,
    src_space: str = "srgb",
    src_vc: str | dict[str, Any] | ViewingCondition = "display_srgb_d65",
    dst_vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    proof_vc: str | dict[str, Any] | ViewingCondition | None = None,
    proof_display_space: str = "srgb",
    gma: GmaMethod = "cam16_ucs",
    grid_size: int = 17,
    tac_limit: float | None = None,
    oog_threshold_ucs: float = 3.0,
    hdr_max_nits: float = 1000.0,
    flywheel_model=None,
) -> dict[str, Any]:
    """经 M2 CAM16-UCS + 非凸 SMGBD GMA DeviceLink 对图像执行跨媒介软打样与 CMYK/RGB 分色。

    相比传统 lcms2 静态 ICC 转换的优势：
    - 完整考虑源显示器与观色灯箱的照度/环绕差异（CIECAM16）；
    - 支持实时切换 4 种感知 GMA（HPMINDE / CUSP / SGCK / CAM16-UCS）与 TAC 总墨量控制；
    - 全程通过缓存的 17³ 四面体 DeviceLink LUT 推理，输出真实 CMYK TIFF + 跨媒介预览 +
      CAM16-UCS 越界热图。
    """
    if image_bytes[:5] == b"%PDF-":
        raise ValueError("PDF 暂不支持直接色彩转换，请导出页面图像后再试")
    img = Image.open(io.BytesIO(image_bytes))
    embedded_icc = img.info.get("icc_profile")
    rgb_img = img.convert("RGB")
    rgb_arr = np.asarray(rgb_img, dtype=np.float64) / 255.0

    # 若图像自带有效 3 通道 RGB 嵌入 ICC 且用户未强制指定 HDR，则以嵌入 ICC 为输入设备源
    use_embedded = False
    src_icc: bytes | None = None
    if embedded_icc and src_space.lower() != "pq-rec2020":
        try:
            ev_src = get_evaluator(embedded_icc)
            if ev_src.supports_forward and ev_src.channels == 3:
                src_icc = embedded_icc
                use_embedded = True
        except Exception:  # noqa: BLE001
            src_icc = None

    dl = build_devicelink_lut(
        dst_icc_bytes,
        dst_device_space,
        src_space=src_space,
        src_icc_bytes=src_icc,
        src_vc=src_vc,
        dst_vc=dst_vc,
        proof_vc=proof_vc,
        proof_display_space=proof_display_space,
        gma=gma,
        grid_size=grid_size,
        tac_limit=tac_limit,
        roundtrip_press=True,
        hdr_max_nits=hdr_max_nits,
        flywheel_model=flywheel_model,
    )

    # 1) 四面体插值执行整图分色（CMYK / RGB）
    dev_arr = apply_cube_lut_rgb(rgb_arr, dl["device_lut"])
    out_mode = "CMYK" if dl["channels"] == 4 else ("L" if dl["channels"] == 1 else "RGB")
    dev_u8 = np.clip(np.round(dev_arr * 255.0), 0, 255).astype(np.uint8)
    if out_mode == "L":
        dev_u8 = dev_u8[..., 0]
    conv_img = Image.fromarray(dev_u8, mode=out_mode)
    out_format = "TIFF" if out_mode == "CMYK" else "PNG"
    fbuf = io.BytesIO()
    conv_img.save(fbuf, format=out_format)
    file_b64 = base64.b64encode(fbuf.getvalue()).decode("ascii")

    # 2) 四面体插值执行跨媒介软打样预览
    proof_arr = apply_cube_lut_rgb(rgb_arr, dl["softproof_lut"])
    proof_u8 = np.clip(np.round(proof_arr * 255.0), 0, 255).astype(np.uint8)
    pbuf = io.BytesIO()
    Image.fromarray(proof_u8, mode="RGB").save(pbuf, format="PNG")
    preview_b64 = base64.b64encode(pbuf.getvalue()).decode("ascii")

    # 3) CAM16-UCS 色域越界诊断与热图掩膜（直接四面体插值原始 ΔE_UCS 标量场，不截断）
    de_lut = dl["de_ucs_lut"]
    de_grid = tuple(int(s) for s in de_lut.shape[:3])
    de_table = np.ascontiguousarray(de_lut, dtype=np.float64).reshape(-1, 1)
    de_map = np.maximum(
        interpolate_clut(de_table, de_grid, rgb_arr.reshape(-1, 3), method="simplex"),
        0.0,
    ).reshape(rgb_arr.shape[:2])
    oog = de_map > float(oog_threshold_ucs)
    total = int(de_map.size)
    oog_pixels = int(oog.sum())

    proof_f = proof_u8.astype(np.float32)
    luma = (0.299 * proof_f[..., 0] + 0.587 * proof_f[..., 1] + 0.114 * proof_f[..., 2])[..., None]
    overlay = np.clip(proof_f * 0.45 + luma * 0.45, 0, 255).astype(np.uint8)
    overlay[oog] = np.array([255, 45, 130], dtype=np.uint8)
    mbuf = io.BytesIO()
    Image.fromarray(overlay, mode="RGB").save(mbuf, format="PNG")
    mask_b64 = "data:image/png;base64," + base64.b64encode(mbuf.getvalue()).decode("ascii")

    max_img_tac = float(np.max(np.sum(dev_arr, axis=-1) * 100.0)) if dl["channels"] == 4 else None

    return {
        "engine": "cam16_ucs_devicelink",
        "gma": gma,
        "gma_label": GMA_LABELS[gma],
        "source_profile": "嵌入 ICC（float64）" if use_embedded else f"{src_space}（标准源）",
        "output_mode": out_mode,
        "file_format": out_format,
        "preview_b64": f"data:image/png;base64,{preview_b64}",
        "file_b64": (
            f"data:image/tiff;base64,{file_b64}"
            if out_mode == "CMYK"
            else f"data:image/png;base64,{file_b64}"
        ),
        "max_image_tac": round(max_img_tac, 1) if max_img_tac is not None else None,
        "gamut_warning": {
            "method": "cam16_ucs_cross_media",
            "threshold_de_ucs": round(float(oog_threshold_ucs), 2),
            "total_pixels": total,
            "out_of_gamut_pixels": oog_pixels,
            "out_of_gamut_ratio": round(oog_pixels / total, 4) if total else 0.0,
            "mean_de_ucs": round(float(np.mean(de_map)), 2) if total else 0.0,
            "p95_de_ucs": round(float(np.percentile(de_map, 95)), 2) if total else 0.0,
            "max_de_ucs": round(float(np.max(de_map)), 2) if total else 0.0,
            "mask_b64": mask_b64,
        },
        "lut_stats": dl["stats"],
    }
