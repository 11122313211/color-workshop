"""HDR 传输特性数学与曲线数据：ST 2084 PQ / BT.2100 HLG / sRGB / Gamma 2.2。

公式经规范锁定：
- **PQ（SMPTE ST 2084）**：``m1 = 2610/16384``、``m2 = 2523/32``、
  ``c1 = 3424/4096``、``c2 = 2413/128``、``c3 = 2392/128``；
  50% 信号 ↔ **92.25 nits**、100% 信号 ↔ 10000 nits。
- **HLG（ITU-R BT.2100）**：``a = 0.17883277``、``b = 1 - 4a``、
  ``c = 0.5 - a·ln(4a)``；E'(1/12) = **0.5**（参考白）、E'(1) = 1。
- **SDR 基准**：sRGB（IEC 61966-2-1）与 Gamma 2.2。
"""

from __future__ import annotations

from typing import Any, Final

import numpy

from .errors import HdrError

__all__ = [
    "PQ_MAX_NITS",
    "PQ_M1",
    "PQ_M2",
    "PQ_C1",
    "PQ_C2",
    "PQ_C3",
    "HLG_A",
    "HLG_B",
    "HLG_C",
    "SUPPORTED_TRANSFERS",
    "TRANSFER_LABELS",
    "CICP_TO_TRANSFER",
    "MIN_POINTS",
    "MAX_POINTS",
    "pq_eotf",
    "pq_oetf",
    "hlg_oetf",
    "hlg_inverse_oetf",
    "srgb_oetf",
    "gamma22_oetf",
    "transfer_curve_points",
    "reference_points",
    "hdr_curves_payload",
]

PQ_MAX_NITS: Final[float] = 10000.0
PQ_M1: Final[float] = 2610.0 / 16384.0
PQ_M2: Final[float] = 2523.0 / 32.0
PQ_C1: Final[float] = 3424.0 / 4096.0
PQ_C2: Final[float] = 2413.0 / 128.0
PQ_C3: Final[float] = 2392.0 / 128.0

HLG_A: Final[float] = 0.17883277
HLG_B: Final[float] = 1.0 - 4.0 * HLG_A
HLG_C: Final[float] = 0.5 - HLG_A * float(numpy.log(4.0 * HLG_A))

SUPPORTED_TRANSFERS: Final[tuple[str, ...]] = ("pq", "hlg", "srgb", "gamma22")
TRANSFER_LABELS: Final[dict[str, str]] = {
    "pq": "PQ（SMPTE ST 2084）",
    "hlg": "HLG（ITU-R BT.2100）",
    "srgb": "sRGB（IEC 61966-2-1）",
    "gamma22": "Gamma 2.2（SDR 基准）",
}
CICP_TO_TRANSFER: Final[dict[int, str]] = {16: "pq", 18: "hlg"}

_X_MIN_DECADE: Final[float] = -4.0
MIN_POINTS: Final[int] = 17
MAX_POINTS: Final[int] = 257


def _scalar_or_array(value: Any, result: numpy.ndarray) -> Any:
    return float(result) if numpy.ndim(value) == 0 else result


def pq_eotf(signal: Any) -> Any:
    """PQ EOTF：信号 0-1 → 绝对亮度 cd/m²（0..10000）。"""
    arr = numpy.asarray(signal, dtype=numpy.float64)
    if not numpy.isfinite(arr).all():
        raise HdrError(f"signal 含非有限值: {signal!r}")
    s = numpy.clip(arr, 0.0, 1.0)
    xp = s ** (1.0 / PQ_M2)
    luma = PQ_MAX_NITS * (
        numpy.maximum(xp - PQ_C1, 0.0) / (PQ_C2 - PQ_C3 * xp)
    ) ** (1.0 / PQ_M1)
    return _scalar_or_array(signal, luma)


def pq_oetf(luma: Any) -> Any:
    """PQ OETF：绝对亮度 cd/m²（0..10000）→ 信号 0-1（pq_eotf 的精确逆）。"""
    arr = numpy.asarray(luma, dtype=numpy.float64)
    if not numpy.isfinite(arr).all() or (arr < 0.0).any():
        raise HdrError(f"luma 须为非负有限值: {luma!r}")
    y = numpy.clip(arr / PQ_MAX_NITS, 0.0, 1.0) ** PQ_M1
    sig = ((PQ_C1 + PQ_C2 * y) / (1.0 + PQ_C3 * y)) ** PQ_M2
    return _scalar_or_array(luma, sig)


def hlg_oetf(scene_linear: Any) -> Any:
    """HLG OETF：场景线性 E₀（0-1 相对）→ 信号 0-1（BT.2100 分段）。"""
    arr = numpy.asarray(scene_linear, dtype=numpy.float64)
    if not numpy.isfinite(arr).all() or (arr < 0.0).any():
        raise HdrError(f"scene_linear 须为非负有限值: {scene_linear!r}")
    e = numpy.clip(arr, 0.0, 1.0)
    e_safe = numpy.maximum(e, 1.0 / 12.0)
    sig = numpy.where(
        e <= 1.0 / 12.0,
        numpy.sqrt(3.0 * e),
        HLG_A * numpy.log(12.0 * e_safe - HLG_B) + HLG_C,
    )
    return _scalar_or_array(scene_linear, sig)


def hlg_inverse_oetf(signal: Any) -> Any:
    """HLG 逆 OETF：信号 0-1 → 场景线性 E₀（BT.2100 分段）。"""
    arr = numpy.asarray(signal, dtype=numpy.float64)
    if not numpy.isfinite(arr).all():
        raise HdrError(f"signal 含非有限值: {signal!r}")
    s = numpy.clip(arr, 0.0, 1.0)
    e = numpy.where(
        s <= 0.5,
        s * s / 3.0,
        (numpy.exp((s - HLG_C) / HLG_A) + HLG_B) / 12.0,
    )
    return _scalar_or_array(signal, e)


def srgb_oetf(linear: Any) -> Any:
    """sRGB OETF：相对线性显示亮度（0-1）→ 信号（IEC 61966-2-1）。"""
    arr = numpy.asarray(linear, dtype=numpy.float64)
    if not numpy.isfinite(arr).all() or (arr < 0.0).any():
        raise HdrError(f"linear 须为非负有限值: {linear!r}")
    e = numpy.clip(arr, 0.0, 1.0)
    sig = numpy.where(e <= 0.0031308, 12.92 * e, 1.055 * e ** (1.0 / 2.4) - 0.055)
    return _scalar_or_array(linear, sig)


def gamma22_oetf(linear: Any) -> Any:
    """Gamma 2.2 OETF：相对线性（0-1）→ 信号。"""
    arr = numpy.asarray(linear, dtype=numpy.float64)
    if not numpy.isfinite(arr).all() or (arr < 0.0).any():
        raise HdrError(f"linear 须为非负有限值: {linear!r}")
    sig = numpy.clip(arr, 0.0, 1.0) ** (1.0 / 2.2)
    return _scalar_or_array(linear, sig)


_OETF_BY_NAME: Final[dict[str, Any]] = {
    "pq": lambda x: pq_oetf(x * PQ_MAX_NITS),
    "hlg": hlg_oetf,
    "srgb": srgb_oetf,
    "gamma22": gamma22_oetf,
}


def transfer_curve_points(transfer: str, n: int = 65) -> tuple[tuple[float, float], ...]:
    """生成单条传输特性的 OETF log-x 采样点序列（x ∈ [1e-4, 1], y ∈ [0, 1]）。"""
    if transfer not in SUPPORTED_TRANSFERS:
        raise HdrError(
            f"不支持的传输特性: {transfer!r}（支持 {'/'.join(SUPPORTED_TRANSFERS)}）",
            detail={"transfer": str(transfer), "supported": list(SUPPORTED_TRANSFERS)},
        )
    if not isinstance(n, int) or isinstance(n, bool) or not MIN_POINTS <= n <= MAX_POINTS:
        raise HdrError(
            f"n 必须为 {MIN_POINTS}-{MAX_POINTS} 的整数，得到 {n!r}",
            detail={"n": n, "min": MIN_POINTS, "max": MAX_POINTS},
        )
    t = numpy.linspace(0.0, 1.0, n)
    x = 10.0 ** (_X_MIN_DECADE * (1.0 - t))
    y = numpy.clip(numpy.asarray(_OETF_BY_NAME[transfer](x), dtype=numpy.float64), 0.0, 1.0)
    return tuple((round(float(xi), 8), round(float(yi), 6)) for xi, yi in zip(x, y))


def reference_points() -> list[dict[str, Any]]:
    """曲线参考标注点：PQ 50% ↔ ≈92.25 nits；HLG 50% ↔ 1/12 场景线性。"""
    pq_ref_luma = float(pq_eotf(0.5))
    return [
        {
            "transfer": "pq",
            "input": round(pq_ref_luma / PQ_MAX_NITS, 8),
            "signal": 0.5,
            "nits": round(pq_ref_luma, 4),
            "label": f"50% 信号 ↔ {pq_ref_luma:.2f} nits",
        },
        {
            "transfer": "hlg",
            "input": round(1.0 / 12.0, 8),
            "signal": 0.5,
            "nits": None,
            "label": "50% 信号 ↔ 1/12 场景线性（参考白）",
        },
    ]


def hdr_curves_payload(
    transfers: tuple[str, ...] | list[str] = SUPPORTED_TRANSFERS,
    n: int = 65,
) -> dict[str, Any]:
    """汇总 OETF 对比曲线 API 响应体。"""
    deduped: list[str] = []
    for name in transfers:
        key = str(name).strip().lower()
        if not key:
            continue
        if key not in SUPPORTED_TRANSFERS:
            raise HdrError(
                f"不支持的传输特性: {name!r}（支持 {'/'.join(SUPPORTED_TRANSFERS)}）",
                detail={"transfer": str(name), "supported": list(SUPPORTED_TRANSFERS)},
            )
        if key not in deduped:
            deduped.append(key)
    if not deduped:
        deduped = list(SUPPORTED_TRANSFERS)

    curves = [
        {
            "id": key,
            "label": TRANSFER_LABELS[key],
            "points": [list(pt) for pt in transfer_curve_points(key, n)],
        }
        for key in deduped
    ]
    return {
        "n": n,
        "x_domain": [1e-4, 1.0],
        "y_domain": [0.0, 1.0],
        "pq_max_nits": PQ_MAX_NITS,
        "curves": curves,
        "reference_points": [r for r in reference_points() if r["transfer"] in deduped],
        "cicp_map": {str(k): v for k, v in CICP_TO_TRANSFER.items()},
    }
