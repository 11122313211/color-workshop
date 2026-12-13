"""光谱/同色异谱路由（V0.10）。

- POST /api/spectral/metamerism
- POST /api/spectral/compare
- GET  /api/spectral/sessions/{sid}/summary
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..models.schemas import (
    SpectralCompareRequest,
    SpectralCompareResponse,
    SpectralMetamerismRequest,
    SpectralMetamerismResponse,
)
from ..services.cgats import _spd_native
from ..services.measurements import MeasurementStore
from ..services.spectral import CONDITION_META, compare_sessions, metamerism, session_summary

router = APIRouter(prefix="/api/spectral", tags=["spectral"])

_measurements = MeasurementStore()


@router.get("/conditions")
def spectral_conditions(include_spd: bool = True):
    """列出全部支持的 CIE 15:2018 标准照明体（含 9 种 LED）及可选 5nm 归一化 SPD 曲线。"""
    import numpy as np

    items = []
    for key, meta in CONDITION_META.items():
        entry: dict = {
            "id": key,
            "label": meta["label"],
            "illuminant": meta["illuminant"],
            "category": "CIE 15:2018 LED" if key.startswith("LED-") else "CIE 标准光源",
        }
        if include_spd:
            wl, vals = _spd_native(meta["illuminant"])
            mask = (wl >= 380.0) & (wl <= 730.0)
            w_sub = wl[mask]
            v_sub = vals[mask]
            # 按 5nm 采样并归一化峰值至 1.0，便于多光源同轴对比
            grid = np.arange(380.0, 731.0, 5.0)
            interp = np.interp(grid, w_sub, v_sub)
            peak = float(np.max(interp)) or 1.0
            entry["wavelengths"] = [int(w) for w in grid]
            entry["values"] = [round(float(v) / peak, 4) for v in interp]
        items.append(entry)
    return {"conditions": items}


@router.post("/metamerism", response_model=SpectralMetamerismResponse)
def spectral_metamerism(req: SpectralMetamerismRequest):
    try:
        return metamerism(
            req.spectral_a,
            req.spectral_b,
            conditions=req.conditions,
            label_a=req.label_a,
            label_b=req.label_b,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/compare", response_model=SpectralCompareResponse)
def spectral_compare(req: SpectralCompareRequest):
    session_a = _measurements.get_session(req.session_a)
    if session_a is None:
        raise HTTPException(404, "主测量会话不存在")
    session_b = _measurements.get_session(req.session_b)
    if session_b is None:
        raise HTTPException(404, "对比测量会话不存在")
    try:
        return compare_sessions(session_a, session_b, top_n=req.top_n)
    except ValueError as exc:
        raise HTTPException(422, f"光谱比对失败：{exc}") from exc


@router.get("/sessions/{sid}/summary")
def spectral_session_summary(sid: str):
    session = _measurements.get_session(sid)
    if session is None:
        raise HTTPException(404, "测量会话不存在")
    return session_summary(session, _measurements.list_sessions())
