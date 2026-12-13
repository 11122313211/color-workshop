"""现代色貌模型与感知均匀色彩空间（M2 跨媒介色彩工程底座）。

覆盖标准与权威模型：
1. **CIECAM16 与 CAM16-UCS**（CIE 248:2022 / Li et al. 2017）：
   - 完整建模拟合光源色适应（不完全适应因子 D）、Hunt 效应（彩度随照度上升）、
     Stevens 效应（明度对比随照度上升）与 Bartleson–Breneman 周围环境效应
     （Average / Dim / Dark）；
   - 面向印刷色彩工程预置 ISO 3664 P1/P2 观色灯箱（D50）、软打样监视器
     （GB/T 41466 D50 / sRGB D65）、办公光与暗室观察条件，支持由实测显示器档案
     直接派生观察条件；
   - 原生支持跨媒介色貌迁移 ``XYZ_src (vc_src) → CAM16-UCS → XYZ_dst (vc_dst)``。
2. **JzAzBz**（Safdar et al. 2017）：
   - 基于 SMPTE ST 2084 PQ 感知非线性编码的宽动态范围均匀空间（0–10000 cd/m²），
     提供 HDR → 印刷/SDR 漫反射白点高光平滑滚降（保持色相 hz 与漫反射阶调不畸变）。
3. **Oklab**（Ottosson 2020）：
   - 轻量级色相线性感知空间（D65 基准），适合快速梯度插值与色相线性检验。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from ..services.icc.eval import ICC_D50_XYZ, lab_to_xyz_d50, xyz_to_lab_d50
from ..services.icc.hdr import pq_eotf
from ._deps import get_colour

__all__ = [
    "ViewingCondition",
    "VIEWING_PRESETS",
    "WHITE_POINT_XYZ100",
    "resolve_viewing_condition",
    "viewing_condition_from_display",
    "list_viewing_presets",
    "xyz100_to_lab_d50",
    "lab_d50_to_xyz100",
    "adapt_xyz_bradford",
    "rgb_to_xyz100",
    "xyz100_to_rgb",
    "xyz_to_cam16",
    "xyz_to_cam16_ucs",
    "cam16_ucs_to_xyz",
    "cam16_jmh_to_xyz",
    "lab_d50_to_cam16_ucs",
    "cam16_ucs_to_lab_d50",
    "delta_e_cam16_ucs",
    "cross_media_adapt_xyz",
    "xyz_to_jzazbz",
    "jzazbz_to_xyz",
    "delta_e_jzazbz",
    "hdr_to_sdr_rolloff_jzazbz",
    "xyz_d65_to_oklab",
    "oklab_to_xyz_d65",
]

# CIE 15:2018 2° 标准照明体白点（Y=100 标度）
WHITE_POINT_XYZ100: Final[dict[str, tuple[float, float, float]]] = {
    "D50": (float(ICC_D50_XYZ[0] * 100.0), 100.0, float(ICC_D50_XYZ[2] * 100.0)),
    "D55": (95.682, 100.0, 92.149),
    "D65": (95.047, 100.0, 108.883),
    "A": (109.850, 100.0, 35.585),
}

# Bradford 色适应矩阵（CIE / ICC 规范）
_M_BRADFORD: Final[np.ndarray] = np.array(
    [
        [0.8951000, 0.2664000, -0.1614000],
        [-0.7502000, 1.7135000, 0.0367000],
        [0.0389000, -0.0685000, 1.0296000],
    ],
    dtype=np.float64,
)
_M_BRADFORD_INV: Final[np.ndarray] = np.linalg.inv(_M_BRADFORD)

_SURROUND_ALIASES: Final[dict[str, str]] = {
    "average": "Average",
    "dim": "Dim",
    "dark": "Dark",
}

_RGB_SPACE_MAP: Final[dict[str, str]] = {
    "srgb": "sRGB",
    "dci-p3": "Display P3",
    "adobe-rgb": "Adobe RGB (1998)",
    "rec2020": "ITU-R BT.2020",
    "prophoto": "ProPhoto RGB",
}


@dataclass(frozen=True)
class ViewingCondition:
    """CIECAM16 物理观察条件参数。

    属性:
        name: 预设标识或自定义名称。
        label: 中文可读说明。
        white_xyz: 参考白点 CIE XYZ（Y=100 标度，如纸白或显示器白点）。
        adapting_luminance: 适应场亮度 L_A（cd/m²，通常约为白点亮度的 20%）。
        background_luminance: 背景相对亮度因数 Y_b（0–100，标准中性灰为 20.0）。
        surround: 周围环境条件（``"Average"`` / ``"Dim"`` / ``"Dark"``）。
        discount_illuminant: 是否启用完全光源忽略（默认 False，保留真实不完全适应 D）。
        illuminant_name: 对应照明体标签（D50 / D65 / Custom）。
    """

    name: str
    label: str
    white_xyz: tuple[float, float, float]
    adapting_luminance: float
    background_luminance: float = 20.0
    surround: str = "Average"
    discount_illuminant: bool = False
    illuminant_name: str = "D50"

    def __post_init__(self) -> None:
        if len(self.white_xyz) != 3 or not all(
            math.isfinite(float(v)) and float(v) > 0.0 for v in self.white_xyz
        ):
            raise ValueError(f"white_xyz 须为 3 个正有限值: {self.white_xyz!r}")
        if not math.isfinite(self.adapting_luminance) or self.adapting_luminance <= 0.0:
            raise ValueError(f"adapting_luminance (L_A) 须为正有限值: {self.adapting_luminance!r}")
        if not math.isfinite(self.background_luminance) or not (0.1 <= self.background_luminance <= 100.0):
            raise ValueError(f"background_luminance (Y_b) 须在 [0.1, 100]: {self.background_luminance!r}")
        key = str(self.surround).strip().lower()
        if key not in _SURROUND_ALIASES:
            raise ValueError(f"surround 须为 Average / Dim / Dark，得到 {self.surround!r}")
        object.__setattr__(self, "surround", _SURROUND_ALIASES[key])

    @property
    def white_xyz_array(self) -> np.ndarray:
        return np.asarray(self.white_xyz, dtype=np.float64)

    @property
    def colour_surround(self):
        return get_colour().appearance.VIEWING_CONDITIONS_CAM16[self.surround]

    def with_white_xyz(self, white_xyz: tuple[float, float, float], *, name: str | None = None) -> "ViewingCondition":
        """在保持照度/背景/环绕条件下替换为实测纸白或媒体白点。"""
        return ViewingCondition(
            name=name or f"{self.name}_custom_white",
            label=self.label,
            white_xyz=(float(white_xyz[0]), float(white_xyz[1]), float(white_xyz[2])),
            adapting_luminance=self.adapting_luminance,
            background_luminance=self.background_luminance,
            surround=self.surround,
            discount_illuminant=self.discount_illuminant,
            illuminant_name="Custom",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "illuminant": self.illuminant_name,
            "white_xyz": [round(float(v), 4) for v in self.white_xyz],
            "adapting_luminance_la": round(float(self.adapting_luminance), 3),
            "background_luminance_yb": round(float(self.background_luminance), 2),
            "surround": self.surround,
            "discount_illuminant": bool(self.discount_illuminant),
        }


#: 印刷色彩工程核心观察条件预设
VIEWING_PRESETS: Final[dict[str, ViewingCondition]] = {
    # ISO 3664:2009 P1：关键比色灯箱 2000 lux，白面亮度 2000/π ≈ 636.6 cd/m²，L_A = 0.2 * 636.6 ≈ 127.32
    "print_booth_d50": ViewingCondition(
        name="print_booth_d50",
        label="ISO 3664 P1 标准观色灯箱（D50 · 2000 lux · Average）",
        white_xyz=WHITE_POINT_XYZ100["D50"],
        adapting_luminance=127.32,
        background_luminance=20.0,
        surround="Average",
        illuminant_name="D50",
    ),
    # ISO 3664:2009 P2：实用评价灯箱 500 lux，L_A = 0.2 * 500/π ≈ 31.83
    "print_booth_p2": ViewingCondition(
        name="print_booth_p2",
        label="ISO 3664 P2 实用观色环境（D50 · 500 lux · Average）",
        white_xyz=WHITE_POINT_XYZ100["D50"],
        adapting_luminance=31.83,
        background_luminance=20.0,
        surround="Average",
        illuminant_name="D50",
    ),
    # 标准 sRGB/P3 设计监视器：D65 120 cd/m²，暗淡环绕（Dim），L_A = 0.2 * 120 = 24.0
    "display_srgb_d65": ViewingCondition(
        name="display_srgb_d65",
        label="设计显示器（D65 · 120 cd/m² · Dim）",
        white_xyz=WHITE_POINT_XYZ100["D65"],
        adapting_luminance=24.0,
        background_luminance=20.0,
        surround="Dim",
        illuminant_name="D65",
    ),
    # GB/T 41466 / ISO 12646 印前软打样监视器：D50 120 cd/m²，Dim
    "display_proof_d50": ViewingCondition(
        name="display_proof_d50",
        label="软打样校准显示器（D50 · 120 cd/m² · Dim）",
        white_xyz=WHITE_POINT_XYZ100["D50"],
        adapting_luminance=24.0,
        background_luminance=20.0,
        surround="Dim",
        illuminant_name="D50",
    ),
    # 办公室日常照明：D65 ~1000 lux，Average，L_A ≈ 63.66
    "office_d65": ViewingCondition(
        name="office_d65",
        label="办公/客户审稿环境（D65 · 1000 lux · Average）",
        white_xyz=WHITE_POINT_XYZ100["D65"],
        adapting_luminance=63.66,
        background_luminance=20.0,
        surround="Average",
        illuminant_name="D65",
    ),
    # 暗室/影院审片环境：D65 Dark，L_A = 10.0
    "dark_cinema": ViewingCondition(
        name="dark_cinema",
        label="暗室审片环境（D65 · Dark）",
        white_xyz=WHITE_POINT_XYZ100["D65"],
        adapting_luminance=10.0,
        background_luminance=20.0,
        surround="Dark",
        illuminant_name="D65",
    ),
}


def list_viewing_presets() -> list[dict[str, Any]]:
    """返回全部预置观察条件的参数清单。"""
    return [vc.to_dict() for vc in VIEWING_PRESETS.values()]


def _xy_to_white_xyz100(xy: tuple[float, float] | list[float]) -> tuple[float, float, float]:
    x, y = float(xy[0]), float(xy[1])
    if y <= 1e-9 or not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"无效白点色度坐标 xy: {xy!r}")
    return (100.0 * x / y, 100.0, 100.0 * (1.0 - x - y) / y)


def viewing_condition_from_display(
    display_doc: dict[str, Any],
    *,
    surround: str = "Dim",
    background_luminance: float = 20.0,
) -> ViewingCondition:
    """从 DisplayStore 显示器档案派生 CIECAM16 观察条件（实测优先，目标值回退）。"""
    meas = display_doc.get("measurement") or {}
    cal = display_doc.get("calibration") or {}
    targets = display_doc.get("targets") or {}

    wp_name = str(cal.get("white_point") or targets.get("white_point") or "D50").upper()
    white_xy = meas.get("white_xy")
    if isinstance(white_xy, (list, tuple)) and len(white_xy) == 2:
        white_xyz = _xy_to_white_xyz100(white_xy)
        illum = f"{wp_name}(实测xy)"
    else:
        white_xyz = WHITE_POINT_XYZ100.get(wp_name, WHITE_POINT_XYZ100["D50"])
        illum = wp_name

    lum = (
        meas.get("luminance_cd_m2")
        or cal.get("luminance_cd_m2")
        or targets.get("luminance_cd_m2")
        or 120.0
    )
    la = max(1.0, float(lum) * (float(background_luminance) / 100.0))
    name = str(display_doc.get("name") or display_doc.get("id") or "display")
    return ViewingCondition(
        name=f"display:{display_doc.get('id', 'custom')}",
        label=f"显示器档案 · {name}（{illum} · {float(lum):.0f} cd/m² · {surround}）",
        white_xyz=white_xyz,
        adapting_luminance=la,
        background_luminance=float(background_luminance),
        surround=surround,
        illuminant_name=illum,
    )


def resolve_viewing_condition(spec: str | dict[str, Any] | ViewingCondition | None) -> ViewingCondition:
    """解析观察条件（预设名 / 参数字典 / ViewingCondition 实例）。"""
    if isinstance(spec, ViewingCondition):
        return spec
    if spec is None or spec == "":
        return VIEWING_PRESETS["print_booth_d50"]
    if isinstance(spec, str):
        key = spec.strip().lower()
        if key in VIEWING_PRESETS:
            return VIEWING_PRESETS[key]
        raise ValueError(
            f"未知观察条件预设: {spec!r}（支持 {' / '.join(VIEWING_PRESETS.keys())}）"
        )
    if isinstance(spec, dict):
        base_name = str(spec.get("preset") or spec.get("name") or "print_booth_d50").strip().lower()
        base = VIEWING_PRESETS.get(base_name, VIEWING_PRESETS["print_booth_d50"])
        if "white_xyz" in spec and spec["white_xyz"] is not None:
            w = tuple(float(v) for v in spec["white_xyz"])
        elif "white_xy" in spec and spec["white_xy"] is not None:
            w = _xy_to_white_xyz100(spec["white_xy"])
        elif "illuminant" in spec and str(spec["illuminant"]).upper() in WHITE_POINT_XYZ100:
            w = WHITE_POINT_XYZ100[str(spec["illuminant"]).upper()]
        else:
            w = base.white_xyz
        la = float(spec.get("adapting_luminance_la", spec.get("L_A", base.adapting_luminance)))
        yb = float(spec.get("background_luminance_yb", spec.get("Y_b", base.background_luminance)))
        surr = str(spec.get("surround", base.surround))
        disc = bool(spec.get("discount_illuminant", base.discount_illuminant))
        illum = str(spec.get("illuminant", base.illuminant_name))
        return ViewingCondition(
            name=str(spec.get("name") or "custom"),
            label=str(spec.get("label") or f"自定义观察条件（L_A={la:.1f}, Y_b={yb:.0f}, {surr}）"),
            white_xyz=(w[0], w[1], w[2]),
            adapting_luminance=la,
            background_luminance=yb,
            surround=surr,
            discount_illuminant=disc,
            illuminant_name=illum,
        )
    raise TypeError(f"不支持的观察条件类型: {type(spec).__name__}")


# ---------------------------------------------------------------------------
# 基础 XYZ(Y=100) ↔ D50 Lab / Bradford / RGB 向量化转换
# ---------------------------------------------------------------------------


def xyz100_to_lab_d50(xyz100: np.ndarray) -> np.ndarray:
    """CIE XYZ（Y=100 标度，D50 适应）→ ICC PCS CIELAB（D50）。"""
    arr = np.asarray(xyz100, dtype=np.float64)
    return xyz_to_lab_d50(np.maximum(arr, 0.0) / 100.0)


def lab_d50_to_xyz100(lab: np.ndarray) -> np.ndarray:
    """ICC PCS CIELAB（D50）→ CIE XYZ（Y=100 标度，D50 适应）。"""
    arr = np.asarray(lab, dtype=np.float64)
    return lab_to_xyz_d50(arr) * 100.0


def adapt_xyz_bradford(
    xyz: np.ndarray,
    src_white: np.ndarray | tuple[float, float, float],
    dst_white: np.ndarray | tuple[float, float, float],
) -> np.ndarray:
    """Bradford 线性色适应矩阵（保持输入标度 Y=1 或 Y=100 不变）。"""
    arr = np.asarray(xyz, dtype=np.float64)
    ws = np.asarray(src_white, dtype=np.float64)
    wd = np.asarray(dst_white, dtype=np.float64)
    cone_s = _M_BRADFORD @ ws
    cone_d = _M_BRADFORD @ wd
    scale = np.diag(cone_d / np.maximum(cone_s, 1e-12))
    mat = _M_BRADFORD_INV @ scale @ _M_BRADFORD
    return arr @ mat.T


def rgb_to_xyz100(
    rgb: np.ndarray,
    space: str = "srgb",
    *,
    reference_white_nits: float = 203.0,
) -> tuple[np.ndarray, str]:
    """将标准 RGB（0–1 浮点）转换为原白点下的 CIE XYZ（Y=100 标度）。

    支持 ``srgb`` / ``dci-p3`` / ``adobe-rgb`` / ``rec2020`` / ``prophoto`` 与
    ``pq-rec2020``（HDR ST 2084 PQ，输出以 ``reference_white_nits`` 归一化为 Y=100，
    高光可超过 100 供后续 JzAzBz 高光滚降处理）。

    返回:
        ``(xyz100, native_illuminant_name)``，其中 ``prophoto`` 为 D50，其余为 D65。
    """
    colour = get_colour()
    arr = np.asarray(rgb, dtype=np.float64)
    key = space.strip().lower()
    if key == "pq-rec2020":
        # SMPTE ST 2084 PQ 信号 (0..1) -> 绝对亮度 cd/m² -> BT.2020 D65 XYZ（reference_white_nits -> Y=100）
        lin_nits = np.asarray(pq_eotf(np.clip(arr, 0.0, 1.0)), dtype=np.float64)
        lin_rel = lin_nits / max(float(reference_white_nits), 1.0)
        cs = colour.RGB_COLOURSPACES["ITU-R BT.2020"]
        xyz_d65 = lin_rel @ cs.matrix_RGB_to_XYZ.T
        return xyz_d65 * 100.0, "D65"

    if key == "srgb":
        xyz = colour.sRGB_to_XYZ(np.clip(arr, 0.0, 1.0))
        return np.asarray(xyz, dtype=np.float64) * 100.0, "D65"

    cs_name = _RGB_SPACE_MAP.get(key)
    if cs_name is None:
        raise ValueError(
            f"不支持的 RGB 色彩空间: {space!r}（支持 srgb / dci-p3 / adobe-rgb / rec2020 / prophoto / pq-rec2020）"
        )
    cs = colour.RGB_COLOURSPACES[cs_name]
    illum = "D50" if key == "prophoto" else "D65"
    xyz = colour.RGB_to_XYZ(
        np.clip(arr, 0.0, 1.0),
        cs,
        apply_cctf_decoding=True,
    )
    return np.asarray(xyz, dtype=np.float64) * 100.0, illum


def xyz100_to_rgb(
    xyz100: np.ndarray,
    space: str = "srgb",
    *,
    clip: bool = True,
) -> np.ndarray:
    """将对应原白点下的 CIE XYZ（Y=100 标度）转换为标准 RGB（0–1 浮点）。"""
    colour = get_colour()
    arr = np.asarray(xyz100, dtype=np.float64) / 100.0
    key = space.strip().lower()
    if key == "srgb":
        rgb = np.asarray(colour.XYZ_to_sRGB(arr), dtype=np.float64)
    else:
        cs_name = _RGB_SPACE_MAP.get(key)
        if cs_name is None:
            raise ValueError(f"不支持的目标 RGB 空间: {space!r}")
        cs = colour.RGB_COLOURSPACES[cs_name]
        rgb = np.asarray(colour.XYZ_to_RGB(arr, cs, apply_cctf_encoding=True), dtype=np.float64)
    return np.clip(rgb, 0.0, 1.0) if clip else rgb


# ---------------------------------------------------------------------------
# CIECAM16 与 CAM16-UCS（CIE 248:2022）
# ---------------------------------------------------------------------------


def xyz_to_cam16(
    xyz100: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> dict[str, np.ndarray]:
    """CIE XYZ（Y=100 标度）→ CIECAM16 全部色貌属性 + CAM16-UCS 坐标。

    返回字典（保持输入前端维度 ``...``）：
        ``J``（明度）、``C``（彩度）、``h``（色相角 0–360°）、``Q``（亮度）、
        ``M``（视彩度）、``s``（饱和度）、``J_prime`` / ``a_prime`` / ``b_prime``（CAM16-UCS）。
    """
    colour = get_colour()
    cond = resolve_viewing_condition(vc)
    arr = np.asarray(xyz100, dtype=np.float64)
    orig_shape = arr.shape[:-1]
    flat = np.maximum(arr.reshape(-1, 3), 0.0)

    spec = colour.appearance.XYZ_to_CAM16(
        flat,
        cond.white_xyz_array,
        cond.adapting_luminance,
        cond.background_luminance,
        cond.colour_surround,
        discount_illuminant=cond.discount_illuminant,
    )
    J = np.nan_to_num(np.asarray(spec.J, dtype=np.float64), nan=0.0)
    C = np.nan_to_num(np.asarray(spec.C, dtype=np.float64), nan=0.0)
    h = np.nan_to_num(np.asarray(spec.h, dtype=np.float64), nan=0.0) % 360.0
    Q = np.nan_to_num(np.asarray(spec.Q, dtype=np.float64), nan=0.0)
    M = np.nan_to_num(np.asarray(spec.M, dtype=np.float64), nan=0.0)
    s = np.nan_to_num(np.asarray(spec.s, dtype=np.float64), nan=0.0)

    jmh = np.stack([J, M, h], axis=-1)
    ucs = np.nan_to_num(np.asarray(colour.models.JMh_CAM16_to_CAM16UCS(jmh), dtype=np.float64), nan=0.0)
    ucs_shaped = ucs.reshape(*orig_shape, 3)

    return {
        "J": J.reshape(orig_shape),
        "C": C.reshape(orig_shape),
        "h": h.reshape(orig_shape),
        "Q": Q.reshape(orig_shape),
        "M": M.reshape(orig_shape),
        "s": s.reshape(orig_shape),
        "ucs": ucs_shaped,
        "J_prime": ucs_shaped[..., 0],
        "a_prime": ucs_shaped[..., 1],
        "b_prime": ucs_shaped[..., 2],
    }


def xyz_to_cam16_ucs(
    xyz100: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> np.ndarray:
    """CIE XYZ（Y=100 标度）→ CAM16-UCS ``(J', a', b')``，形状保持 ``(..., 3)``。"""
    return xyz_to_cam16(xyz100, vc)["ucs"]


def cam16_jmh_to_xyz(
    jmh: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> np.ndarray:
    """CIECAM16 ``(J, M, h)`` → CIE XYZ（Y=100 标度）。"""
    cond = resolve_viewing_condition(vc)
    arr = np.asarray(jmh, dtype=np.float64)
    orig_shape = arr.shape[:-1]
    flat = arr.reshape(-1, 3)

    colour = get_colour()
    J = np.clip(flat[:, 0], 0.0, 200.0)
    M = np.maximum(flat[:, 1], 0.0)
    h = np.mod(flat[:, 2], 360.0)
    spec = colour.appearance.CAM_Specification_CAM16(J=J, M=M, h=h)
    xyz = np.asarray(
        colour.appearance.CAM16_to_XYZ(
            spec,
            cond.white_xyz_array,
            cond.adapting_luminance,
            cond.background_luminance,
            cond.colour_surround,
            discount_illuminant=cond.discount_illuminant,
        ),
        dtype=np.float64,
    )
    xyz = np.nan_to_num(xyz, nan=0.0)
    return xyz.reshape(*orig_shape, 3)


def cam16_ucs_to_xyz(
    jab_ucs: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> np.ndarray:
    """CAM16-UCS ``(J', a', b')`` → CIE XYZ（Y=100 标度）。"""
    colour = get_colour()
    arr = np.asarray(jab_ucs, dtype=np.float64)
    orig_shape = arr.shape[:-1]
    flat = arr.reshape(-1, 3)
    # 防止负 J' 导致奇异
    safe = flat.copy()
    safe[:, 0] = np.maximum(safe[:, 0], 0.0)
    jmh = np.asarray(colour.models.CAM16UCS_to_JMh_CAM16(safe), dtype=np.float64)
    return cam16_jmh_to_xyz(jmh, vc).reshape(*orig_shape, 3)


def lab_d50_to_cam16_ucs(
    lab: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> np.ndarray:
    """ICC PCS D50 CIELAB → 指定观察条件下的 CAM16-UCS ``(J', a', b')``。

    说明：若观察条件白点非 D50（如显示器 D65），先将 PCS D50 XYZ 经 Bradford 适应至
    该观察条件参考白点，再进入 CIECAM16 评估其在该环境下的外观。
    """
    cond = resolve_viewing_condition(vc)
    xyz = lab_d50_to_xyz100(lab)
    d50_w = np.asarray(WHITE_POINT_XYZ100["D50"], dtype=np.float64)
    if np.max(np.abs(cond.white_xyz_array - d50_w)) > 1e-2 and cond.illuminant_name != "Custom":
        xyz = adapt_xyz_bradford(xyz, d50_w, cond.white_xyz_array)
    return xyz_to_cam16_ucs(xyz, cond)


def cam16_ucs_to_lab_d50(
    jab_ucs: np.ndarray,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
) -> np.ndarray:
    """指定观察条件下的 CAM16-UCS ``(J', a', b')`` → ICC PCS D50 CIELAB。"""
    cond = resolve_viewing_condition(vc)
    xyz = cam16_ucs_to_xyz(jab_ucs, cond)
    d50_w = np.asarray(WHITE_POINT_XYZ100["D50"], dtype=np.float64)
    if np.max(np.abs(cond.white_xyz_array - d50_w)) > 1e-2 and cond.illuminant_name != "Custom":
        xyz = adapt_xyz_bradford(xyz, cond.white_xyz_array, d50_w)
    return xyz100_to_lab_d50(xyz)


def delta_e_cam16_ucs(jab1: np.ndarray, jab2: np.ndarray) -> np.ndarray | float:
    """CAM16-UCS 感知欧氏色差 ΔE_CAM16-UCS（Luo, Cui & Li 2006 / Li et al. 2017）。"""
    a = np.asarray(jab1, dtype=np.float64)
    b = np.asarray(jab2, dtype=np.float64)
    diff = np.linalg.norm(a - b, axis=-1)
    return float(diff) if diff.ndim == 0 else diff


def cross_media_adapt_xyz(
    xyz_src: np.ndarray,
    src_vc: str | dict[str, Any] | ViewingCondition,
    dst_vc: str | dict[str, Any] | ViewingCondition,
) -> np.ndarray:
    """跨媒介色貌迁移：保持 ``(J', a', b')`` 不变，从源观察条件迁移至目标观察条件 XYZ（Y=100）。

    典型用途：
    - 屏幕设计稿 → 印刷灯箱：``display_srgb_d65 → print_booth_d50``；
    - 印刷实样 → 软打样显示器：``print_booth_d50 → display_srgb_d65``（或实测显示器档案）。
    """
    ucs = xyz_to_cam16_ucs(xyz_src, src_vc)
    return cam16_ucs_to_xyz(ucs, dst_vc)


# ---------------------------------------------------------------------------
# JzAzBz（Safdar et al. 2017 —— HDR / 宽动态范围感知均匀空间）
# ---------------------------------------------------------------------------


def xyz_to_jzazbz(
    xyz_d65: np.ndarray,
    *,
    reference_white_nits: float = 203.0,
    input_is_absolute: bool = False,
) -> np.ndarray:
    """CIE XYZ（D65）→ JzAzBz。

    参数:
        xyz_d65: 若 ``input_is_absolute=True``，单位为绝对亮度 cd/m²（0–10000）；
                 若 ``input_is_absolute=False``（默认），为 Y=100 相对标度，内部乘以
                 ``reference_white_nits / 100`` 转为 cd/m²（ITU-R BT.2408 漫反射白默认 203 cd/m²）。
    """
    arr = np.maximum(np.asarray(xyz_d65, dtype=np.float64), 0.0)
    if not input_is_absolute:
        arr = arr * (float(reference_white_nits) / 100.0)
    return np.asarray(get_colour().models.XYZ_to_Jzazbz(arr), dtype=np.float64)


def jzazbz_to_xyz(
    jzazbz: np.ndarray,
    *,
    reference_white_nits: float = 203.0,
    output_is_absolute: bool = False,
) -> np.ndarray:
    """JzAzBz → CIE XYZ（D65，默认返回 Y=100 相对标度，或 ``output_is_absolute=True`` 返回 cd/m²）。"""
    arr = np.asarray(jzazbz, dtype=np.float64)
    xyz_abs = np.asarray(get_colour().models.Jzazbz_to_XYZ(arr), dtype=np.float64)
    if output_is_absolute:
        return xyz_abs
    return xyz_abs * (100.0 / float(reference_white_nits))


def delta_e_jzazbz(jz1: np.ndarray, jz2: np.ndarray) -> np.ndarray | float:
    """JzAzBz 欧氏感知色差 ΔE_Jz（标度约 0.005 ≈ 1 JND）。"""
    a = np.asarray(jz1, dtype=np.float64)
    b = np.asarray(jz2, dtype=np.float64)
    diff = np.linalg.norm(a - b, axis=-1)
    return float(diff) if diff.ndim == 0 else diff


def hdr_to_sdr_rolloff_jzazbz(
    xyz_d65_nits: np.ndarray,
    *,
    max_source_nits: float = 1000.0,
    target_white_nits: float = 203.0,
    knee_fraction: float = 0.78,
) -> np.ndarray:
    """JzAzBz 色相线性 HDR → 印刷/SDR 漫反射白高光滚降（返回 Y=100 标度 D65 XYZ）。

    数学机制：
    - 在 JzAzBz 空间内计算目标漫反射白点 ``J_w`` 与源峰值白 ``J_max``；
    - ``Jz <= knee * J_w`` 的中暗调与漫反射区域 100% 线性无损保留；
    - ``Jz > knee * J_w`` 的高光段经 C¹ 连续有理肩部函数平滑压入 ``[knee * J_w, J_w]``，
      同步按等比例衰减彩度 ``(az, bz)`` 防止高光脱色/色相偏移，严格保色相 ``hz``。
    """
    arr = np.maximum(np.asarray(xyz_d65_nits, dtype=np.float64), 0.0)
    jz = xyz_to_jzazbz(arr, input_is_absolute=True)

    d65_unit = np.asarray(WHITE_POINT_XYZ100["D65"], dtype=np.float64) / 100.0
    j_w = float(xyz_to_jzazbz(d65_unit * float(target_white_nits), input_is_absolute=True)[0])
    j_max = float(
        xyz_to_jzazbz(
            d65_unit * max(float(max_source_nits), float(target_white_nits) * 1.01),
            input_is_absolute=True,
        )[0]
    )
    knee = float(np.clip(knee_fraction, 0.5, 0.95))
    j_knee = knee * j_w
    headroom = max(j_w - j_knee, 1e-6)
    src_excess = max(j_max - j_knee, headroom)

    J = jz[..., 0]
    excess = np.maximum(J - j_knee, 0.0)
    # C¹ 连续有理肩部：t=0 处斜率为 1，t=src_excess 处精确映射至 j_w
    # f(x) = headroom * x / (headroom + x * (1 - headroom / src_excess))
    denom = headroom + excess * (1.0 - headroom / src_excess)
    J_mapped = np.where(J <= j_knee, J, j_knee + headroom * excess / np.maximum(denom, 1e-12))
    J_mapped = np.clip(J_mapped, 0.0, j_w)

    # 彩度随压缩比平滑衰减（进入纸白时趋零，避免高光色相溢色）
    ratio = np.where(J > 1e-9, J_mapped / np.maximum(J, 1e-9), 1.0)
    # 接近纸白顶端时额外柔化彩度
    top_t = np.clip((J_mapped - j_knee) / headroom, 0.0, 1.0)
    chroma_scale = np.where(J <= j_knee, 1.0, ratio * (1.0 - 0.35 * top_t * top_t))

    out_jz = jz.copy()
    out_jz[..., 0] = J_mapped
    out_jz[..., 1] = jz[..., 1] * chroma_scale
    out_jz[..., 2] = jz[..., 2] * chroma_scale

    return jzazbz_to_xyz(out_jz, reference_white_nits=target_white_nits, output_is_absolute=False)


# ---------------------------------------------------------------------------
# Oklab（Ottosson 2020 —— 轻量色相线性空间）
# ---------------------------------------------------------------------------


def xyz_d65_to_oklab(xyz100_d65: np.ndarray) -> np.ndarray:
    """CIE XYZ（D65，Y=100 标度）→ Oklab ``(L ∈ [0,1], a, b)``。"""
    arr = np.maximum(np.asarray(xyz100_d65, dtype=np.float64), 0.0) / 100.0
    return np.asarray(get_colour().models.XYZ_to_Oklab(arr), dtype=np.float64)


def oklab_to_xyz_d65(oklab: np.ndarray) -> np.ndarray:
    """Oklab ``(L, a, b)`` → CIE XYZ（D65，Y=100 标度）。"""
    arr = np.asarray(oklab, dtype=np.float64)
    return np.asarray(get_colour().models.Oklab_to_XYZ(arr), dtype=np.float64) * 100.0
