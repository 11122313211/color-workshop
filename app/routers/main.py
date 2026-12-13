"""基础色彩计算、色域可视化与系统自诊断路由。"""

from __future__ import annotations

import math

import numpy as np
from fastapi import APIRouter, HTTPException

from ..algorithms import convert_color, delta_e
from ..models.schemas import (
    ConvertRequest,
    ConvertResponse,
    DeltaERequest,
    DeltaEResponse,
    GamutVisualizationResponse,
    LabDeltaERequest,
    SpectrumLocusResponse,
)
from ..services.visualization import delta_e_distribution, gamut_visualization_data, spectrum_locus

# ---------------------------------------------------------------------------
# 色彩转换
# ---------------------------------------------------------------------------

router_convert = APIRouter(prefix="/api/convert", tags=["convert"])


@router_convert.post("", response_model=ConvertResponse)
def convert(req: ConvertRequest):
    try:
        result = convert_color(req.rgb, req.from_space, req.to_space)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e)) from e
    return ConvertResponse(
        result=[round(v, 4) for v in result],
        from_space=req.from_space,
        to_space=req.to_space,
    )


# ---------------------------------------------------------------------------
# ΔE 检测
# ---------------------------------------------------------------------------

router_delta_e = APIRouter(prefix="/api/delta-e", tags=["delta-e"])


@router_delta_e.post("", response_model=DeltaEResponse)
def delta_e_check(req: DeltaERequest):
    try:
        lab1 = convert_color(req.rgb1, req.space, "lab")
        lab2 = convert_color(req.rgb2, req.space, "lab")
        de = delta_e(lab1, lab2, req.method.value)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e)) from e
    return DeltaEResponse(
        delta_e=round(de, 4),
        method=req.method.value,
        lab1=[round(v, 2) for v in lab1],
        lab2=[round(v, 2) for v in lab2],
        passed=de <= 2.0,
    )


@router_delta_e.post("/lab", response_model=DeltaEResponse)
def delta_e_lab_check(req: LabDeltaERequest):
    """直接对两个 Lab 值做色差检测（印前实测比对场景）。"""
    de = delta_e(req.lab1, req.lab2, req.method.value)
    return DeltaEResponse(
        delta_e=round(de, 4),
        method=req.method.value,
        lab1=[round(v, 2) for v in req.lab1],
        lab2=[round(v, 2) for v in req.lab2],
        passed=de <= req.tolerance,
        tolerance=req.tolerance,
    )


# ---------------------------------------------------------------------------
# 色域可视化
# ---------------------------------------------------------------------------

router_visualization = APIRouter(prefix="/api/visualization", tags=["visualization"])


@router_visualization.get("/gamut", response_model=GamutVisualizationResponse)
def gamut_info(spaces: str = "srgb,dci-p3,adobe-rgb,rec2020"):
    space_list = [s.strip().lower() for s in spaces.split(",") if s.strip()]
    if not space_list:
        raise HTTPException(422, "至少提供一个有效的 RGB 色彩空间")
    try:
        data = gamut_visualization_data(space_list)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e)) from e
    return GamutVisualizationResponse(**data)


@router_visualization.get("/spectrum", response_model=SpectrumLocusResponse)
def spectrum_locus_data():
    """CIE 1931 光谱轨迹（含光谱显示色、u'v' 坐标与紫线闭合），供前端绘制色度图。"""
    return SpectrumLocusResponse(**spectrum_locus())


@router_visualization.get("/delta-e-distribution")
def delta_e_dist(
    target_rgb: str = "200,150,100",
    space: str = "srgb",
    method: str = "cie2000",
):
    try:
        target = [float(v.strip()) for v in target_rgb.split(",")]
    except ValueError as e:
        raise HTTPException(422, "target_rgb 必须为逗号分隔的 3 个数值") from e
    if len(target) != 3 or not all(math.isfinite(v) for v in target):
        raise HTTPException(422, "target_rgb 必须为 3 个有限数值")
    rng = np.random.default_rng(42)
    target_arr = np.asarray(target, dtype=np.float64)
    measured = [
        [float(v) for v in np.clip(target_arr + rng.standard_normal(3) * 20, 0, 255)]
        for _ in range(20)
    ]
    try:
        return delta_e_distribution(target, measured, space, method)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e)) from e


# ---------------------------------------------------------------------------
# 系统与环境自诊断
# ---------------------------------------------------------------------------

router_system = APIRouter(prefix="/api", tags=["system"])


@router_system.get("/health")
def health():
    from ..algorithms._deps import is_engine_ready
    from ..version import PRODUCT_NAME, __version__

    return {
        "status": "ok",
        "product": PRODUCT_NAME,
        "version": __version__,
        "engine_ready": is_engine_ready(),
    }


@router_system.get("/doctor")
def doctor():
    """工程环境自诊断（依赖/LittleCMS2/数据目录权限与磁盘/完整性摘要/可选外部工具）。"""
    from ..services.doctor import collect_doctor_report

    return collect_doctor_report()


@router_system.get("/spaces")
def spaces():
    from ..algorithms import SUPPORTED_SPACES

    return {"supported_spaces": list(SUPPORTED_SPACES)}
