"""感知色域映射引擎（M2 · CAM16-UCS 非凸 SMGBD + 四种经典/现代 GMA）。

全部算法默认在 **CAM16-UCS ``(J', a', b')``** 感知均匀、色相线性空间中运行
（规避 CIELAB 在蓝紫区高达 ~25° 的色相弯曲缺陷），并以目标工艺真实非凸
边界采样构建 **球面分段极大值边界描述子（Hue-Elevation SMGBD）**。

支持的四种 GMA 算法：
1. ``hpmin_de`` —— 恒定色相最小 ΔE 裁切（Hue-Preserving Minimum ΔE Clipping）：
   色域内颜色 100% 零变动；域外点解析投影至恒色相边界折线的最近点。
2. ``cusp`` —— 恒色相尖点焦心压缩（CUSP Focal Soft-Knee Compression）：
   沿指向该色相最大彩度尖点明度 ``(J_cusp(h), 0)`` 的射线做 C¹ 平滑软膝压缩，
   在保护核区颜色的同时平衡明度与彩度损失。
3. ``sgck`` —— CIE TC8-03 推荐算法（Sigmoidal Lightness + Cusp-Knee Chroma）：
   先经高斯累积分布 S 型明度压缩把显示器大动态范围平滑映入印刷暗调（保留中调反差），
   再沿尖点焦心线执行 90% 核区保护的软膝彩度压缩。
4. ``cam16_ucs`` —— 印刷色彩工程定制算法（CAM16-UCS 自适应黑点补偿 + 肤色/高光保护软膝）：
   在 CAM16-UCS 内执行暗调脚部平滑滚降（避免暗部并级）、色相自适应焦心软膝压缩，
   并对低中彩度暖色调/肤色区（``h' ∈ [25°, 65°]``）提高核区保护权重。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Literal

import numpy as np

from ._deps import get_scipy_erf

from .appearance import (
    ViewingCondition,
    cam16_ucs_to_lab_d50,
    delta_e_cam16_ucs,
    lab_d50_to_cam16_ucs,
    resolve_viewing_condition,
)
from .core import delta_e_batch

__all__ = [
    "GmaMethod",
    "SUPPORTED_GMAS",
    "GMA_LABELS",
    "GamutBoundary",
    "build_gamut_boundary",
    "build_process_gamut_boundary",
    "gamut_map_ucs",
    "evaluate_gma_comparison",
]

GmaMethod = Literal["hpmin_de", "cusp", "sgck", "cam16_ucs"]
SUPPORTED_GMAS: Final[tuple[str, ...]] = ("hpmin_de", "cusp", "sgck", "cam16_ucs")
GMA_LABELS: Final[dict[str, str]] = {
    "hpmin_de": "HPMINDE（恒色相最小 ΔE 裁切）",
    "cusp": "CUSP（色相尖点焦心软膝压缩）",
    "sgck": "SGCK（CIE TC8-03 S 型明度 + 尖点彩度压缩）",
    "cam16_ucs": "CAM16-UCS 印刷感知映射（黑点柔滚 + 肤色保护软膝）",
}


@dataclass(frozen=True)
class GamutBoundary:
    """CAM16-UCS（或任意 3D 明度-色度空间）非凸 SMGBD 边界模型。

    以中性轴中点 ``(J_center, 0, 0)`` 为球心，构建 ``(n_theta, n_hue)`` 球面
    分段极大值半径网格，支持任意非凸边界的双线性平滑查询与精确射线求交。
    """

    j_min: float
    j_max: float
    j_center: float
    n_theta: int
    n_hue: int
    theta_centers: np.ndarray  # (n_theta,) in (-pi/2, pi/2)
    r_grid: np.ndarray  # (n_theta, n_hue) 球面半径
    cusp_j: np.ndarray  # (n_hue,) 各色相切片尖点明度
    cusp_c: np.ndarray  # (n_hue,) 各色相切片最大彩度
    space: str = "cam16_ucs"

    # -- 内部平滑插值查询 -------------------------------------------------

    def _hue_interp_weights(self, hue_rad: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """将弧度色相映射到环形网格索引 (i0, i1, w_i)。"""
        pos = (np.mod(hue_rad, 2.0 * np.pi) / (2.0 * np.pi)) * self.n_hue - 0.5
        i0 = np.floor(pos).astype(np.int64)
        w = pos - i0
        i0 = np.mod(i0, self.n_hue)
        i1 = (i0 + 1) % self.n_hue
        return i0, i1, w

    def r_boundary(self, theta: np.ndarray, hue_rad: np.ndarray) -> np.ndarray:
        """查询任意仰角 ``theta ∈ [-π/2, π/2]`` 与色相 ``hue_rad`` 处的边界球面半径（双线性平滑）。"""
        th = np.clip(np.asarray(theta, dtype=np.float64), -0.5 * np.pi, 0.5 * np.pi)
        h = np.asarray(hue_rad, dtype=np.float64)
        i0, i1, wh = self._hue_interp_weights(h)

        # 将南北两极拼接进仰角网格：[-pi/2, theta_centers..., +pi/2]
        # 索引 0 = 南极 (j_center - j_min)，索引 n_theta + 1 = 北极 (j_max - j_center)
        r_south = max(self.j_center - self.j_min, 1e-6)
        r_north = max(self.j_max - self.j_center, 1e-6)

        # 按 theta_centers 映射连续索引：-pi/2 -> 0, theta_centers[k] -> k+1, +pi/2 -> n_theta+1
        # 简化为均匀步长：theta_centers[k] = -pi/2 + (k + 0.5) * pi / n_theta
        step = np.pi / self.n_theta
        # 在 [-pi/2, +pi/2] 上，0 位于 -pi/2，0.5 位于 theta_centers[0] ...
        t_pos = (th + 0.5 * np.pi) / step  # [0, n_theta]
        # 映射到含极点的扩展列 [0 .. n_theta+1]：
        # 极点 0 在 -pi/2 (t_pos=0)，第 k 中心在 t_pos = k + 0.5，极点 n_theta+1 在 t_pos = n_theta
        # 使用 np.searchsorted 在 (n_theta+2,) 节点上精确线性插值
        nodes = np.concatenate(([-0.5 * np.pi], self.theta_centers, [0.5 * np.pi]))
        idx_hi = np.clip(np.searchsorted(nodes, th, side="right"), 1, len(nodes) - 1)
        idx_lo = idx_hi - 1
        t_lo = nodes[idx_lo]
        t_hi = nodes[idx_hi]
        wt = np.where(t_hi > t_lo, (th - t_lo) / np.maximum(t_hi - t_lo, 1e-12), 0.0)

        # 构造扩展半径表（缓存友好：小数组 (n_theta+2, n_hue)）
        ext = np.empty((self.n_theta + 2, self.n_hue), dtype=np.float64)
        ext[0, :] = r_south
        ext[1:-1, :] = self.r_grid
        ext[-1, :] = r_north

        r00 = ext[idx_lo, i0]
        r01 = ext[idx_lo, i1]
        r10 = ext[idx_hi, i0]
        r11 = ext[idx_hi, i1]
        r0 = r00 * (1.0 - wh) + r01 * wh
        r1 = r10 * (1.0 - wh) + r11 * wh
        return r0 * (1.0 - wt) + r1 * wt

    def cusp_at_hue(self, hue_rad: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """返回指定色相角（弧度）处插值边界切片的精确最大彩度尖点 ``(J_cusp, C_cusp)``。"""
        h = np.asarray(hue_rad, dtype=np.float64)
        orig_shape = h.shape
        flat_h = h.reshape(-1)
        i0, i1, wh = self._hue_interp_weights(flat_h)
        # 在实际插值出的恒色相半径切片上取精确极大彩度点（与 r_boundary 完全自洽）
        r_slice = self.r_grid[:, i0].T * (1.0 - wh[:, None]) + self.r_grid[:, i1].T * wh[:, None]
        cos_t = np.maximum(np.cos(self.theta_centers), 0.0)[None, :]
        sin_t = np.sin(self.theta_centers)[None, :]
        c_slice = r_slice * cos_t
        best_j = np.argmax(c_slice, axis=1)
        rows = np.arange(len(flat_h))
        cc = c_slice[rows, best_j]
        cj = self.j_center + r_slice[rows, best_j] * sin_t[0, best_j]
        return cj.reshape(orig_shape), cc.reshape(orig_shape)

    def is_in_gamut(self, jab: np.ndarray, *, tol: float = 1e-4) -> np.ndarray:
        """判定点集 ``(N, 3)`` 是否在非凸 SMGBD 色域内。"""
        pts = np.asarray(jab, dtype=np.float64)
        orig_shape = pts.shape[:-1]
        flat = pts.reshape(-1, 3)
        dJ = flat[:, 0] - self.j_center
        C = np.hypot(flat[:, 1], flat[:, 2])
        r = np.hypot(dJ, C)
        theta = np.arctan2(dJ, C)
        hue = np.mod(np.arctan2(flat[:, 2], flat[:, 1]), 2.0 * np.pi)
        rb = self.r_boundary(theta, hue)
        inside = (r <= rb + tol) & (flat[:, 0] >= self.j_min - tol) & (flat[:, 0] <= self.j_max + tol)
        return inside.reshape(orig_shape)

    def ray_boundary_t(
        self,
        j_focal: np.ndarray,
        j_pt: np.ndarray,
        c_pt: np.ndarray,
        hue_rad: np.ndarray,
        *,
        iters: int = 16,
    ) -> np.ndarray:
        """从中性轴焦心 ``(j_focal, 0)`` 出发穿过 ``(j_pt, c_pt)`` 的射线与色域边界的交点参数 ``t_bound``。

        满足交点 ``(j_focal + t_bound*(j_pt - j_focal), t_bound*c_pt)`` 精确落在边界上。
        若点已在色域内则 ``t_bound >= 1.0``；域外点则 ``0 < t_bound < 1.0``。
        """
        jf = np.clip(
            np.asarray(j_focal, dtype=np.float64),
            self.j_min + 0.015 * (self.j_max - self.j_min),
            self.j_max - 0.015 * (self.j_max - self.j_min),
        )
        jp = np.asarray(j_pt, dtype=np.float64)
        cp = np.maximum(np.asarray(c_pt, dtype=np.float64), 0.0)
        h = np.asarray(hue_rad, dtype=np.float64)

        dj_dir = jp - jf
        dc_dir = cp
        ray_len = np.hypot(dj_dir, dc_dir)
        valid = ray_len > 1e-12

        # 单位方向向量，先用足够大的 t_hi 确保位于色域外
        max_r = float(np.max(self.r_grid)) + (self.j_max - self.j_min)
        t_lo = np.zeros_like(ray_len)
        t_hi = np.where(valid, (2.2 * max_r) / np.maximum(ray_len, 1e-12), 1.0)

        for _ in range(iters):
            t_mid = 0.5 * (t_lo + t_hi)
            j_m = jf + t_mid * dj_dir
            c_m = t_mid * dc_dir
            dJ_c = j_m - self.j_center
            r_m = np.hypot(dJ_c, c_m)
            th_m = np.arctan2(dJ_c, np.maximum(c_m, 0.0))
            rb = self.r_boundary(th_m, h)
            inside = r_m <= rb
            t_lo = np.where(inside, t_mid, t_lo)
            t_hi = np.where(inside, t_hi, t_mid)

        return np.where(valid, 0.5 * (t_lo + t_hi), 1.0)

    def nearest_boundary_in_hue_slice(
        self,
        j_pt: np.ndarray,
        c_pt: np.ndarray,
        hue_rad: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """在恒定色相平面 ``(J', C')`` 上求点到边界折线的解析精确最近点（用于 HPMINDE）。"""
        jp = np.asarray(j_pt, dtype=np.float64)
        cp = np.maximum(np.asarray(c_pt, dtype=np.float64), 0.0)
        h = np.asarray(hue_rad, dtype=np.float64)
        n = len(jp)
        if n == 0:
            return jp.copy(), cp.copy()

        # 扩展仰角采样点：(M,) where M = n_theta + 2
        nodes = np.concatenate(([-0.5 * np.pi], self.theta_centers, [0.5 * np.pi]))
        sin_n = np.sin(nodes)
        cos_n = np.maximum(np.cos(nodes), 0.0)

        i0, i1, wh = self._hue_interp_weights(h)
        ext = np.empty((self.n_theta + 2, self.n_hue), dtype=np.float64)
        ext[0, :] = max(self.j_center - self.j_min, 1e-6)
        ext[1:-1, :] = self.r_grid
        ext[-1, :] = max(self.j_max - self.j_center, 1e-6)

        # (N, M) 每个点在各自色相处的平滑边界折线顶点
        r_poly = ext[:, i0].T * (1.0 - wh[:, None]) + ext[:, i1].T * wh[:, None]
        j_poly = self.j_center + r_poly * sin_n[None, :]
        c_poly = r_poly * cos_n[None, :]

        # 向量化点到全部 (M-1) 条边界线段的精确投影
        j0 = j_poly[:, :-1]
        c0 = c_poly[:, :-1]
        dj = j_poly[:, 1:] - j0
        dc = c_poly[:, 1:] - c0
        seg_len2 = dj * dj + dc * dc

        t = ((jp[:, None] - j0) * dj + (cp[:, None] - c0) * dc) / np.maximum(seg_len2, 1e-12)
        t = np.clip(t, 0.0, 1.0)
        proj_j = j0 + t * dj
        proj_c = c0 + t * dc
        dist2 = (jp[:, None] - proj_j) ** 2 + (cp[:, None] - proj_c) ** 2

        best = np.argmin(dist2, axis=1)
        rows = np.arange(n)
        return proj_j[rows, best], np.maximum(proj_c[rows, best], 0.0)

    def summary(self) -> dict[str, Any]:
        """返回色域边界关键工程指标（黑白点明度、最大彩度、主色相尖点）。"""
        max_idx = int(np.argmax(self.cusp_c))
        return {
            "space": self.space,
            "j_min": round(float(self.j_min), 2),
            "j_max": round(float(self.j_max), 2),
            "j_center": round(float(self.j_center), 2),
            "max_chroma": round(float(self.cusp_c[max_idx]), 2),
            "max_chroma_hue_deg": round(float((max_idx + 0.5) * 360.0 / self.n_hue), 1),
            "max_chroma_j": round(float(self.cusp_j[max_idx]), 2),
            "grid": {"n_theta": self.n_theta, "n_hue": self.n_hue},
        }


def build_gamut_boundary(
    boundary_pts: np.ndarray,
    *,
    n_theta: int = 24,
    n_hue: int = 36,
    space: str = "cam16_ucs",
) -> GamutBoundary:
    """由色域外表面点云 ``(M, 3)`` 构建非凸 Hue-Elevation SMGBD。"""
    pts = np.asarray(boundary_pts, dtype=np.float64).reshape(-1, 3)
    pts = pts[np.isfinite(pts).all(axis=1)]
    if len(pts) < 16:
        raise ValueError("构建 SMGBD 色域边界至少需要 16 个有效采样点")

    j_min = float(np.min(pts[:, 0]))
    j_max = float(np.max(pts[:, 0]))
    if j_max - j_min < 1.0:
        raise ValueError(f"色域明度跨度过窄（[{j_min:.2f}, {j_max:.2f}]），无法构建有效边界")
    j_center = 0.5 * (j_min + j_max)

    dJ = pts[:, 0] - j_center
    C = np.hypot(pts[:, 1], pts[:, 2])
    r = np.hypot(dJ, C)
    hue = np.mod(np.arctan2(pts[:, 2], pts[:, 1]), 2.0 * np.pi)
    theta = np.arctan2(dJ, C)

    hi = np.clip((hue / (2.0 * np.pi) * n_hue).astype(np.int64), 0, n_hue - 1)
    ti = np.clip(((theta + 0.5 * np.pi) / np.pi * n_theta).astype(np.int64), 0, n_theta - 1)

    r_grid = np.full((n_theta, n_hue), -1.0, dtype=np.float64)
    # 向量化取每扇区最大半径（利用 np.maximum.at）
    np.maximum.at(r_grid, (ti, hi), r)
    filled = r_grid >= 0.0

    # 空扇区填补：先在同仰角环形邻域插值，再按 (theta, hue) 最近邻兜底
    if not filled.all():
        fj, fi = np.where(filled)
        ej, ei = np.where(~filled)
        for j, i in zip(ej, ei):
            row_filled = np.where(filled[j])[0]
            if len(row_filled) >= 2:
                # 在同一仰角环上找左右最近已填扇区线性插值
                d_right = np.mod(row_filled - i, n_hue)
                d_left = np.mod(i - row_filled, n_hue)
                ir = row_filled[int(np.argmin(d_right))]
                il = row_filled[int(np.argmin(d_left))]
                dr = float((ir - i) % n_hue)
                dl = float((i - il) % n_hue)
                if dr + dl > 0:
                    r_grid[j, i] = (r_grid[j, il] * dr + r_grid[j, ir] * dl) / (dr + dl)
                    continue
            dj = np.abs(fj - j)
            di = np.minimum(np.abs(fi - i), n_hue - np.abs(fi - i))
            nearest = int(np.argmin(dj * dj + di * di))
            r_grid[j, i] = r_grid[fj[nearest], fi[nearest]]

    # 防止极靠近中性轴区域被尖角采样拉低：保证至少具有极小正半径
    r_grid = np.maximum(r_grid, 1e-4)

    theta_centers = -0.5 * np.pi + (np.arange(n_theta, dtype=np.float64) + 0.5) * (np.pi / n_theta)
    # 各色相尖点必须严格与插值边界 r_grid 同源（确保 CUSP 焦心射线在趋近尖点时彩度严格单调不回落）
    c_grid = r_grid * np.maximum(np.cos(theta_centers)[:, None], 0.0)
    j_grid = j_center + r_grid * np.sin(theta_centers)[:, None]
    cusp_row = np.argmax(c_grid, axis=0)
    cols = np.arange(n_hue)
    cusp_j = j_grid[cusp_row, cols]
    cusp_c = c_grid[cusp_row, cols]

    return GamutBoundary(
        j_min=j_min,
        j_max=j_max,
        j_center=j_center,
        n_theta=n_theta,
        n_hue=n_hue,
        theta_centers=theta_centers,
        r_grid=r_grid,
        cusp_j=cusp_j,
        cusp_c=cusp_c,
        space=space,
    )


def _sample_device_boundary_points(channels: int, k_cmyk: int = 13, k_rgb: int = 21) -> np.ndarray:
    """采样设备超立方体的外表面网格点（0–1 浮点）。"""
    if channels == 4:
        axes = np.linspace(0.0, 1.0, k_cmyk, dtype=np.float64)
        g0, g1, g2 = np.meshgrid(axes, axes, axes, indexing="ij")
        tri = np.stack([g0.ravel(), g1.ravel(), g2.ravel()], axis=1)
        n = len(tri)
        faces: list[np.ndarray] = []
        for fixed_ch in range(4):
            other = [c for c in range(4) if c != fixed_ch]
            for fixed_val in (0.0, 1.0):
                pts = np.empty((n, 4), dtype=np.float64)
                pts[:, fixed_ch] = fixed_val
                for idx, ch in enumerate(other):
                    pts[:, ch] = tri[:, idx]
                faces.append(pts)
        # 补充中性黑/纸白精确极点
        return np.vstack(faces)
    if channels == 3:
        axes = np.linspace(0.0, 1.0, k_rgb, dtype=np.float64)
        u, v = np.meshgrid(axes, axes, indexing="ij")
        uv = np.stack([u.ravel(), v.ravel()], axis=1)
        n = len(uv)
        faces = []
        for fixed_ch in range(3):
            other = [c for c in range(3) if c != fixed_ch]
            for fixed_val in (0.0, 1.0):
                pts = np.empty((n, 3), dtype=np.float64)
                pts[:, fixed_ch] = fixed_val
                pts[:, other[0]] = uv[:, 0]
                pts[:, other[1]] = uv[:, 1]
                faces.append(pts)
        return np.vstack(faces)
    # 1D 灰度
    return np.linspace(0.0, 1.0, 65, dtype=np.float64).reshape(-1, 1)


def build_process_gamut_boundary(
    icc_bytes: bytes,
    device_space: str,
    *,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    intent: str = "relative",
    n_theta: int = 24,
    n_hue: int = 36,
    forward_override=None,
) -> GamutBoundary:
    """直接从工艺 ICC（或激活的 M3 飞轮实测前向模型）构建 CAM16-UCS 非凸 SMGBD 边界。"""
    from ..services.processes import SPACE_CHANNELS
    from ..services.recipe import _build_forward

    channels = SPACE_CHANNELS.get(device_space, 3)
    forward = forward_override if forward_override is not None else _build_forward(icc_bytes, channels, intent=intent)
    dev_pts = _sample_device_boundary_points(channels)
    labs = forward(dev_pts)
    ucs = lab_d50_to_cam16_ucs(labs, vc)
    return build_gamut_boundary(ucs, n_theta=n_theta, n_hue=n_hue, space="cam16_ucs")


# ---------------------------------------------------------------------------
# 四种感知 GMA 核心实现（全部在 CAM16-UCS 空间运行）
# ---------------------------------------------------------------------------


def _soft_knee_radial(u: np.ndarray, knee: np.ndarray | float, u_max: np.ndarray | float | None = None) -> np.ndarray:
    """C¹ 连续单调软膝径向压缩函数：``u <= knee`` 恒等保留，``u > knee`` 平滑压入 ``(knee, 1.0]``。"""
    k = np.clip(np.asarray(knee, dtype=np.float64), 0.1, 0.999)
    h = 1.0 - k
    x = np.maximum(u - k, 0.0)
    if u_max is None:
        # 渐近软膝（无固定源上限）：slope(0) = 1，x→∞ 时严格趋近 1.0
        comp = k + h * x / (h + x)
    else:
        X = np.maximum(np.asarray(u_max, dtype=np.float64) - k, h + 1e-6)
        x_clamped = np.minimum(x, X)
        alpha = 1.0 - h / X
        comp = k + h * x_clamped / np.maximum(h + alpha * x_clamped, 1e-12)
    return np.where(u <= k, u, np.minimum(comp, 1.0 - 1e-7))


def _sigmoidal_lightness(
    j_src: np.ndarray,
    j_src_min: float,
    j_src_max: float,
    j_dst_min: float,
    j_dst_max: float,
    *,
    x0: float = 0.50,
    sigma: float = 0.52,
) -> np.ndarray:
    """Braun & Fairchild (1999) / CIE TC8-03 高斯累积分布 S 型明度压缩。"""
    span_src = max(j_src_max - j_src_min, 1e-6)
    t = np.clip((j_src - j_src_min) / span_src, 0.0, 1.0)

    erf = get_scipy_erf()

    def _cdf(v: np.ndarray | float) -> np.ndarray:
        return 0.5 * (1.0 + erf((np.asarray(v, dtype=np.float64) - x0) / (sigma * math.sqrt(2.0))))

    s0 = float(_cdf(0.0))
    s1 = float(_cdf(1.0))
    s_norm = (_cdf(t) - s0) / max(s1 - s0, 1e-12)
    return j_dst_min + (j_dst_max - j_dst_min) * s_norm


def gamut_map_ucs(
    src_ucs: np.ndarray,
    dst_gbd: GamutBoundary,
    method: GmaMethod = "cam16_ucs",
    *,
    src_gbd: GamutBoundary | None = None,
    knee: float | None = None,
    skin_guard: bool = True,
) -> np.ndarray:
    """在 CAM16-UCS 空间将源颜色点集 ``(..., 3)`` 映射至目标非凸色域 ``dst_gbd`` 内。

    参数:
        src_ucs: 源 CAM16-UCS ``(J', a', b')``，支持任意前导形状 ``(3,)`` / ``(N, 3)`` / ``(H, W, 3)``。
        dst_gbd: 目标工艺非凸 SMGBD。
        method: ``"hpmin_de"`` / ``"cusp"`` / ``"sgck"`` / ``"cam16_ucs"``。
        src_gbd: 可选源设备 SMGBD（用于 SGCK 的源黑白点与精准动态压缩比）。
        knee: 可选软膝核区比例（0.5–1.0；1.0 退化为硬裁切）。
        skin_guard: 仅 ``cam16_ucs`` 使用，保护低中彩度暖色/肤色区免受不必要彩度漂移。
    """
    m = str(method).strip().lower()
    if m not in SUPPORTED_GMAS:
        raise ValueError(f"不支持的色域映射算法: {method!r}（支持 {' / '.join(SUPPORTED_GMAS)}）")

    arr = np.asarray(src_ucs, dtype=np.float64)
    orig_shape = arr.shape
    flat = arr.reshape(-1, 3)
    n = len(flat)
    if n == 0:
        return arr.copy()

    J = flat[:, 0]
    a = flat[:, 1]
    b = flat[:, 2]
    C = np.hypot(a, b)
    hue = np.mod(np.arctan2(b, a), 2.0 * np.pi)
    cos_h = np.where(C > 1e-12, a / np.maximum(C, 1e-12), 1.0)
    sin_h = np.where(C > 1e-12, b / np.maximum(C, 1e-12), 0.0)

    # 1) HPMINDE：域内零变动，域外恒色相解析最小 ΔE 投影
    if m == "hpmin_de":
        inside = dst_gbd.is_in_gamut(flat, tol=1e-6)
        out_j = J.copy()
        out_c = C.copy()
        if not np.all(inside):
            oog = ~inside
            pj, pc = dst_gbd.nearest_boundary_in_hue_slice(J[oog], C[oog], hue[oog])
            out_j[oog] = pj
            out_c[oog] = pc
        return np.stack([out_j, out_c * cos_h, out_c * sin_h], axis=-1).reshape(orig_shape)

    # 2) CUSP：沿指向各色相尖点明度 (J_cusp(h), 0) 的射线软膝压缩
    if m == "cusp":
        j_cusp, _ = dst_gbd.cusp_at_hue(hue)
        k_val = 0.80 if knee is None else float(np.clip(knee, 0.3, 1.0))
        t_bound = dst_gbd.ray_boundary_t(j_cusp, J, C, hue)
        u = 1.0 / np.maximum(t_bound, 1e-9)  # u = d_src / d_dst
        if k_val >= 0.999:
            scale = np.minimum(1.0, t_bound)
        else:
            u_out = _soft_knee_radial(u, k_val)
            scale = np.where(u > 1e-12, u_out / np.maximum(u, 1e-12), 1.0)
        out_j = j_cusp + scale * (J - j_cusp)
        out_c = scale * C
        return np.stack([out_j, out_c * cos_h, out_c * sin_h], axis=-1).reshape(orig_shape)

    # 3) SGCK（CIE TC8-03）：S 型明度压缩 + 尖点焦心 90% 膝点彩度压缩
    if m == "sgck":
        j_s_min = src_gbd.j_min if src_gbd is not None else 0.0
        j_s_max = src_gbd.j_max if src_gbd is not None else 100.0
        # 印刷暗调越高（j_min 越大），S 曲线越需平衡对比度与黑点滚降
        sigma = 0.56 if dst_gbd.j_min > 18.0 else 0.65
        j_sig = _sigmoidal_lightness(J, j_s_min, j_s_max, dst_gbd.j_min, dst_gbd.j_max, x0=0.50, sigma=sigma)
        # 彩度自适应权重：中性灰走完整 S 曲线保反差，高彩度色适度保留原明度避免冲淡
        j_lin = dst_gbd.j_min + (dst_gbd.j_max - dst_gbd.j_min) * np.clip(
            (J - j_s_min) / max(j_s_max - j_s_min, 1e-6), 0.0, 1.0
        )
        p_c = 1.0 - 0.30 * (C * C) / (C * C + 35.0 * 35.0)
        j_step1 = p_c * j_sig + (1.0 - p_c) * j_lin

        j_cusp, _ = dst_gbd.cusp_at_hue(hue)
        t_bound = dst_gbd.ray_boundary_t(j_cusp, j_step1, C, hue)
        u = 1.0 / np.maximum(t_bound, 1e-9)
        k_val = 0.90 if knee is None else float(np.clip(knee, 0.3, 1.0))
        if k_val >= 0.999:
            scale = np.minimum(1.0, t_bound)
        else:
            u_out = _soft_knee_radial(u, k_val)
            scale = np.where(u > 1e-12, u_out / np.maximum(u, 1e-12), 1.0)
        out_j = j_cusp + scale * (j_step1 - j_cusp)
        out_c = scale * C
        return np.stack([out_j, out_c * cos_h, out_c * sin_h], axis=-1).reshape(orig_shape)

    # 4) CAM16-UCS 印刷工程感知映射：C¹ 暗调脚部黑点柔滚 + 自适应焦心 + 肤色/高光保护软膝
    j_s_min = src_gbd.j_min if src_gbd is not None else 0.0
    j_s_max = src_gbd.j_max if src_gbd is not None else 100.0
    # 仅在暗调脚部 [j_s_min, j_toe] 执行 C¹ 连续二次柔滚，保留中高调/肤色明度 1:1 忠实再现
    delta_bp = max(dst_gbd.j_min - j_s_min, 0.0)
    if delta_bp > 1e-6:
        max_w = max(dst_gbd.j_max - j_s_min, 1e-6)
        w_toe = min(max_w, max(2.4 * delta_bp, 25.0))
        j_toe = j_s_min + w_toe
        if 2.0 * delta_bp <= 0.90 * w_toe:
            # 二次 Hermite：t=0 → j_min，t=1 → j_toe，t=1 处斜率精确为 1，全域严格单调
            t_toe = np.clip((J - j_s_min) / w_toe, 0.0, 1.0)
            j_lifted = j_toe - w_toe * (1.0 - t_toe) + delta_bp * (1.0 - t_toe) ** 2
            j_step1 = np.where(J < j_toe, j_lifted, np.minimum(J, dst_gbd.j_max))
        else:
            # 极低反差介质（如新闻纸黑位极高）：退化为全局平滑映射防止暗调失真
            t_norm = np.clip((J - j_s_min) / max(j_s_max - j_s_min, 1e-6), 0.0, 1.0)
            j_step1 = dst_gbd.j_min + (dst_gbd.j_max - dst_gbd.j_min) * t_norm
    else:
        j_step1 = np.clip(J, dst_gbd.j_min, dst_gbd.j_max)
    # 若源纸白高于目标纸白，平滑压顶至 dst_gbd.j_max
    if j_s_max > dst_gbd.j_max + 1e-6:
        j_step1 = np.minimum(j_step1, dst_gbd.j_max)

    j_cusp, _ = dst_gbd.cusp_at_hue(hue)
    # 自适应焦心：65% 朝向尖点明度 + 35% 保持自身明度，兼顾高彩黄色保亮与深蓝保深
    j_focal = np.clip(
        0.65 * j_cusp + 0.35 * j_step1,
        dst_gbd.j_min + 0.03 * (dst_gbd.j_max - dst_gbd.j_min),
        dst_gbd.j_max - 0.03 * (dst_gbd.j_max - dst_gbd.j_min),
    )

    t_bound = dst_gbd.ray_boundary_t(j_focal, j_step1, C, hue)
    u = 1.0 / np.maximum(t_bound, 1e-9)
    base_knee = 0.78 if knee is None else float(np.clip(knee, 0.3, 1.0))

    if skin_guard and base_knee < 0.999:
        # 暖色/肤色区（h' ∈ [25°, 65°]）提高核区保护膝点，避免人像偏灰/偏黄
        hue_deg = np.degrees(hue)
        skin_dist = np.abs(((hue_deg - 45.0 + 180.0) % 360.0) - 180.0)
        skin_w = np.exp(-0.5 * (skin_dist / 18.0) ** 2)
        knee_arr = np.clip(base_knee + 0.14 * skin_w, 0.3, 0.96)
    else:
        knee_arr = base_knee

    if base_knee >= 0.999:
        scale = np.minimum(1.0, t_bound)
    else:
        u_out = _soft_knee_radial(u, knee_arr)
        scale = np.where(u > 1e-12, u_out / np.maximum(u, 1e-12), 1.0)

    out_j = j_focal + scale * (j_step1 - j_focal)
    out_c = scale * C
    return np.stack([out_j, out_c * cos_h, out_c * sin_h], axis=-1).reshape(orig_shape)


# ---------------------------------------------------------------------------
# 多算法量化横向评测（供研发/调参/前端 GMA 对比面板使用）
# ---------------------------------------------------------------------------


def evaluate_gma_comparison(
    src_labs_d50: np.ndarray,
    dst_gbd: GamutBoundary,
    *,
    vc: str | dict[str, Any] | ViewingCondition = "print_booth_d50",
    methods: tuple[str, ...] = SUPPORTED_GMAS,
) -> dict[str, Any]:
    """在同一目标工艺色域与样本集上横向对比全部 GMA 的量化指标。

    输出各项指标：
    - ``mean_de_ucs`` / ``p95_de_ucs`` / ``max_de_ucs``：CAM16-UCS 感知总色差；
    - ``mean_de00`` / ``p95_de00``：回转 D50 Lab 后的 CIEDE2000 色差；
    - ``in_gamut_drift_de_ucs``：原本就在色域内的样本被扰动的最大 ΔE_UCS；
    - ``hue_shift_mean_deg`` / ``hue_shift_max_deg``：彩度 > 5 样本的 CAM16 色相偏移（°）；
    - ``chroma_retention_oog``：域外样本的彩度保留率（C'_mapped / C'_src）；
    - ``all_inside_gamut``：映射后是否 100% 落入目标非凸边界内。
    """
    labs = np.asarray(src_labs_d50, dtype=np.float64).reshape(-1, 3)
    src_ucs = lab_d50_to_cam16_ucs(labs, vc)
    src_inside = dst_gbd.is_in_gamut(src_ucs, tol=1e-4)
    src_c = np.hypot(src_ucs[:, 1], src_ucs[:, 2])
    src_h = np.degrees(np.mod(np.arctan2(src_ucs[:, 2], src_ucs[:, 1]), 2.0 * np.pi))
    chromatic = src_c > 5.0
    oog = ~src_inside

    results: dict[str, dict[str, Any]] = {}
    for m in methods:
        mapped_ucs = gamut_map_ucs(src_ucs, dst_gbd, m)  # type: ignore[arg-type]
        mapped_labs = cam16_ucs_to_lab_d50(mapped_ucs, vc)

        de_ucs = np.asarray(delta_e_cam16_ucs(src_ucs, mapped_ucs), dtype=np.float64)
        de00 = delta_e_batch(labs, mapped_labs, "cie2000")
        mapped_inside = dst_gbd.is_in_gamut(mapped_ucs, tol=5e-3)

        map_c = np.hypot(mapped_ucs[:, 1], mapped_ucs[:, 2])
        map_h = np.degrees(np.mod(np.arctan2(mapped_ucs[:, 2], mapped_ucs[:, 1]), 2.0 * np.pi))
        if np.any(chromatic):
            dh = np.abs(((map_h[chromatic] - src_h[chromatic] + 180.0) % 360.0) - 180.0)
            hue_mean = float(np.mean(dh))
            hue_max = float(np.max(dh))
        else:
            hue_mean = 0.0
            hue_max = 0.0

        in_drift = float(np.max(de_ucs[src_inside])) if np.any(src_inside) else 0.0
        if np.any(oog & chromatic):
            ret = float(np.mean(map_c[oog & chromatic] / np.maximum(src_c[oog & chromatic], 1e-9)))
        else:
            ret = 1.0

        results[m] = {
            "method": m,
            "label": GMA_LABELS.get(m, m),
            "mean_de_ucs": round(float(np.mean(de_ucs)), 3),
            "p95_de_ucs": round(float(np.percentile(de_ucs, 95)), 3),
            "max_de_ucs": round(float(np.max(de_ucs)), 3),
            "mean_de00": round(float(np.mean(de00)), 3),
            "p95_de00": round(float(np.percentile(de00, 95)), 3),
            "in_gamut_drift_de_ucs": round(in_drift, 4),
            "hue_shift_mean_deg": round(hue_mean, 4),
            "hue_shift_max_deg": round(hue_max, 4),
            "chroma_retention_oog": round(ret, 4),
            "all_inside_gamut": bool(np.all(mapped_inside)),
            "mapped_labs": [[round(float(v), 2) for v in row] for row in mapped_labs],
        }

    return {
        "sample_count": int(len(labs)),
        "in_gamut_count": int(np.sum(src_inside)),
        "out_of_gamut_count": int(np.sum(oog)),
        "gamut_boundary": dst_gbd.summary(),
        "viewing_condition": resolve_viewing_condition(vc).to_dict(),
        "methods": results,
    }
