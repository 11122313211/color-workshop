"""纯 NumPy float64 高精度 ICC 评估引擎（打破 Pillow ImageCms 8-bit 量化地板）。

遵循 ICC.1:2022（ISO 15076-1）规范，直接消费本包零依赖解析出的二进制结构，
支持全程 ``float64`` 评估：
- Matrix-TRC（v2/v4 RGB 显示/工作空间 profile：`rXYZ/gXYZ/bXYZ + rTRC/gTRC/bTRC`）；
- Monochrome Gray-TRC（灰度 profile：`kTRC + wtpt`）；
- ``lut8Type``（``mft1``）与 ``lut16Type``（``mft2``，严格按 legacy v2 16-bit Lab 编码）；
- ``lutAtoBType``（``mAB ``）与 ``lutBtoAType``（``mBA ``，严格按 v4 16-bit Lab 编码）。

插值算法（可切换供色彩研究消融对比）：
- ``simplex``（默认）：广义 Kuhn 单纯形插值（3D 为标准四面体插值 Tetrahedral，
  4D 为五胞体单纯形插值，与 LittleCMS2 一致，灰轴零串扰、查表仅需 d+1 次）；
- ``multilinear``：d 维超立方体多线性插值（3D 三线性 / 4D 四线性，2^d 角点）。
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from typing import Literal

import numpy as np

from .errors import IccParseError
from .header import ProfileHeader
from .inspect import ProfileInfo, load_profile
from .tags import CurveTag, Lut16Tag, Lut8Tag, LutAToBTag, ParaTag, XyzTag

InterpolationMethod = Literal["simplex", "multilinear"]
EvalIntent = Literal["perceptual", "relative", "saturation", "absolute"]

#: ICC.1:2022 标准 D50 PCS 照明体 XYZ（s15Fixed16 精确解码值：0xF6D6, 0x10000, 0xD32D）
ICC_D50_XYZ = np.array(
    [0x0000F6D6 / 65536.0, 1.0, 0x0000D32D / 65536.0],
    dtype=np.float64,
)

_CIE_EPS = 216.0 / 24389.0
_CIE_KAPPA = 24389.0 / 27.0

# 渲染意图 → A2B / B2A 候选签名顺序（ICC.1:2022 Table 23 回退链）
_A2B_CANDIDATES: dict[str, tuple[str, ...]] = {
    "perceptual": ("A2B0", "A2B1", "A2B2"),
    "relative": ("A2B1", "A2B0", "A2B2"),
    "saturation": ("A2B2", "A2B1", "A2B0"),
    "absolute": ("A2B1", "A2B0", "A2B2"),
}
_B2A_CANDIDATES: dict[str, tuple[str, ...]] = {
    "perceptual": ("B2A0", "B2A1", "B2A2"),
    "relative": ("B2A1", "B2A0", "B2A2"),
    "saturation": ("B2A2", "B2A1", "B2A0"),
    "absolute": ("B2A1", "B2A0", "B2A2"),
}

_EVAL_CACHE_MAX = 32
_eval_lock = threading.RLock()
_eval_cache: OrderedDict[str, "IccEvaluator"] = OrderedDict()


def xyz_to_lab_d50(xyz: np.ndarray, white: np.ndarray = ICC_D50_XYZ) -> np.ndarray:
    """CIEXYZ（0-1 标度，D50 PCS）→ CIELAB（float64，向量化）。"""
    arr = np.asarray(xyz, dtype=np.float64)
    single = arr.ndim == 1
    pts = arr.reshape(1, 3) if single else arr.reshape(-1, 3)
    ratios = np.maximum(pts / white[None, :], 0.0)
    f = np.where(ratios > _CIE_EPS, np.cbrt(ratios), (_CIE_KAPPA * ratios + 16.0) / 116.0)
    lab = np.empty_like(pts)
    lab[:, 0] = 116.0 * f[:, 1] - 16.0
    lab[:, 1] = 500.0 * (f[:, 0] - f[:, 1])
    lab[:, 2] = 200.0 * (f[:, 1] - f[:, 2])
    return lab[0] if single else lab


def lab_to_xyz_d50(lab: np.ndarray, white: np.ndarray = ICC_D50_XYZ) -> np.ndarray:
    """CIELAB → CIEXYZ（0-1 标度，D50 PCS，float64，向量化）。"""
    arr = np.asarray(lab, dtype=np.float64)
    single = arr.ndim == 1
    pts = arr.reshape(1, 3) if single else arr.reshape(-1, 3)
    fy = (pts[:, 0] + 16.0) / 116.0
    fx = fy + pts[:, 1] / 500.0
    fz = fy - pts[:, 2] / 200.0
    f = np.stack([fx, fy, fz], axis=1)
    f3 = f ** 3
    ratios = np.where(f3 > _CIE_EPS, f3, (116.0 * f - 16.0) / _CIE_KAPPA)
    xyz = ratios * white[None, :]
    return xyz[0] if single else xyz


def eval_curve_1d(curve: CurveTag | ParaTag, x: np.ndarray) -> np.ndarray:
    """评估单通道 ICC 曲线（curv 或 para FunctionType 0–4），输入输出均为 [0, 1] float64。"""
    v = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    if isinstance(curve, CurveTag):
        if curve.count == 0:
            return v
        if curve.count == 1 and curve.gamma is not None:
            return np.power(v, float(curve.gamma))
        if curve.values:
            table = np.asarray(curve.values, dtype=np.float64)
            if table.size == 1:
                return np.full_like(v, table[0])
            grid = np.linspace(0.0, 1.0, table.size, dtype=np.float64)
            return np.interp(v, grid, table)
        return v

    if isinstance(curve, ParaTag):
        ft = curve.function_type
        p = curve.params
        if ft == 0 and len(p) >= 1:
            g = p[0]
            return np.clip(np.power(v, g), 0.0, 1.0)
        if ft == 1 and len(p) >= 3:
            g, a, b = p[:3]
            thr = -b / a if abs(a) > 1e-12 else 0.0
            base = np.maximum(a * v + b, 0.0)
            y = np.where(v >= thr, np.power(base, g), 0.0)
            return np.clip(y, 0.0, 1.0)
        if ft == 2 and len(p) >= 4:
            g, a, b, c = p[:4]
            thr = -b / a if abs(a) > 1e-12 else 0.0
            base = np.maximum(a * v + b, 0.0)
            y = np.where(v >= thr, np.power(base, g) + c, c)
            return np.clip(y, 0.0, 1.0)
        if ft == 3 and len(p) >= 5:
            g, a, b, c, d = p[:5]
            base = np.maximum(a * v + b, 0.0)
            y = np.where(v >= d, np.power(base, g), c * v)
            return np.clip(y, 0.0, 1.0)
        if ft == 4 and len(p) >= 7:
            g, a, b, c, d, e, f = p[:7]
            base = np.maximum(a * v + b, 0.0)
            y = np.where(v >= d, np.power(base, g) + e, c * v + f)
            return np.clip(y, 0.0, 1.0)
    return v


def _eval_curve_inverse_1d(curve: CurveTag | ParaTag, y: np.ndarray, samples: int = 4096) -> np.ndarray:
    """单调 ICC 曲线的高精度数值逆映射（用于 Matrix-TRC 逆变换）。"""
    yv = np.clip(np.asarray(y, dtype=np.float64), 0.0, 1.0)
    if isinstance(curve, CurveTag) and curve.count == 0:
        return yv
    if isinstance(curve, CurveTag) and curve.count == 1 and curve.gamma and curve.gamma > 0:
        return np.power(yv, 1.0 / float(curve.gamma))
    xs = np.linspace(0.0, 1.0, samples, dtype=np.float64)
    ys = eval_curve_1d(curve, xs)
    # 保证非递减以支持 np.interp 反查
    ys_mono = np.maximum.accumulate(ys)
    return np.interp(yv, ys_mono, xs)


def interpolate_clut(
    table: np.ndarray,
    grid_shape: tuple[int, ...],
    values: np.ndarray,
    method: InterpolationMethod = "simplex",
) -> np.ndarray:
    """高维规则 CLUT 浮点插值。

    参数:
        table: 展平的 CLUT 数组，形状 ``(prod(grid_shape), out_ch)``，float64。
        grid_shape: 各输入通道格点数，长度 ``d = in_ch``。
        values: 输入坐标 ``(N, d)``，范围 ``[0, 1]``。
        method: ``"simplex"``（Kuhn 单纯形：3D 四面体 / 4D 五胞体）或 ``"multilinear"``。
    """
    pts = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    n, d = pts.shape
    out_ch = table.shape[1]

    dims = np.asarray(grid_shape, dtype=np.int64)
    # 兼容某通道仅 1 格点的退化情况
    max_idx = np.maximum(dims - 2, 0)
    scale = np.maximum(dims - 1, 0).astype(np.float64)

    g = pts * scale[None, :]
    i0 = np.minimum(np.floor(g).astype(np.int64), max_idx[None, :])
    frac = np.where(dims[None, :] > 1, g - i0, 0.0)

    strides = np.ones(d, dtype=np.int64)
    for k in range(d - 2, -1, -1):
        strides[k] = strides[k + 1] * dims[k + 1]
    # 退化维（dim==1）步长置 0，避免越界
    step_strides = np.where(dims > 1, strides, 0)

    base = i0 @ strides  # (N,)

    if method == "simplex":
        # 广义 Kuhn 三角剖分：按各维小数分量降序排列，仅访问 d+1 个单纯形顶点
        order = np.argsort(-frac, axis=1)  # (N, d)
        sorted_f = np.take_along_axis(frac, order, axis=1)  # f_pi(0) >= f_pi(1) >= ... >= f_pi(d-1)

        out = np.zeros((n, out_ch), dtype=np.float64)
        cur_idx = base.copy()
        w0 = 1.0 - sorted_f[:, 0]
        out += w0[:, None] * table[cur_idx]

        for k in range(d):
            cur_idx = cur_idx + step_strides[order[:, k]]
            wk = (
                sorted_f[:, k] - sorted_f[:, k + 1]
                if k < d - 1
                else sorted_f[:, k]
            )
            out += wk[:, None] * table[cur_idx]
        return out

    if method == "multilinear":
        out = np.zeros((n, out_ch), dtype=np.float64)
        one_minus_f = 1.0 - frac
        for mask in range(1 << d):
            offset = 0
            weight = np.ones(n, dtype=np.float64)
            for k in range(d):
                if (mask >> k) & 1:
                    offset += int(step_strides[k])
                    weight *= frac[:, k]
                else:
                    weight *= one_minus_f[:, k]
            out += weight[:, None] * table[base + offset]
        return out

    raise ValueError(f"不支持的 CLUT 插值方法: {method!r}（仅支持 simplex / multilinear）")


def _apply_lut_1d_tables(
    x: np.ndarray,
    flat_table: np.ndarray,
    channels: int,
    entries: int,
) -> np.ndarray:
    """对 (N, C) 输入施加 mft1/mft2 每通道 1D 查找表（线性插值）。"""
    out = np.empty_like(x, dtype=np.float64)
    grid = np.linspace(0.0, 1.0, entries, dtype=np.float64)
    for ch in range(channels):
        tbl = flat_table[ch * entries : (ch + 1) * entries]
        out[:, ch] = np.interp(np.clip(x[:, ch], 0.0, 1.0), grid, tbl)
    return out


def _eval_lut_tag(
    tag: Lut8Tag | Lut16Tag | LutAToBTag,
    values: np.ndarray,
    *,
    input_is_xyz: bool = False,
    interpolation: InterpolationMethod = "simplex",
) -> tuple[np.ndarray, str]:
    """评估单个 mft1 / mft2 / mAB / mBA tag，返回 (归一化 [0,1] 输出, lab 编码模式)。

    lab 编码模式：
    - ``"v2_16"``：lut16Type legacy 16-bit Lab（L=u*65535/65280*100, ab=u*65535/256-128）
    - ``"v4_norm"``：lut8Type 与 mAB/mBA 标准归一化 Lab（L=u*100, ab=u*255-128）
    """
    x = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    if x.ndim == 1:
        x = x.reshape(1, -1)

    if isinstance(tag, (Lut8Tag, Lut16Tag)):
        in_ch = tag.input_channels
        out_ch = tag.output_channels
        if x.shape[1] != in_ch:
            raise ValueError(f"LUT 输入通道不匹配：期望 {in_ch}，得到 {x.shape[1]}")
        is_16 = isinstance(tag, Lut16Tag)
        max_val = 65535.0 if is_16 else 255.0
        in_entries = tag.input_entries if is_16 else 256
        out_entries = tag.output_entries if is_16 else 256

        # ICC.1:2022 Clause 10.8/10.9: 仅当输入为 3 通道 XYZ 时施加 3x3 矩阵
        if input_is_xyz and in_ch == 3:
            mat = np.asarray(tag.matrix, dtype=np.float64).reshape(3, 3)
            x = x @ mat.T

        in_tbl = np.asarray(tag.input_table, dtype=np.float64) / max_val
        x = _apply_lut_1d_tables(x, in_tbl, in_ch, in_entries)

        clut = np.asarray(tag.clut, dtype=np.float64).reshape(-1, out_ch) / max_val
        grid_shape = (tag.clut_points,) * in_ch
        y = interpolate_clut(clut, grid_shape, x, method=interpolation)

        out_tbl = np.asarray(tag.output_table, dtype=np.float64) / max_val
        y = _apply_lut_1d_tables(y, out_tbl, out_ch, out_entries)
        return y, ("v2_16" if is_16 else "v4_norm")

    if isinstance(tag, LutAToBTag):
        in_ch = tag.input_channels
        out_ch = tag.output_channels
        if x.shape[1] != in_ch:
            raise ValueError(f"mAB/mBA 输入通道不匹配：期望 {in_ch}，得到 {x.shape[1]}")

        def _apply_curves(arr: np.ndarray, curves: tuple[CurveTag | ParaTag, ...]) -> np.ndarray:
            if not curves:
                return arr
            res = np.empty_like(arr, dtype=np.float64)
            for ch in range(arr.shape[1]):
                res[:, ch] = eval_curve_1d(curves[ch], arr[:, ch])
            return res

        def _apply_matrix(arr: np.ndarray, mat_vals: tuple[float, ...] | None) -> np.ndarray:
            if not mat_vals or len(mat_vals) < 12 or arr.shape[1] != 3:
                return arr
            mat = np.asarray(mat_vals[:9], dtype=np.float64).reshape(3, 3)
            off = np.asarray(mat_vals[9:12], dtype=np.float64)
            return np.clip(arr @ mat.T + off[None, :], 0.0, 1.0)

        def _apply_clut(arr: np.ndarray) -> np.ndarray:
            if not tag.has_clut or tag.clut is None or tag.clut_points is None:
                return arr
            max_v = 65535.0 if tag.clut_precision == 16 else 255.0
            clut = np.asarray(tag.clut, dtype=np.float64).reshape(-1, out_ch) / max_v
            return interpolate_clut(clut, tag.clut_points, arr, method=interpolation)

        if tag.kind == "AtoB":
            # A-curves -> CLUT -> M-curves -> Matrix -> B-curves
            cur = _apply_curves(x, tag.a_curves) if tag.has_a_curves else x
            if tag.has_clut:
                if tag.clut is None:
                    raise IccParseError("mAB CLUT 载荷不完整，无法评估")
                cur = _apply_clut(cur)
            if tag.has_m_curves:
                cur = _apply_curves(cur, tag.m_curves)
            if tag.has_matrix:
                cur = _apply_matrix(cur, tag.matrix)
            if tag.has_b_curves:
                cur = _apply_curves(cur, tag.b_curves)
            return cur, "v4_norm"
        else:
            # B-curves -> Matrix -> M-curves -> CLUT -> A-curves
            cur = _apply_curves(x, tag.b_curves) if tag.has_b_curves else x
            if tag.has_matrix:
                cur = _apply_matrix(cur, tag.matrix)
            if tag.has_m_curves:
                cur = _apply_curves(cur, tag.m_curves)
            if tag.has_clut:
                if tag.clut is None:
                    raise IccParseError("mBA CLUT 载荷不完整，无法评估")
                cur = _apply_clut(cur)
            if tag.has_a_curves:
                cur = _apply_curves(cur, tag.a_curves)
            return cur, "v4_norm"

    raise IccParseError(f"不支持的 LUT tag 类型：{type(tag).__name__}")


def _decode_pcs_to_lab(u: np.ndarray, pcs: str, lab_encoding: str) -> np.ndarray:
    """将 LUT 归一化输出 [0,1]^3 解码为 CIELAB（D50 PCS，float64）。"""
    if pcs == "Lab ":
        lab = np.empty((u.shape[0], 3), dtype=np.float64)
        if lab_encoding == "v2_16":
            # ICC.1:2022 Table 39 (lut16Type legacy 16-bit PCS Lab)
            lab[:, 0] = u[:, 0] * (65535.0 / 65280.0) * 100.0
            lab[:, 1] = u[:, 1] * (65535.0 / 256.0) - 128.0
            lab[:, 2] = u[:, 2] * (65535.0 / 256.0) - 128.0
        else:
            # ICC v4 / 8-bit normalized PCS Lab
            lab[:, 0] = u[:, 0] * 100.0
            lab[:, 1] = u[:, 1] * 255.0 - 128.0
            lab[:, 2] = u[:, 2] * 255.0 - 128.0
        return lab

    if pcs == "XYZ ":
        # u1Fixed15Number: 0x8000 -> 1.0, 0xFFFF -> 65535/32768
        xyz = u * (65535.0 / 32768.0)
        return xyz_to_lab_d50(xyz, ICC_D50_XYZ)

    raise IccParseError(f"不支持的 PCS 色彩空间：{pcs!r}")


def _encode_lab_to_pcs(lab: np.ndarray, pcs: str, lab_encoding: str) -> np.ndarray:
    """将 CIELAB（D50 PCS）编码为 B2A LUT 的 [0,1]^3 输入。"""
    pts = np.asarray(lab, dtype=np.float64).reshape(-1, 3)
    if pcs == "Lab ":
        u = np.empty_like(pts)
        if lab_encoding == "v2_16":
            u[:, 0] = (pts[:, 0] / 100.0) * (65280.0 / 65535.0)
            u[:, 1] = (pts[:, 1] + 128.0) * (256.0 / 65535.0)
            u[:, 2] = (pts[:, 2] + 128.0) * (256.0 / 65535.0)
        else:
            u[:, 0] = pts[:, 0] / 100.0
            u[:, 1] = (pts[:, 1] + 128.0) / 255.0
            u[:, 2] = (pts[:, 2] + 128.0) / 255.0
        return np.clip(u, 0.0, 1.0)

    if pcs == "XYZ ":
        xyz = lab_to_xyz_d50(pts, ICC_D50_XYZ)
        return np.clip(xyz * (32768.0 / 65535.0), 0.0, 1.0)

    raise IccParseError(f"不支持的 PCS 色彩空间：{pcs!r}")


class IccEvaluator:
    """单个 ICC profile 的纯浮点评估器（线程安全、可缓存复用）。"""

    def __init__(self, icc_bytes: bytes) -> None:
        self.sha256 = hashlib.sha256(icc_bytes).hexdigest()
        self.info: ProfileInfo = load_profile(icc_bytes)
        self.header: ProfileHeader = self.info.header
        self.color_space: str = self.header.color_space.strip().upper()
        self.pcs: str = self.header.pcs
        self.tags: dict[str, object] = self.info.tag_values

        wtpt = self.tags.get("wtpt")
        if isinstance(wtpt, XyzTag) and wtpt.values:
            self.media_white_xyz = np.asarray(wtpt.values[0], dtype=np.float64)
        else:
            self.media_white_xyz = ICC_D50_XYZ.copy()

        self._matrix_rgb: np.ndarray | None = None
        self._trc_rgb: tuple[CurveTag | ParaTag, CurveTag | ParaTag, CurveTag | ParaTag] | None = None
        self._init_matrix_trc()

        self._ktrc: CurveTag | ParaTag | None = None
        kt = self.tags.get("kTRC")
        if isinstance(kt, (CurveTag, ParaTag)):
            self._ktrc = kt

    def _init_matrix_trc(self) -> None:
        r_xyz = self.tags.get("rXYZ")
        g_xyz = self.tags.get("gXYZ")
        b_xyz = self.tags.get("bXYZ")
        r_trc = self.tags.get("rTRC")
        g_trc = self.tags.get("gTRC")
        b_trc = self.tags.get("bTRC")
        if (
            isinstance(r_xyz, XyzTag) and r_xyz.values
            and isinstance(g_xyz, XyzTag) and g_xyz.values
            and isinstance(b_xyz, XyzTag) and b_xyz.values
            and isinstance(r_trc, (CurveTag, ParaTag))
            and isinstance(g_trc, (CurveTag, ParaTag))
            and isinstance(b_trc, (CurveTag, ParaTag))
        ):
            self._matrix_rgb = np.column_stack([
                np.asarray(r_xyz.values[0], dtype=np.float64),
                np.asarray(g_xyz.values[0], dtype=np.float64),
                np.asarray(b_xyz.values[0], dtype=np.float64),
            ])
            self._trc_rgb = (r_trc, g_trc, b_trc)

    @property
    def channels(self) -> int:
        return {"CMYK": 4, "RGB": 3, "GRAY": 1, "LAB": 3, "XYZ": 3}.get(self.color_space, 3)

    def _pick_lut(self, candidates: tuple[str, ...]) -> Lut8Tag | Lut16Tag | LutAToBTag | None:
        for sig in candidates:
            tag = self.tags.get(sig)
            if isinstance(tag, (Lut8Tag, Lut16Tag)):
                return tag
            if isinstance(tag, LutAToBTag):
                if not tag.has_clut or tag.clut is not None:
                    return tag
        return None

    @property
    def supports_forward(self) -> bool:
        if self.info.version_family == "v5-iccMAX":
            return False
        if self._pick_lut(_A2B_CANDIDATES["relative"]) is not None:
            return True
        if self.color_space == "RGB" and self._matrix_rgb is not None:
            return True
        if self.color_space == "GRAY" and self._ktrc is not None:
            return True
        return False

    @property
    def supports_inverse(self) -> bool:
        if self.info.version_family == "v5-iccMAX":
            return False
        if self._pick_lut(_B2A_CANDIDATES["relative"]) is not None:
            return True
        if self.color_space == "RGB" and self._matrix_rgb is not None and self._trc_rgb is not None:
            return True
        if self.color_space == "GRAY" and self._ktrc is not None:
            return True
        return False

    def _apply_absolute_scaling(self, lab_rel: np.ndarray) -> np.ndarray:
        """相对比色 PCS Lab → 绝对比色 Lab（按 wtpt / D50_PCS 缩放 XYZ，保留纸白偏色）。"""
        scale = self.media_white_xyz / ICC_D50_XYZ
        if np.allclose(scale, 1.0, atol=1e-4):
            return lab_rel
        xyz_rel = lab_to_xyz_d50(lab_rel, ICC_D50_XYZ)
        xyz_abs = xyz_rel * scale[None, :]
        return xyz_to_lab_d50(xyz_abs, ICC_D50_XYZ)

    def device_to_lab(
        self,
        values: np.ndarray,
        *,
        intent: EvalIntent = "relative",
        interpolation: InterpolationMethod = "simplex",
    ) -> np.ndarray:
        """设备通道值 (N, C) [0, 1] → D50 PCS CIELAB (N, 3) float64。"""
        pts = np.asarray(values, dtype=np.float64)
        single = pts.ndim == 1
        arr = pts.reshape(1, -1) if single else pts
        if arr.shape[1] != self.channels:
            raise ValueError(f"输入通道数 {arr.shape[1]} 与 ICC 设备空间 {self.color_space}（{self.channels} 通道）不符")

        lut = self._pick_lut(_A2B_CANDIDATES.get(intent, _A2B_CANDIDATES["relative"]))
        if lut is not None:
            u, lab_enc = _eval_lut_tag(
                lut,
                arr,
                input_is_xyz=(self.color_space == "XYZ"),
                interpolation=interpolation,
            )
            lab = _decode_pcs_to_lab(u, self.pcs, lab_enc)
        elif self.color_space == "RGB" and self._matrix_rgb is not None and self._trc_rgb is not None:
            lin = np.empty_like(arr, dtype=np.float64)
            for ch in range(3):
                lin[:, ch] = eval_curve_1d(self._trc_rgb[ch], arr[:, ch])
            xyz = lin @ self._matrix_rgb.T
            lab = xyz_to_lab_d50(xyz, ICC_D50_XYZ)
        elif self.color_space == "GRAY" and self._ktrc is not None:
            lin_y = eval_curve_1d(self._ktrc, arr[:, 0])
            xyz = lin_y[:, None] * ICC_D50_XYZ[None, :]
            lab = xyz_to_lab_d50(xyz, ICC_D50_XYZ)
        else:
            raise IccParseError(f"该 ICC（{self.info.version_family}/{self.color_space}）不含可评估的正向变换表")

        if intent == "absolute":
            lab = self._apply_absolute_scaling(lab)
        return lab[0] if single else lab

    def device_to_xyz(
        self,
        values: np.ndarray,
        *,
        intent: EvalIntent = "relative",
        interpolation: InterpolationMethod = "simplex",
    ) -> np.ndarray:
        """设备通道值 (N, C) [0, 1] → D50 PCS CIEXYZ (N, 3)（0-1 标度，float64）。"""
        lab = self.device_to_lab(values, intent=intent, interpolation=interpolation)
        return lab_to_xyz_d50(lab, ICC_D50_XYZ)

    def lab_to_device(
        self,
        lab: np.ndarray,
        *,
        intent: EvalIntent = "relative",
        interpolation: InterpolationMethod = "simplex",
    ) -> np.ndarray:
        """D50 PCS CIELAB (N, 3) → 设备通道值 (N, C) [0, 1] float64（基于 B2A 或逆矩阵）。"""
        pts = np.asarray(lab, dtype=np.float64)
        single = pts.ndim == 1
        arr = pts.reshape(1, 3) if single else pts.reshape(-1, 3)

        if intent == "absolute":
            scale = self.media_white_xyz / ICC_D50_XYZ
            if not np.allclose(scale, 1.0, atol=1e-4) and np.all(scale > 1e-6):
                xyz = lab_to_xyz_d50(arr, ICC_D50_XYZ) / scale[None, :]
                arr = xyz_to_lab_d50(xyz, ICC_D50_XYZ)

        lut = self._pick_lut(_B2A_CANDIDATES.get(intent, _B2A_CANDIDATES["relative"]))
        if lut is not None:
            lab_enc = "v2_16" if isinstance(lut, Lut16Tag) else "v4_norm"
            u_in = _encode_lab_to_pcs(arr, self.pcs, lab_enc)
            dev, _ = _eval_lut_tag(
                lut,
                u_in,
                input_is_xyz=(self.pcs == "XYZ "),
                interpolation=interpolation,
            )
            dev = np.clip(dev, 0.0, 1.0)
        elif self.color_space == "RGB" and self._matrix_rgb is not None and self._trc_rgb is not None:
            xyz = lab_to_xyz_d50(arr, ICC_D50_XYZ)
            inv_mat = np.linalg.inv(self._matrix_rgb)
            lin = np.clip(xyz @ inv_mat.T, 0.0, 1.0)
            dev = np.empty_like(lin)
            for ch in range(3):
                dev[:, ch] = _eval_curve_inverse_1d(self._trc_rgb[ch], lin[:, ch])
        elif self.color_space == "GRAY" and self._ktrc is not None:
            xyz = lab_to_xyz_d50(arr, ICC_D50_XYZ)
            lin_y = np.clip(xyz[:, 1], 0.0, 1.0)
            dev = _eval_curve_inverse_1d(self._ktrc, lin_y).reshape(-1, 1)
        else:
            raise IccParseError(f"该 ICC（{self.info.version_family}/{self.color_space}）不含可评估的逆向变换表")

        return dev[0] if single else dev


def get_evaluator(icc_bytes: bytes) -> IccEvaluator:
    """按内容 SHA-256 缓存获取 IccEvaluator（线程安全 LRU）。"""
    key = hashlib.sha256(icc_bytes).hexdigest()[:16]
    with _eval_lock:
        hit = _eval_cache.get(key)
        if hit is not None:
            _eval_cache.move_to_end(key)
            return hit
    ev = IccEvaluator(icc_bytes)
    with _eval_lock:
        _eval_cache[key] = ev
        _eval_cache.move_to_end(key)
        while len(_eval_cache) > _EVAL_CACHE_MAX:
            _eval_cache.popitem(last=False)
    return ev


def evict_evaluator_cache(sha16: str) -> None:
    """按 16 位 SHA 前缀清理浮点评估器缓存。"""
    with _eval_lock:
        _eval_cache.pop(sha16, None)


def eval_device_to_lab(
    icc_bytes: bytes,
    values: np.ndarray,
    *,
    intent: EvalIntent = "relative",
    interpolation: InterpolationMethod = "simplex",
) -> np.ndarray:
    """便捷入口：设备值 [0,1] → D50 PCS CIELAB（float64）。"""
    return get_evaluator(icc_bytes).device_to_lab(
        values,
        intent=intent,
        interpolation=interpolation,
    )


def eval_lab_to_device(
    icc_bytes: bytes,
    lab: np.ndarray,
    *,
    intent: EvalIntent = "relative",
    interpolation: InterpolationMethod = "simplex",
) -> np.ndarray:
    """便捷入口：D50 PCS CIELAB → 设备值 [0,1]（float64）。"""
    return get_evaluator(icc_bytes).lab_to_device(
        lab,
        intent=intent,
        interpolation=interpolation,
    )
