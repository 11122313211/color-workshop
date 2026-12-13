"""色彩文件路由：图像色彩预检、专色/CxF3 色域核验与经工艺 ICC 的软打样转换。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from ..models.schemas import (
    FileConvertRequest,
    FileConvertResponse,
    PreflightReport,
    PreflightRequest,
    SpotCheckRequest,
    SpotCheckResponse,
)
from ..services.cxf import CxfParseError, MAX_CXF_BYTES, parse_spot_palette
from ..services.displays import DisplayStore
from ..services.files import convert_image, preflight
from ..services.lifecycle import archived_detail, is_archived
from ..services.processes import ProcessStore
from ..services.spot import check_spot_colors
from ._http import read_body_limited, read_icc_or_409

router = APIRouter(prefix="/api/files", tags=["files"])

_processes = ProcessStore()
_displays = DisplayStore()


def _ensure_active(proc: dict) -> None:
    if is_archived(proc):
        raise HTTPException(409, detail=archived_detail())


def _decode_b64(data_b64: str) -> bytes:
    import base64

    if data_b64.startswith("data:"):
        if "," not in data_b64:
            raise HTTPException(400, "无效的 data URI 编码")
        data_b64 = data_b64.split(",", 1)[1]
    try:
        return base64.b64decode(data_b64)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, "无效的 base64 图像数据") from e


@router.post("/preflight", response_model=PreflightReport)
def run_preflight(req: PreflightRequest):
    """图像色彩预检：解析模式、分辨率、嵌入 ICC 与主导色。"""
    if not req.image_b64:
        raise HTTPException(400, "缺少待预检图像数据（image_b64）")
    image_bytes = _decode_b64(req.image_b64)
    try:
        report = preflight(image_bytes, req.filename)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"无法解析图像文件: {e}") from e
    return PreflightReport(**report)


@router.post("/spot-check", response_model=SpotCheckResponse)
def run_spot_check(req: SpotCheckRequest):
    """查询专色清单是否在目标工艺色域内及最优四色模拟 ΔE00。"""
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在，请先在工艺库中创建")
    _ensure_active(proc)
    icc_bytes = read_icc_or_409(_processes, req.process_id)
    result = check_spot_colors(proc, icc_bytes, req.spots, tolerance=req.tolerance)
    return SpotCheckResponse(**result)


@router.post("/spot-check/cxf")
async def run_spot_check_cxf(
    request: Request,
    process_id: str = Query(..., description="目标工艺 id"),
    filename: str = Query("", description="上传文件名（.cxf / .xml / .csv / .tsv）"),
    tolerance: float = Query(2.0, gt=0.0, le=20.0, description="色域内判定 ΔE00 容差"),
):
    """导入 ISO 17972-1 CxF3 XML 或 CSV 专色表并逐项执行工艺 ICC 色域与光谱光源偏移核验。"""
    proc = _processes.get(process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在，请先在工艺库中创建")
    _ensure_active(proc)
    raw = await read_body_limited(
        request,
        MAX_CXF_BYTES,
        too_large_detail=f"专色文件过大（>{MAX_CXF_BYTES // 1024 // 1024}MB）",
    )
    if not raw:
        raise HTTPException(400, "缺少 CxF / CSV 文件内容")
    proc = _processes.get(process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在，请先在工艺库中创建")
    _ensure_active(proc)
    icc_bytes = read_icc_or_409(_processes, process_id)
    try:
        parsed = await asyncio.to_thread(parse_spot_palette, raw, filename)
    except CxfParseError as exc:
        raise HTTPException(422, str(exc)) from exc
    result = await asyncio.to_thread(
        check_spot_colors,
        proc,
        icc_bytes,
        parsed["spots"],
        tolerance=tolerance,
    )
    return {
        **result,
        "palette": {
            "format": parsed["format"],
            "filename": parsed["filename"],
            "count": parsed["count"],
            "warnings": parsed["warnings"],
            "specifications": parsed["specifications"],
        },
    }


@router.post("/convert", response_model=FileConvertResponse)
def run_convert(req: FileConvertRequest):
    proc = _processes.get(req.process_id)
    if not proc:
        raise HTTPException(404, "工艺不存在，请先在工艺库中创建")
    _ensure_active(proc)
    image_bytes = _decode_b64(req.image_b64)
    icc_bytes = read_icc_or_409(_processes, req.process_id)
    try:
        result = convert_image(
            image_bytes,
            icc_bytes,
            proc["icc_meta"]["device_space"],
            req.intent,
        )
        result["softproof"] = _displays.softproof_status(req.display_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"转换失败: {e}") from e
    return FileConvertResponse(**result)
