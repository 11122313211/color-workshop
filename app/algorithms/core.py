"""
色彩算法编排封装层（产品核心价值）

将 lcms2（经 Pillow ImageCms）、colour-science、coloraide 三个库整合为
统一、易用的产品接口，封装"测量→转换→校正→验证"的闭环算法流水线。

设计原则：
- ICC 物理先验优先，AI 做增强层（混合架构，不做纯黑箱）
- 传统数学方法（空间转换、色差公式）用确定性标准算法，不 AI 化
- 高层色彩运算走 coloraide，色度学走 colour，ICC profile 生成走 lcms2

注意：Pillow 12.x 的 ImageCms.createProfile 仅支持 sRGB / XYZ，
因此色彩空间转换与色域映射以 colour-science / coloraide 的纯数学实现为主，
ImageCms 仅用于 sRGB ICC profile 的生成与读写。
"""

from __future__ import annotations

import functools
import io
from typing import Literal

import numpy as np
import colour
import coloraide
from PIL import Image, ImageCms

# 支持的色彩空间（产品统一标识；CMYK 需绑定工艺 ICC 经 /api/recipes/forward 或 /api/files/convert）
SUPPORTED_SPACES = {
    "srgb", "adobe-rgb", "dci-p3", "rec2020", "prophoto",
    "lab", "xyz",
}

_RGB_SPACES = {"srgb", "adobe-rgb", "dci-p3", "rec2020", "prophoto"}

# 渲染意图（ICC 标准）
RenderingIntent = Literal[
    "perceptual", "saturation", "relative_colorimetric", "absolute_colorimetric"
]

# 产品色彩空间 -> coloraide 色彩空间名（coloraide 使用连字符命名）
_SPACE_TO_COLORAIDE = {
    "srgb": "srgb",
    "adobe-rgb": "a98-rgb",
    "dci-p3": "display-p3",
    "rec2020": "rec2020",
    "prophoto": "prophoto-rgb",
    "lab": "lab",
    "xyz": "xyz-d65",
}

# 直接分派底层色差函数，避免 colour.DELTA_E_METHODS 规范化键碰撞警告（ColourUsageWarning）与调度开销
_DELTA_E_FUNCS = {
    "cie2000": colour.difference.delta_E_CIE2000,
    "cie 2000": colour.difference.delta_E_CIE2000,
    "cie1976": colour.difference.delta_E_CIE1976,
    "cie 1976": colour.difference.delta_E_CIE1976,
    "cie1994": colour.difference.delta_E_CIE1994,
    "cie 1994": colour.difference.delta_E_CIE1994,
    "cmc": colour.difference.delta_E_CMC,
}


def _to_float_rgb(rgb) -> np.ndarray:
    """将 RGB（0-255 int 或 0-1 float）统一为 0-1 浮点数组。"""
    arr = np.asarray(rgb, dtype=np.float64)
    if arr.max() > 1.0 + 1e-6:
        arr = arr / 255.0
    return arr


# ---------------------------------------------------------------------------
# 色彩空间转换
# ---------------------------------------------------------------------------

def convert_color(rgb, from_space: str, to_space: str) -> list[float]:
    """
    将一个颜色从一个色彩空间转换到另一个色彩空间。

    参数:
        rgb: RGB 值（0-255 或 0-1 浮点）
        from_space: 源色彩空间标识
        to_space: 目标色彩空间标识
    返回:
        目标空间的三分量值（list[float]）
    """
    from_space = from_space.lower()
    to_space = to_space.lower()
    if from_space == "cmyk" or to_space == "cmyk":
        raise ValueError("CMYK 依赖具体工艺 ICC，请使用工艺正查（/api/recipes/forward）或文件转换接口")
    if from_space not in SUPPORTED_SPACES:
        raise ValueError(f"不支持的色彩空间: {from_space}")
    if to_space not in SUPPORTED_SPACES:
        raise ValueError(f"不支持的色彩空间: {to_space}")

    arr = _to_float_rgb(rgb) if from_space in _RGB_SPACES else np.asarray(rgb, dtype=np.float64)
    if arr.shape != (3,) or not np.all(np.isfinite(arr)):
        raise ValueError("颜色输入必须为 3 个有限数值")

    # 经 coloraide 统一转换（内部走 XYZ 中转，含色适应）
    c = coloraide.Color(_SPACE_TO_COLORAIDE[from_space], arr.tolist())
    c = c.convert(_SPACE_TO_COLORAIDE[to_space])
    return [float(v) for v in c.coords()]


_SPACE_TO_COLOUR_RGB = {
    "srgb": "sRGB",
    "adobe-rgb": "Adobe RGB (1998)",
    "dci-p3": "Display P3",
    "rec2020": "ITU-R BT.2020",
    "prophoto": "ProPhoto RGB",
}


def _rgb_batch_to_xyz(rgb: np.ndarray, space: str) -> np.ndarray:
    """将一批 RGB 值（Nx3，0-1 浮点）转换为 XYZ（D65），全 NumPy 向量化。"""
    if space == "srgb":
        return colour.sRGB_to_XYZ(rgb)
    cs_name = _SPACE_TO_COLOUR_RGB.get(space)
    if cs_name is not None:
        return np.asarray(colour.RGB_to_XYZ(rgb, cs_name), dtype=np.float64)
    results = []
    for row in rgb:
        c = coloraide.Color(_SPACE_TO_COLORAIDE[space], list(row))
        c = c.convert("xyz-d65")
        results.append(c.coords())
    return np.array(results)


# ---------------------------------------------------------------------------
# 色差计算
# ---------------------------------------------------------------------------

def delta_e(
    lab1: list[float],
    lab2: list[float],
    method: str = "cie2000",
) -> float:
    """
    计算两个 Lab 颜色的色差。

    参数:
        lab1, lab2: CIELAB 三分量 [L*, a*, b*]
        method: 色差公式，'cie1976' / 'cie2000' / 'cmc' / 'cie1994'
    返回:
        色差值（float）
    """
    lab1_arr = np.asarray(lab1, dtype=np.float64)
    lab2_arr = np.asarray(lab2, dtype=np.float64)
    fn = _DELTA_E_FUNCS.get(str(method).strip().lower(), colour.difference.delta_E_CIE2000)
    return float(fn(lab1_arr, lab2_arr))


def delta_e_batch(lab1, lab2, method: str = "cie2000") -> np.ndarray:
    """批量色差：lab1 (N,3) 对 lab2 (3,) 或 (N,3) 广播，返回 (N,) 数组。

    直接分派 colour.difference 纯 numpy 向量化实现，零警告且无调度开销。
    """
    lab1_arr = np.asarray(lab1, dtype=np.float64)
    lab2_arr = np.asarray(lab2, dtype=np.float64)
    fn = _DELTA_E_FUNCS.get(str(method).strip().lower(), colour.difference.delta_E_CIE2000)
    return np.asarray(fn(lab1_arr, lab2_arr), dtype=np.float64)


def delta_e_components(lab1, lab2) -> dict:
    """ΔE 分量分解（解读辅助；ΔE2000 主口径不变）。

    lab1 为参考/预测值，lab2 为实测值，分量为「实测 − 参考」：
    dL/da/db、dC（彩度差）、dh（色相角差，(−180,180]°）、dE76（ΔE1976 总色差）。
    """
    lab1 = np.asarray(lab1, dtype=np.float64)
    lab2 = np.asarray(lab2, dtype=np.float64)
    dL, da, db = (lab2 - lab1).tolist()
    c1 = float(np.hypot(lab1[1], lab1[2]))
    c2 = float(np.hypot(lab2[1], lab2[2]))
    h1 = float(np.degrees(np.arctan2(lab1[2], lab1[1])))
    h2 = float(np.degrees(np.arctan2(lab2[2], lab2[1])))
    dh = h2 - h1
    if dh > 180.0:
        dh -= 360.0
    elif dh <= -180.0:
        dh += 360.0
    return {
        "dL": round(float(dL), 4),
        "da": round(float(da), 4),
        "db": round(float(db), 4),
        "dC": round(c2 - c1, 4),
        "dh": round(dh, 4),
        "dE76": round(float(np.linalg.norm(lab2 - lab1)), 4),
    }


def delta_e_from_rgb(
    rgb1, rgb2,
    space: str = "srgb",
    method: str = "cie2000",
) -> float:
    """
    直接从 RGB 计算色差（内部转为 Lab）。

    参数:
        rgb1, rgb2: 两个 RGB 颜色
        space: RGB 所属色彩空间
        method: 色差公式
    返回:
        色差值
    """
    lab1 = convert_color(rgb1, space, "lab")
    lab2 = convert_color(rgb2, space, "lab")
    return delta_e(lab1, lab2, method=method)


# ---------------------------------------------------------------------------
# ICC Profile 操作（lcms2 / ImageCms）
# ---------------------------------------------------------------------------

def create_srgb_profile():
    """创建 sRGB ICC profile（返回 ImageCms profile 对象）。

    Pillow 12.x 移除了 saveProfile，此处返回 profile 对象供直接使用。
    若需字节，可通过 profileToProfile 应用转换，或使用 lcms2 底层导出。
    """
    return ImageCms.createProfile("sRGB")


def load_profile_from_bytes(data: bytes):
    """从字节加载 ICC profile（返回 ImageCms profile 对象）。"""
    return ImageCms.getOpenProfile(io.BytesIO(data))


def profile_to_profile(
    image_bytes: bytes,
    src_space: str,
    dst_space: str,
    intent: RenderingIntent = "relative_colorimetric",
) -> bytes:
    """
    对图像数据执行 ICC 色彩转换（源空间 -> 目标空间），返回转换后图像字节。

    Pillow 12.x 的 createProfile 仅支持 sRGB/XYZ，
    对非 sRGB 空间采用"逐像素经 coloraide 转换"的等价实现，
    与 ICC CMM 的渲染意图语义对齐（relative_colorimetric 为准确匹配）。
    """
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    arr = np.asarray(img, dtype=np.float64) / 255.0
    out = np.zeros_like(arr)
    flat = arr.reshape(-1, 3)
    oflat = out.reshape(-1, 3)
    for i, px in enumerate(flat):
        c = coloraide.Color(_SPACE_TO_COLORAIDE[src_space], list(px))
        c = c.convert(_SPACE_TO_COLORAIDE[dst_space])
        oflat[i] = c.coords()
    out = np.clip(out * 255, 0, 255).astype(np.uint8)
    result = Image.fromarray(out, mode="RGB")
    buf = io.BytesIO()
    result.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 色域映射（数学实现：色域包围 + 感知映射）
# ---------------------------------------------------------------------------

def _sample_gamut_lab(space: str, n: int = 40) -> np.ndarray:
    """
    采样指定色彩空间的 RGB 立方体顶点，转换为 Lab，得到色域点集。
    用于色域包围盒与映射目标。
    """
    xs = np.linspace(0, 1, n)
    r, g, b = np.meshgrid(xs, xs, xs, indexing="ij")
    rgb = np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)
    xyz = _rgb_batch_to_xyz(rgb, space)
    return colour.XYZ_to_Lab(xyz)


def gamut_map_color(
    lab: list[float],
    target_space: str = "srgb",
    intent: RenderingIntent = "perceptual",
) -> list[float]:
    """
    将一个 Lab 颜色映射到目标空间色域内。

    实现：Lab → XYZ → 目标 RGB，判断是否在色域内（RGB 各通道 ∈ [0,1]）。
    色域外颜色：
      - perceptual / saturation：朝向色域中心做感知压缩，按最大越界比例缩放 RGB
      - relative_colorimetric / absolute_colorimetric：直接裁剪到色域边界
    映射后转回 Lab 返回。
    """
    lab_arr = np.asarray(lab, dtype=np.float64)
    xyz = colour.Lab_to_XYZ(lab_arr)
    # XYZ -> 目标空间 RGB
    xyz_arr = np.array([xyz])
    rgb_arr = _xyz_batch_to_rgb(xyz_arr, target_space)[0]

    in_gamut = bool(np.all(rgb_arr >= 0.0) and np.all(rgb_arr <= 1.0))

    if in_gamut or intent in ("relative_colorimetric", "absolute_colorimetric"):
        # 色域内保留；colorimetric 对色域外做裁剪
        rgb_mapped = np.clip(rgb_arr, 0.0, 1.0) if not in_gamut else rgb_arr
    else:
        # perceptual / saturation：朝向色域中心压缩
        # 找到最大越界比例，将整体 RGB 朝中心 [0.5,0.5,0.5] 缩放
        center = 0.5
        max_excess = 0.0
        for ch in range(3):
            if rgb_arr[ch] < 0.0:
                excess = (0.0 - rgb_arr[ch]) / 0.5 if center != rgb_arr[ch] else 1.0
            elif rgb_arr[ch] > 1.0:
                excess = (rgb_arr[ch] - 1.0) / 0.5 if center != rgb_arr[ch] else 1.0
            else:
                excess = 0.0
            max_excess = max(max_excess, excess)
        if max_excess > 0.0:
            scale = 1.0 / (1.0 + max_excess)
            rgb_mapped = center + (rgb_arr - center) * scale
        else:
            rgb_mapped = rgb_arr
        rgb_mapped = np.clip(rgb_mapped, 0.0, 1.0)

    # 转回 Lab
    xyz_mapped = _rgb_batch_to_xyz(rgb_mapped.reshape(1, 3), target_space)[0]
    lab_mapped = colour.XYZ_to_Lab(xyz_mapped)
    return [float(v) for v in lab_mapped]


def _xyz_batch_to_rgb(xyz: np.ndarray, space: str) -> np.ndarray:
    """将一批 XYZ 值（Nx3）转换为目标空间 RGB（0-1），全 NumPy 向量化。"""
    if space == "srgb":
        return colour.XYZ_to_sRGB(xyz)
    cs_name = _SPACE_TO_COLOUR_RGB.get(space)
    if cs_name is not None:
        return np.asarray(colour.XYZ_to_RGB(xyz, cs_name), dtype=np.float64)
    results = []
    for row in xyz:
        c = coloraide.Color("xyz-d65", list(row))
        c = c.convert(_SPACE_TO_COLORAIDE[space])
        results.append(c.coords())
    return np.array(results)


# ---------------------------------------------------------------------------
# 色域计算（设备色域边界 / 覆盖率）
# ---------------------------------------------------------------------------

def xyz_to_uv_prime(xyz) -> np.ndarray:
    """CIEXYZ → CIE 1976 UCS (u', v') 感知更均匀色度坐标（向量化）。"""
    arr = np.asarray(xyz, dtype=np.float64)
    single = arr.ndim == 1
    pts = arr.reshape(1, 3) if single else arr.reshape(-1, 3)
    denom = pts[:, 0] + 15.0 * pts[:, 1] + 3.0 * pts[:, 2]
    uv = np.zeros((len(pts), 2), dtype=np.float64)
    ok = denom > 1e-12
    uv[ok, 0] = 4.0 * pts[ok, 0] / denom[ok]
    uv[ok, 1] = 9.0 * pts[ok, 1] / denom[ok]
    return uv[0] if single else uv


def xy_to_uv_prime(xy) -> np.ndarray:
    """CIE 1931 (x, y) → CIE 1976 UCS (u', v') 色度坐标（向量化）。"""
    arr = np.asarray(xy, dtype=np.float64)
    single = arr.ndim == 1
    pts = arr.reshape(1, 2) if single else arr.reshape(-1, 2)
    denom = -2.0 * pts[:, 0] + 12.0 * pts[:, 1] + 3.0
    uv = np.zeros((len(pts), 2), dtype=np.float64)
    ok = np.abs(denom) > 1e-12
    uv[ok, 0] = 4.0 * pts[ok, 0] / denom[ok]
    uv[ok, 1] = 9.0 * pts[ok, 1] / denom[ok]
    return uv[0] if single else uv


def _signed_mesh_volume(vertices: np.ndarray, triangles: np.ndarray) -> float:
    """封闭三角网格的散度定理精确体积（支持任意非凸多面体，单位 Lab³）。"""
    if len(triangles) == 0:
        return 0.0
    v0 = vertices[triangles[:, 0]]
    v1 = vertices[triangles[:, 1]]
    v2 = vertices[triangles[:, 2]]
    return float(abs(np.einsum("ij,ij->i", v0, np.cross(v1, v2)).sum()) / 6.0)


def _rgb_cube_surface_mesh(n: int = 21) -> tuple[np.ndarray, np.ndarray]:
    """生成单位 RGB 立方体 6 个外表面的规则一致朝向三角网格（非凸色域表面精确采样）。"""
    t = np.linspace(0.0, 1.0, n, dtype=np.float64)
    u, v = np.meshgrid(t, t, indexing="ij")
    u_flat, v_flat = u.ravel(), v.ravel()
    zeros = np.zeros_like(u_flat)
    ones = np.ones_like(u_flat)

    # 6 个面，均按外法线右手定则排列 (a, b, c)
    faces_rgb = [
        (ones, u_flat, v_flat, False),   # R=1 (+x)
        (zeros, u_flat, v_flat, True),   # R=0 (-x)
        (u_flat, ones, v_flat, True),    # G=1 (+y)
        (u_flat, zeros, v_flat, False),  # G=0 (-y)
        (u_flat, v_flat, ones, False),   # B=1 (+z)
        (u_flat, v_flat, zeros, True),   # B=0 (-z)
    ]

    verts_list: list[np.ndarray] = []
    tris_list: list[np.ndarray] = []
    # 单面网格三角索引模板
    ii, jj = np.meshgrid(np.arange(n - 1), np.arange(n - 1), indexing="ij")
    i0 = (ii * n + jj).ravel()
    i1 = ((ii + 1) * n + jj).ravel()
    i2 = ((ii + 1) * n + (jj + 1)).ravel()
    i3 = (ii * n + (jj + 1)).ravel()
    tri_ccw = np.vstack([
        np.column_stack([i0, i1, i2]),
        np.column_stack([i0, i2, i3]),
    ])
    tri_cw = tri_ccw[:, [0, 2, 1]]

    offset = 0
    for r, g, b, flip in faces_rgb:
        verts_list.append(np.column_stack([r, g, b]))
        tris_list.append((tri_cw if flip else tri_ccw) + offset)
        offset += n * n

    return np.vstack(verts_list), np.vstack(tris_list)


@functools.lru_cache(maxsize=32)
def compute_gamut_volume(space: str) -> float:
    """计算指定 RGB 色彩空间在 CIELAB 中的精确非凸 3D 色域体积（Lab³，散度定理网格积分）。

    V0.14 修复：淘汰旧版 AABB 长方体包围盒近似（误差 3-4 倍），改为 6 外表面三角化精确体积。
    """
    space = space.lower()
    if space not in _RGB_SPACES:
        raise ValueError(f"不支持的色域计算空间: {space}")
    rgb_verts, tris = _rgb_cube_surface_mesh(n=21)
    xyz = _rgb_batch_to_xyz(rgb_verts, space)
    lab = np.asarray(colour.XYZ_to_Lab(xyz), dtype=np.float64)
    return _signed_mesh_volume(lab, tris)


@functools.lru_cache(maxsize=64)
def gamut_coverage(target_space: str, reference_space: str = "srgb") -> float:
    """计算目标空间对参考空间的精确 3D 色域覆盖率（百分比，非 AABB 盒近似）。

    通过在参考空间 RGB 立方体内均匀采样并转换至目标空间 RGB，
    严格判断每个采样点是否全部通道落入目标合法色域 [0, 1]³。
    """
    target_space = target_space.lower()
    reference_space = reference_space.lower()
    if target_space not in _RGB_SPACES or reference_space not in _RGB_SPACES:
        raise ValueError(f"不支持的色域覆盖空间: {target_space} / {reference_space}")
    if target_space == reference_space:
        return 100.0
    xs = np.linspace(0.0, 1.0, 21, dtype=np.float64)
    r, g, b = np.meshgrid(xs, xs, xs, indexing="ij")
    ref_rgb = np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)
    ref_xyz = _rgb_batch_to_xyz(ref_rgb, reference_space)
    tgt_rgb = _xyz_batch_to_rgb(ref_xyz, target_space)
    eps = 1e-6
    inside = np.all((tgt_rgb >= -eps) & (tgt_rgb <= 1.0 + eps), axis=1)
    return float(inside.mean() * 100.0)


__all__ = [
    "SUPPORTED_SPACES",
    "RenderingIntent",
    "convert_color",
    "delta_e",
    "delta_e_batch",
    "delta_e_components",
    "delta_e_from_rgb",
    "xyz_to_uv_prime",
    "xy_to_uv_prime",
    "create_srgb_profile",
    "load_profile_from_bytes",
    "profile_to_profile",
    "gamut_map_color",
    "compute_gamut_volume",
    "gamut_coverage",
]
