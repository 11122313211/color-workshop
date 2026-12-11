"""ICC 二进制深度体检与 HDR 传输特性路由（零第三方依赖解析层）。

- POST /api/icc/inspect     解析任意 ICC/ICM 字节：头部 / Tag 表 / LUT 精度 / 19 条校验 / HDR(CICP·ADGC·HAGC)
- POST /api/icc/validate    纯 19 条结构校验（即使截断或魔数错误也返回结构化 ValidationReport）
- GET  /api/icc/hdr/curves  PQ (ST 2084) / HLG (BT.2100) / sRGB / Gamma 2.2 OETF 对比曲线与参考点
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from ..services.icc import (
    HdrError,
    IccParseError,
    hdr_curves_payload,
    inspect_and_validate,
    validate_bytes,
)
from ._http import MAX_ICC_BYTES, read_body_limited

router = APIRouter(prefix="/api/icc", tags=["icc"])


@router.post("/inspect")
async def inspect_icc_bytes(
    request: Request,
    filename: str = Query("", max_length=255, description="ICC 原始文件名（可选）"),
):
    """对上传的 ICC/ICM 原始字节执行二进制深度解析、19 条结构校验、LUT 探测与 HDR 检测。"""
    data = await read_body_limited(
        request,
        MAX_ICC_BYTES,
        too_large_detail=f"ICC 文件过大（>{MAX_ICC_BYTES // 1024 // 1024}MB）",
    )
    if not data:
        raise HTTPException(
            400,
            detail={"code": "ICC_EMPTY", "message": "缺少 ICC 文件数据（raw bytes body）"},
        )
    try:
        return await asyncio.to_thread(inspect_and_validate, data, filename=filename)
    except IccParseError as exc:
        raise HTTPException(
            400,
            detail={"code": exc.code, "message": str(exc), "detail": exc.detail},
        ) from exc


@router.post("/validate")
async def validate_icc_bytes(
    request: Request,
    filename: str = Query("", max_length=255, description="ICC 原始文件名（可选）"),
):
    """对上传的字节执行 19 条 ICC 结构校验（不抛结构解析异常，直接返回 ValidationReport）。"""
    data = await read_body_limited(
        request,
        MAX_ICC_BYTES,
        too_large_detail=f"ICC 文件过大（>{MAX_ICC_BYTES // 1024 // 1024}MB）",
    )
    report = await asyncio.to_thread(validate_bytes, data)
    return {
        "filename": filename or None,
        "file_size": len(data),
        **report.as_json(),
    }


@router.get("/hdr/curves")
def get_hdr_curves(
    transfers: str = Query(
        "pq,hlg,srgb,gamma22",
        description="逗号分隔的传输特性列表：pq / hlg / srgb / gamma22",
    ),
    n: int = Query(65, description="采样点数（17–257）"),
):
    """返回 PQ (ST 2084) / HLG (BT.2100) / sRGB / Gamma 2.2 的 OETF 对比曲线与标准参考标注点。"""
    names = [item.strip() for item in transfers.split(",") if item.strip()]
    try:
        return hdr_curves_payload(names, n=n)
    except HdrError as exc:
        raise HTTPException(
            422,
            detail={"code": exc.code, "message": str(exc), "detail": exc.detail},
        ) from exc
