"""生产数据驱动小样本闭环飞轮引擎（M3 · 28–54 色块渐进校准 + 主动采样）。

面向真实印刷生产现场（换纸、换墨、温湿度漂移、橡皮布老化），用三层物理先验 +
小样本非参数残差架构取代旧版全局常数 EMA 偏置，实现 28–54 色块实测即刻驱动
分色、软打样与 `.cube` 3D LUT 闭环迭代：

- **Layer 1 · SCCA（ISO 15339 / CGATS TR 016 纸白自适应）**：
  仅需 ≥1 个实测纸白色块即生效，在 D50 CIE XYZ 空间按三刺激值线性比例映射纸白与黑位，
  纸张偏黄/荧光增白漂移随墨层覆盖率自然衰减（实地黑不被误拉黄）。
- **Layer 2 · 1D 逐通道有效网点曲线（PCHIP 单调 TVI 补偿）**：
  由单色梯尺（≥2 级）沿 SCCA 校正轴反演等效网点 ``φ_c(x_c)``，保单调（PAVA + PCHIP），
  将单通道网点增大/缩小漂移直接泛化至整个 4D 叠印超立方体。
- **Layer 3 · 4D 非线性残差场（Matérn-3/2 GPR 或正则化 TPS/RBF）**：
  在 ``r_i = Lab_meas - f_2(x_i)`` 上经解析留一交叉验证（LOOCV）自动选参拟合多墨叠印
  非线性残差与实地密度漂移；自带过拟合安全门禁（LOOCV 未改善时自动退回物理先验），
  且 GPR 在远离样本区平滑回落至零残差（零外推失控），并输出闭合后验不确定度 ``σ(x)``。
- **主动采样（Active Sampling · Kriging Believer 序贯方差缩减）**：
  基于 GPR 后验不确定度 ``σ(x)`` 在满足 TAC 约束的候选色块池中序贯选取最具信息量的
  12–16 个增补色块，并直接导出 CGATS 测试目标单，推动下一轮 ``v1 → v2 → v3`` 飞轮收敛。
"""

from __future__ import annotations

import hashlib
import math
import threading
from collections import OrderedDict
from datetime import datetime
from typing import Any, Callable, Final, Literal

import numpy as np

from ..algorithms._deps import get_pchip
from ..algorithms.core import delta_e, delta_e_batch
from .cgats import parse_measurement_text
from .filedb import JsonStore
from .icc.eval import ICC_D50_XYZ, lab_to_xyz_d50, xyz_to_lab_d50
from .measurement_qa import effective_lab
from .processes import SPACE_CHANNELS, get_data_dir
from .testform import CAL_INDEX_MAP, CAL_PATCHES

__all__ = [
    "ResidualMode",
    "SUPPORTED_RESIDUAL_MODES",
    "CalibrationModel",
    "FlywheelStore",
    "fit_flywheel_model",
    "extract_patches_from_session",
    "extract_patches_from_cgats",
    "recommend_active_patches",
    "build_calibrated_forward",
    "evict_flywheel_cache",
]

ResidualMode = Literal["gpr", "tps", "none"]
SUPPORTED_RESIDUAL_MODES: Final[tuple[str, ...]] = ("gpr", "tps", "none")

_CAL_DEVICE_BY_LABEL: Final[dict[str, list[float]]] = {
    p["label"].upper(): [float(v) for v in p["device"]] for p in CAL_PATCHES
}

_MODEL_CACHE_LOCK = threading.RLock()
_MODEL_CACHE: OrderedDict[str, "CalibrationModel"] = OrderedDict()
_MODEL_CACHE_MAX = 32


def evict_flywheel_cache(key_prefix: str = "") -> None:
    """清理内存中的校准模型缓存（工艺 ICC 替换或飞轮更新时调用）。"""
    with _MODEL_CACHE_LOCK:
        if not key_prefix:
            _MODEL_CACHE.clear()
            return
        for k in [key for key in _MODEL_CACHE if key_prefix in key]:
            _MODEL_CACHE.pop(k, None)


# ---------------------------------------------------------------------------
# 数学工具：PAVA 保单调回归、核函数、解析 LOOCV
# ---------------------------------------------------------------------------


def _isotonic_nondecreasing(y: np.ndarray) -> np.ndarray:
    """Pool-Adjacent-Violators (PAVA) 一维保序非递减投影。"""
    vals = [float(v) for v in y]
    blocks: list[list[float]] = []  # [sum, count]
    for v in vals:
        blocks.append([v, 1.0])
        while len(blocks) >= 2 and (blocks[-2][0] / blocks[-2][1]) > (blocks[-1][0] / blocks[-1][1]):
            b = blocks.pop()
            blocks[-1][0] += b[0]
            blocks[-1][1] += b[1]
    out: list[float] = []
    for s, c in blocks:
        out.extend([s / c] * int(c))
    return np.asarray(out, dtype=np.float64)


def _pairwise_dist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    diff = a[:, None, :] - b[None, :, :]
    return np.sqrt(np.maximum(np.sum(diff * diff, axis=-1), 0.0))


def _matern32(dist: np.ndarray, length_scale: float) -> np.ndarray:
    s = math.sqrt(3.0) * dist / max(float(length_scale), 1e-6)
    return (1.0 + s) * np.exp(-s)


def _multiquadric(dist: np.ndarray, c: float) -> np.ndarray:
    return -np.sqrt(dist * dist + float(c) * float(c))


def _normalize_device_array(devices: np.ndarray, channels: int, scale: str = "auto") -> np.ndarray:
    arr = np.asarray(devices, dtype=np.float64).reshape(-1, channels)
    if scale == "unit":
        return np.clip(arr, 0.0, 1.0)
    if scale == "percent":
        return np.clip(arr / 100.0, 0.0, 1.0)
    if scale == "255":
        return np.clip(arr / 255.0, 0.0, 1.0)
    mx = float(np.max(arr)) if arr.size else 0.0
    if mx <= 1.0 + 1e-6:
        return np.clip(arr, 0.0, 1.0)
    if channels == 3 and mx > 100.5:
        return np.clip(arr / 255.0, 0.0, 1.0)
    return np.clip(arr / 100.0, 0.0, 1.0)


def _deduplicate_patches(
    devices: np.ndarray,
    labs: np.ndarray,
    tol: float = 1e-4,
) -> tuple[np.ndarray, np.ndarray]:
    """对同一设备坐标的复测色块取均值（去重防核矩阵奇异并压低仪器随机噪声）。"""
    n = len(devices)
    if n <= 1:
        return devices.copy(), labs.copy()
    used = np.zeros(n, dtype=bool)
    out_x: list[np.ndarray] = []
    out_y: list[np.ndarray] = []
    for i in range(n):
        if used[i]:
            continue
        dists = np.max(np.abs(devices - devices[i][None, :]), axis=1)
        group = np.where((~used) & (dists <= tol))[0]
        used[group] = True
        out_x.append(np.mean(devices[group], axis=0))
        out_y.append(np.mean(labs[group], axis=0))
    return np.asarray(out_x, dtype=np.float64), np.asarray(out_y, dtype=np.float64)


# ---------------------------------------------------------------------------
# Layer 1 / 2 / 3 拟合函数
# ---------------------------------------------------------------------------


def _fit_scca(
    base_forward: Callable[[np.ndarray], np.ndarray],
    x_dev: np.ndarray,
    y_lab: np.ndarray,
    channels: int,
) -> dict[str, Any]:
    """Layer 1：ISO 15339 / CGATS TR 016 纸白与黑点三刺激值自适应（SCCA）。"""
    # 识别纸白：CMYK 为全 0（max <= 0.01），RGB 为全 1（min >= 0.99）
    if channels == 4:
        white_mask = np.max(x_dev, axis=1) <= 0.01
    elif channels == 3:
        white_mask = np.min(x_dev, axis=1) >= 0.99
    else:
        white_mask = x_dev[:, 0] <= 0.01

    if not np.any(white_mask):
        return {"enabled": False, "reason": "未检出纸白色块"}

    w_idx = int(np.where(white_mask)[0][0])
    x_w = x_dev[w_idx : w_idx + 1]
    lab_ref_w = base_forward(x_w)[0]
    lab_meas_w = y_lab[w_idx]

    xyz_ref_w = lab_to_xyz_d50(lab_ref_w, ICC_D50_XYZ)
    xyz_meas_w = lab_to_xyz_d50(lab_meas_w, ICC_D50_XYZ)

    # 寻找最深实测暗调点（ICC L* < 28）作为实测黑位锚点；否则按 ISO 15339 比例推算黑位
    ref_labs_all = base_forward(x_dev)
    dark_idx = int(np.argmin(ref_labs_all[:, 0]))
    if float(ref_labs_all[dark_idx, 0]) < 28.0:
        xyz_ref_k = lab_to_xyz_d50(ref_labs_all[dark_idx], ICC_D50_XYZ)
        xyz_meas_k = lab_to_xyz_d50(y_lab[dark_idx], ICC_D50_XYZ)
        black_source = "measured"
    else:
        x_k_probe = np.ones((1, channels), dtype=np.float64) if channels == 4 else np.zeros((1, channels), dtype=np.float64)
        lab_ref_k = base_forward(x_k_probe)[0]
        xyz_ref_k = lab_to_xyz_d50(lab_ref_k, ICC_D50_XYZ)
        ratio = np.clip(xyz_meas_w / np.maximum(xyz_ref_w, 1e-6), 0.5, 1.5)
        xyz_meas_k = xyz_ref_k * ratio
        black_source = "scaled_ref"

    denom = np.maximum(xyz_ref_w - xyz_ref_k, 1e-4)
    gain = np.clip((xyz_meas_w - xyz_meas_k) / denom, 0.4, 1.8)
    offset = xyz_meas_w - gain * xyz_ref_w

    de_white = float(delta_e(lab_ref_w, lab_meas_w, "cie2000"))
    return {
        "enabled": True,
        "gain": [float(v) for v in gain],
        "offset": [float(v) for v in offset],
        "ref_white_lab": [round(float(v), 2) for v in lab_ref_w],
        "meas_white_lab": [round(float(v), 2) for v in lab_meas_w],
        "white_shift_de00": round(de_white, 3),
        "black_source": black_source,
    }


def _apply_scca_labs(labs: np.ndarray, scca: dict[str, Any]) -> np.ndarray:
    if not scca or not scca.get("enabled"):
        return labs
    gain = np.asarray(scca["gain"], dtype=np.float64)
    offset = np.asarray(scca["offset"], dtype=np.float64)
    xyz = lab_to_xyz_d50(labs, ICC_D50_XYZ)
    xyz_corr = np.maximum(xyz * gain[None, :] + offset[None, :], 0.0)
    return xyz_to_lab_d50(xyz_corr, ICC_D50_XYZ)


def _fit_1d_curves(
    scca_forward: Callable[[np.ndarray], np.ndarray],
    x_dev: np.ndarray,
    y_lab: np.ndarray,
    channels: int,
) -> dict[str, Any]:
    """Layer 2：由单通道梯尺反演逐通道保单调有效网点曲线 φ_c(x_c)。"""
    grid = np.linspace(0.0, 1.0, 401, dtype=np.float64)
    curves: list[dict[str, Any]] = []
    any_enabled = False

    for ch in range(channels):
        # 选出仅该通道非零的纯色梯级（其余通道 <= 0.01）
        if channels > 1:
            other_max = np.max(np.delete(x_dev, ch, axis=1), axis=1)
        else:
            other_max = np.zeros(len(x_dev), dtype=np.float64)
        mask = (other_max <= 0.01) & (x_dev[:, ch] > 0.01)
        idx = np.where(mask)[0]
        if len(idx) < 2:
            curves.append({"channel": ch, "enabled": False, "n_ramp": int(len(idx))})
            continue

        # 沿第 ch 通道计算 SCCA 校正后的单色轴 Lab
        axis_pts = np.zeros((len(grid), channels), dtype=np.float64)
        axis_pts[:, ch] = grid
        axis_labs = scca_forward(axis_pts)

        # 按设备值升序排列并反查每个实测梯级的有效网点值 e_k
        order = np.argsort(x_dev[idx, ch])
        idx = idx[order]
        xs = [0.0]
        es = [0.0]
        for i in idx:
            t_val = float(x_dev[i, ch])
            des = delta_e_batch(axis_labs, y_lab[i], "cie2000")
            e_val = float(grid[int(np.argmin(des))])
            # 若距前一点过近则跳过防止 PCHIP 重复横坐标
            if t_val - xs[-1] < 1e-3:
                continue
            xs.append(t_val)
            es.append(e_val)
        if xs[-1] < 0.999:
            # 未测到 100% 实地时外推末段斜率并锚定 1.0 → 1.0
            xs.append(1.0)
            es.append(1.0)

        xs_arr = np.asarray(xs, dtype=np.float64)
        es_arr = np.clip(_isotonic_nondecreasing(np.asarray(es, dtype=np.float64)), 0.0, 1.0)
        # 防止 PAVA 产生零斜率端点破坏边界
        es_arr[0] = 0.0
        # 验证 1D 曲线确实降低该通道梯尺的预测色差，否则不启用
        pchip = get_pchip()(xs_arr, es_arr)
        ramp_x = x_dev[idx].copy()
        before_labs = scca_forward(ramp_x)
        after_x = ramp_x.copy()
        after_x[:, ch] = np.clip(pchip(ramp_x[:, ch]), 0.0, 1.0)
        after_labs = scca_forward(after_x)
        mse_before = float(np.mean((before_labs - y_lab[idx]) ** 2))
        mse_after = float(np.mean((after_labs - y_lab[idx]) ** 2))

        if mse_after < mse_before * 0.98 and np.max(np.abs(es_arr - xs_arr)) > 2e-3:
            any_enabled = True
            # 采样 21 个均匀节点便于持久化与前端展示 TVI 曲线
            sample_t = np.linspace(0.0, 1.0, 21)
            sample_e = np.clip(pchip(sample_t), 0.0, 1.0)
            curves.append({
                "channel": ch,
                "enabled": True,
                "n_ramp": int(len(idx)),
                "knots_x": [round(float(v), 5) for v in xs_arr],
                "knots_y": [round(float(v), 5) for v in es_arr],
                "curve_21": [[round(float(t) * 100.0, 1), round(float(e) * 100.0, 2)] for t, e in zip(sample_t, sample_e)],
                "max_shift_pct": round(float(np.max(np.abs(es_arr - xs_arr)) * 100.0), 2),
            })
        else:
            curves.append({"channel": ch, "enabled": False, "n_ramp": int(len(idx))})

    return {"enabled": any_enabled, "channels": curves}


def _apply_1d_curves_x(x_dev: np.ndarray, curves_doc: dict[str, Any]) -> np.ndarray:
    if not curves_doc or not curves_doc.get("enabled"):
        return x_dev
    out = x_dev.copy()
    for cinfo in curves_doc.get("channels") or []:
        if not cinfo.get("enabled"):
            continue
        ch = int(cinfo["channel"])
        kx = np.asarray(cinfo["knots_x"], dtype=np.float64)
        ky = np.asarray(cinfo["knots_y"], dtype=np.float64)
        pchip = get_pchip()(kx, ky)
        out[:, ch] = np.clip(pchip(np.clip(out[:, ch], 0.0, 1.0)), 0.0, 1.0)
    return out


def _loocv_mean_de00(y_lab: np.ndarray | None, loo_err: np.ndarray) -> float | None:
    if y_lab is None or len(y_lab) == 0:
        return None
    y_hat = y_lab - loo_err
    y_hat[:, 0] = np.clip(y_hat[:, 0], 0.0, 100.0)
    y_hat[:, 1:] = np.clip(y_hat[:, 1:], -128.0, 128.0)
    return round(float(np.mean(delta_e_batch(y_hat, y_lab, "cie2000"))), 3)


def _fit_gpr_residual(
    x_dev: np.ndarray,
    residuals: np.ndarray,
    *,
    y_lab: np.ndarray | None = None,
) -> dict[str, Any]:
    """Layer 3a：Matérn-3/2 高斯过程回归（解析 LOOCV 自动选参 + 闭合后验方差）。"""
    n = len(x_dev)
    zero_mse = float(np.mean(residuals * residuals)) if n else 0.0
    if n < 5 or zero_mse < 1e-6:
        return {
            "enabled": False,
            "mode": "gpr",
            "reason": "样本不足或残差已近零",
            "loocv_rmse": math.sqrt(zero_mse),
            "loocv_mean_de00": _loocv_mean_de00(y_lab, residuals),
        }

    dist = _pairwise_dist(x_dev, x_dev)
    eye = np.eye(n, dtype=np.float64)
    best: dict[str, Any] | None = None

    for ell in (0.30, 0.45, 0.65, 0.95, 1.40, 2.00):
        K = _matern32(dist, ell)
        for nu in (0.003, 0.01, 0.03, 0.08, 0.20, 0.50, 1.20):
            A = K + nu * eye
            try:
                L = np.linalg.cholesky(A)
            except np.linalg.LinAlgError:
                continue
            # A^{-1} R 与 A^{-1} 对角线（精确解析 LOOCV：e_i = alpha_i / (A^{-1})_{ii}）
            y_tmp = np.linalg.solve(L, residuals)
            alpha = np.linalg.solve(L.T, y_tmp)
            L_inv = np.linalg.solve(L, eye)
            a_inv_diag = np.sum(L_inv * L_inv, axis=0)
            loo_err = alpha / np.maximum(a_inv_diag[:, None], 1e-12)
            loo_mse = float(np.mean(loo_err * loo_err))
            if best is None or loo_mse < best["loocv_mse"]:
                best = {
                    "ell": ell,
                    "nu": nu,
                    "alpha": alpha,
                    "L": L,
                    "loo_err": loo_err,
                    "loocv_mse": loo_mse,
                }

    if best is None or best["loocv_mse"] >= zero_mse * 0.985:
        return {
            "enabled": False,
            "mode": "gpr",
            "reason": "LOOCV 未优于纯物理先验（自动防过拟合回退）",
            "loocv_rmse": round(math.sqrt(zero_mse), 4),
            "loocv_mean_de00": _loocv_mean_de00(y_lab, residuals),
        }

    # 按通道估计信号方差 σ_f²（最大似然闭式解：R_c^T A^{-1} R_c / N）
    alpha = best["alpha"]
    sf2_per_ch = np.maximum(np.sum(residuals * alpha, axis=0) / max(n, 1), 1e-4)

    return {
        "enabled": True,
        "mode": "gpr",
        "length_scale": float(best["ell"]),
        "noise_ratio": float(best["nu"]),
        "sigma_f2": [float(v) for v in sf2_per_ch],
        "loocv_rmse": round(math.sqrt(best["loocv_mse"]), 4),
        "loocv_mean_de00": _loocv_mean_de00(y_lab, best["loo_err"]),
        "zero_rmse": round(math.sqrt(zero_mse), 4),
        "x_train": x_dev.tolist(),
        "alpha": alpha.tolist(),
    }


def _fit_tps_residual(
    x_dev: np.ndarray,
    residuals: np.ndarray,
    *,
    y_lab: np.ndarray | None = None,
) -> dict[str, Any]:
    """Layer 3b：正则化多二次薄板样条 RBF + 仿射趋势（Rippa 1999 解析 LOOCV 选参）。"""
    n, d = x_dev.shape
    zero_mse = float(np.mean(residuals * residuals)) if n else 0.0
    if n < d + 3 or zero_mse < 1e-6:
        return {
            "enabled": False,
            "mode": "tps",
            "reason": "样本不足或残差已近零",
            "loocv_rmse": math.sqrt(zero_mse),
            "loocv_mean_de00": _loocv_mean_de00(y_lab, residuals),
        }

    dist = _pairwise_dist(x_dev, x_dev)
    P = np.hstack([np.ones((n, 1), dtype=np.float64), x_dev])  # (n, d+1)
    m_poly = d + 1
    zeros_pp = np.zeros((m_poly, m_poly), dtype=np.float64)
    rhs = np.vstack([residuals, np.zeros((m_poly, 3), dtype=np.float64)])
    eye_n = np.eye(n, dtype=np.float64)

    best: dict[str, Any] | None = None
    for shape_c in (0.15, 0.35, 0.70):
        K = _multiquadric(dist, shape_c)
        for lam in (1e-4, 5e-4, 2e-3, 1e-2, 5e-2, 0.2, 0.8):
            sys_mat = np.block([[K + lam * eye_n, P], [P.T, zeros_pp]])
            try:
                inv_sys = np.linalg.inv(sys_mat)
            except np.linalg.LinAlgError:
                continue
            sol = inv_sys @ rhs
            w = sol[:n]
            c_poly = sol[n:]
            # Rippa (1999) 精确解析 LOOCV：e_i = w_i / (sys_mat^{-1})_{ii}
            diag_w = np.diag(inv_sys)[:n]
            if np.any(np.abs(diag_w) < 1e-12):
                continue
            loo_err = w / diag_w[:, None]
            loo_mse = float(np.mean(loo_err * loo_err))
            if best is None or loo_mse < best["loocv_mse"]:
                best = {
                    "shape_c": shape_c,
                    "lam": lam,
                    "w": w,
                    "c_poly": c_poly,
                    "loo_err": loo_err,
                    "loocv_mse": loo_mse,
                }

    if best is None or best["loocv_mse"] >= zero_mse * 0.985:
        return {
            "enabled": False,
            "mode": "tps",
            "reason": "LOOCV 未优于纯物理先验（自动防过拟合回退）",
            "loocv_rmse": round(math.sqrt(zero_mse), 4),
            "loocv_mean_de00": _loocv_mean_de00(y_lab, residuals),
        }

    return {
        "enabled": True,
        "mode": "tps",
        "shape_c": float(best["shape_c"]),
        "lambda": float(best["lam"]),
        "loocv_rmse": round(math.sqrt(best["loocv_mse"]), 4),
        "loocv_mean_de00": _loocv_mean_de00(y_lab, best["loo_err"]),
        "zero_rmse": round(math.sqrt(zero_mse), 4),
        "x_train": x_dev.tolist(),
        "weights": best["w"].tolist(),
        "poly": best["c_poly"].tolist(),
    }


# ---------------------------------------------------------------------------
# 运行时实时前向评估器：CalibrationModel
# ---------------------------------------------------------------------------


class CalibrationModel:
    """可即时推理的三层增量校准前向模型 ``f_real(x) = f_ICC+SCCA+1D(x) + r_hat(x)``。"""

    def __init__(
        self,
        base_forward: Callable[[np.ndarray], np.ndarray],
        channels: int,
        doc: dict[str, Any],
    ) -> None:
        self._base_forward = base_forward
        self.channels = int(channels)
        self.doc = doc
        self.scca = doc.get("scca") or {}
        self.curves = doc.get("curves_1d") or {}
        self.residual = doc.get("residual") or {}

        # 预构建 1D PCHIP 插值器避免热路径重复构造
        self._pchips: dict[int, Any] = {}
        if self.curves.get("enabled"):
            pchip_cls = get_pchip()
            for cinfo in self.curves.get("channels") or []:
                if cinfo.get("enabled"):
                    kx = np.asarray(cinfo["knots_x"], dtype=np.float64)
                    ky = np.asarray(cinfo["knots_y"], dtype=np.float64)
                    self._pchips[int(cinfo["channel"])] = pchip_cls(kx, ky)

        # 预构建 Layer 3 核缓存与 Cholesky 因子（供快速推理与后验不确定度查询）
        self._x_train: np.ndarray | None = None
        self._alpha: np.ndarray | None = None
        self._gpr_L: np.ndarray | None = None
        self._sigma_f2: np.ndarray | None = None
        self._tps_w: np.ndarray | None = None
        self._tps_poly: np.ndarray | None = None

        if self.residual.get("enabled"):
            self._x_train = np.asarray(self.residual["x_train"], dtype=np.float64)
            mode = self.residual.get("mode")
            if mode == "gpr":
                self._alpha = np.asarray(self.residual["alpha"], dtype=np.float64)
                self._sigma_f2 = np.asarray(self.residual["sigma_f2"], dtype=np.float64)
                dist = _pairwise_dist(self._x_train, self._x_train)
                K = _matern32(dist, float(self.residual["length_scale"]))
                A = K + float(self.residual["noise_ratio"]) * np.eye(len(self._x_train), dtype=np.float64)
                self._gpr_L = np.linalg.cholesky(A)
            elif mode == "tps":
                self._tps_w = np.asarray(self.residual["weights"], dtype=np.float64)
                self._tps_poly = np.asarray(self.residual["poly"], dtype=np.float64)

    @property
    def version(self) -> int:
        return int(self.doc.get("version", 1))

    @property
    def fingerprint(self) -> str:
        return str(self.doc.get("fingerprint") or f"v{self.version}")

    def predict_layer1_scca(self, values: np.ndarray) -> np.ndarray:
        vals = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
        if vals.ndim == 1:
            vals = vals.reshape(1, self.channels)
        return _apply_scca_labs(self._base_forward(vals), self.scca)

    def predict_layer2_1d(self, values: np.ndarray) -> np.ndarray:
        vals = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
        if vals.ndim == 1:
            vals = vals.reshape(1, self.channels)
        if self._pchips:
            mapped = vals.copy()
            for ch, pchip in self._pchips.items():
                mapped[:, ch] = np.clip(pchip(mapped[:, ch]), 0.0, 1.0)
        else:
            mapped = vals
        return _apply_scca_labs(self._base_forward(mapped), self.scca)

    def predict_residual(self, values: np.ndarray) -> np.ndarray:
        vals = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
        if vals.ndim == 1:
            vals = vals.reshape(1, self.channels)
        n = len(vals)
        if not self.residual.get("enabled") or self._x_train is None:
            return np.zeros((n, 3), dtype=np.float64)

        mode = self.residual.get("mode")
        dist = _pairwise_dist(vals, self._x_train)
        if mode == "gpr" and self._alpha is not None:
            k_star = _matern32(dist, float(self.residual["length_scale"]))
            return k_star @ self._alpha
        if mode == "tps" and self._tps_w is not None and self._tps_poly is not None:
            k_star = _multiquadric(dist, float(self.residual["shape_c"]))
            P = np.hstack([np.ones((n, 1), dtype=np.float64), vals])
            return k_star @ self._tps_w + P @ self._tps_poly
        return np.zeros((n, 3), dtype=np.float64)

    def predict(self, values: np.ndarray) -> np.ndarray:
        """完整三层实时前向预测：设备值 ``(N, C) [0,1]`` → 真实物理 Lab ``(N, 3)``。"""
        vals = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
        single = vals.ndim == 1
        arr = vals.reshape(1, self.channels) if single else vals
        lab = self.predict_layer2_1d(arr) + self.predict_residual(arr)
        lab[:, 0] = np.clip(lab[:, 0], 0.0, 100.0)
        lab[:, 1:] = np.clip(lab[:, 1:], -128.0, 128.0)
        return lab[0] if single else lab

    def __call__(self, values: np.ndarray) -> np.ndarray:
        return self.predict(values)

    def posterior_uncertainty_de(self, values: np.ndarray) -> np.ndarray:
        """返回每个候选点在 Lab 空间的后验预测不确定度 ``σ_ΔE(x)``（基于 GPR 方差）。"""
        vals = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0).reshape(-1, self.channels)
        if self._x_train is not None and self._gpr_L is not None and self._sigma_f2 is not None:
            ell = float(self.residual["length_scale"])
            k_star = _matern32(_pairwise_dist(vals, self._x_train), ell)  # (M, N)
            v = np.linalg.solve(self._gpr_L, k_star.T)  # (N, M)
            red_var = np.clip(1.0 - np.sum(v * v, axis=0), 0.0, 1.0)
            total_sf2 = float(np.sum(self._sigma_f2))
            return np.sqrt(np.maximum(red_var * total_sf2, 0.0))

        # 若 Layer 3 未启用或使用 TPS：按与已测样本的 Matérn-3/2 距离代理构造几何覆盖不确定度
        x_obs = np.asarray(self.doc.get("x_observed") or [], dtype=np.float64)
        if x_obs.size == 0:
            return np.ones(len(vals), dtype=np.float64) * 3.0
        x_obs = x_obs.reshape(-1, self.channels)
        ell = 0.55
        K = _matern32(_pairwise_dist(x_obs, x_obs), ell) + 0.04 * np.eye(len(x_obs))
        L = np.linalg.cholesky(K)
        k_star = _matern32(_pairwise_dist(vals, x_obs), ell)
        v = np.linalg.solve(L, k_star.T)
        red_var = np.clip(1.0 - np.sum(v * v, axis=0), 0.0, 1.0)
        return np.sqrt(red_var) * 3.0


# ---------------------------------------------------------------------------
# 一键拟合入口与测量提取器
# ---------------------------------------------------------------------------


def fit_flywheel_model(
    icc_bytes: bytes,
    device_space: str,
    devices: np.ndarray | list[list[float]],
    measured_labs: np.ndarray | list[list[float]],
    *,
    residual_mode: ResidualMode = "gpr",
    enable_scca: bool = True,
    enable_1d: bool = True,
    device_scale: str = "auto",
    intent: str = "relative",
) -> CalibrationModel:
    """用小样本实测色块拟合三层渐进校准飞轮模型。"""
    from .recipe import _build_forward

    mode = str(residual_mode).strip().lower()
    if mode not in SUPPORTED_RESIDUAL_MODES:
        raise ValueError(f"不支持的残差模型: {residual_mode!r}（支持 {' / '.join(SUPPORTED_RESIDUAL_MODES)}）")

    channels = SPACE_CHANNELS.get(device_space, 3)
    base_forward = _build_forward(icc_bytes, channels, intent=intent)

    x_raw = _normalize_device_array(np.asarray(devices, dtype=np.float64), channels, scale=device_scale)
    y_raw = np.asarray(measured_labs, dtype=np.float64).reshape(-1, 3)
    if len(x_raw) != len(y_raw) or len(x_raw) == 0:
        raise ValueError("设备值与实测 Lab 数量不匹配或为空")
    valid = np.all(np.isfinite(x_raw), axis=1) & np.all(np.isfinite(y_raw), axis=1)
    x_raw, y_raw = x_raw[valid], y_raw[valid]
    if len(x_raw) == 0:
        raise ValueError("无有效有限测量色块")

    x_dev, y_lab = _deduplicate_patches(x_raw, y_raw)

    # 基准（纯 ICC）拟合前误差
    icc_labs = base_forward(x_dev)
    de0_arr = delta_e_batch(icc_labs, y_lab, "cie2000")

    # Layer 1: SCCA 纸白自适应
    scca = _fit_scca(base_forward, x_dev, y_lab, channels) if enable_scca else {"enabled": False}
    scca_forward = lambda arr: _apply_scca_labs(base_forward(arr), scca)  # noqa: E731
    de1_arr = delta_e_batch(scca_forward(x_dev), y_lab, "cie2000")

    # Layer 2: 1D 逐通道有效网点曲线
    curves_1d = _fit_1d_curves(scca_forward, x_dev, y_lab, channels) if enable_1d else {"enabled": False, "channels": []}
    l2_labs = scca_forward(_apply_1d_curves_x(x_dev, curves_1d))
    de2_arr = delta_e_batch(l2_labs, y_lab, "cie2000")

    # Layer 3: 4D 非线性残差场
    residuals = y_lab - l2_labs
    if mode == "gpr":
        res_doc = _fit_gpr_residual(x_dev, residuals, y_lab=y_lab)
    elif mode == "tps":
        res_doc = _fit_tps_residual(x_dev, residuals, y_lab=y_lab)
    else:
        res_doc = {"enabled": False, "mode": "none", "loocv_mean_de00": round(float(np.mean(de2_arr)), 3)}

    fp_raw = f"{len(x_dev)}:{mode}:{float(np.sum(x_dev)):.4f}:{float(np.sum(y_lab)):.4f}"
    fingerprint = hashlib.sha256(fp_raw.encode("ascii")).hexdigest()[:12]

    doc: dict[str, Any] = {
        "device_space": device_space,
        "channels": channels,
        "residual_mode": mode,
        "n_raw": int(len(x_raw)),
        "n_unique": int(len(x_dev)),
        "x_observed": [[round(float(v), 5) for v in row] for row in x_dev],
        "y_observed": [[round(float(v), 3) for v in row] for row in y_lab],
        "scca": scca,
        "curves_1d": curves_1d,
        "residual": res_doc,
        "fingerprint": fingerprint,
        "fitted_at": datetime.now().isoformat(timespec="seconds"),
    }
    model = CalibrationModel(base_forward, channels, doc)
    final_labs = model.predict(x_dev)
    de3_arr = delta_e_batch(final_labs, y_lab, "cie2000")

    doc["metrics"] = {
        "n_patches": int(len(x_dev)),
        "pure_icc_mean_de00": round(float(np.mean(de0_arr)), 3),
        "pure_icc_p95_de00": round(float(np.percentile(de0_arr, 95)), 3),
        "after_scca_mean_de00": round(float(np.mean(de1_arr)), 3),
        "after_scca_p95_de00": round(float(np.percentile(de1_arr, 95)), 3),
        "after_1d_mean_de00": round(float(np.mean(de2_arr)), 3),
        "after_1d_p95_de00": round(float(np.percentile(de2_arr, 95)), 3),
        "after_flywheel_mean_de00": round(float(np.mean(de3_arr)), 3),
        "after_flywheel_p95_de00": round(float(np.percentile(de3_arr, 95)), 3),
        "residual_loocv_rmse": res_doc.get("loocv_rmse"),
        "residual_loocv_mean_de00": res_doc.get("loocv_mean_de00"),
        "layers_active": {
            "scca": bool(scca.get("enabled")),
            "curves_1d": bool(curves_1d.get("enabled")),
            "residual": bool(res_doc.get("enabled")),
            "residual_mode": res_doc.get("mode", mode),
        },
    }
    return model


def _resolve_patch_device(patch: dict[str, Any], channels: int) -> list[float] | None:
    if channels == 4:
        cmyk = patch.get("cmyk")
        if isinstance(cmyk, (list, tuple)) and len(cmyk) == 4:
            return [float(v) for v in cmyk]
        # 兼容 V0.7 28 色块校准版（通过色块标签 / P 编号解析 CMYK 设备值）
        raw_label = str(patch.get("label") or "").strip().upper()
        canon = CAL_INDEX_MAP.get(raw_label, raw_label)
        if canon in _CAL_DEVICE_BY_LABEL:
            return list(_CAL_DEVICE_BY_LABEL[canon])
    elif channels == 3:
        rgb = patch.get("rgb")
        if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
            return [float(v) for v in rgb]
    return None


def extract_patches_from_session(
    session: dict[str, Any],
    device_space: str,
    *,
    verified_only: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """从 MeasurementStore 会话提取可信的 ``(devices, labs)`` 训练样本对。"""
    channels = SPACE_CHANNELS.get(device_space, 3)
    devs: list[list[float]] = []
    labs: list[list[float]] = []

    for rec in (session.get("records") or {}).values():
        if verified_only and rec.get("reliability") != "verified":
            continue
        for patch in rec.get("patches") or []:
            dev = _resolve_patch_device(patch, channels)
            lab = effective_lab(patch)
            if dev is not None and lab is not None and len(lab) == 3:
                devs.append(dev)
                labs.append([float(v) for v in lab])

    if not devs:
        raise ValueError("测量会话中未提取到带设备坐标的有效实测色块（请确认含 CMYK/RGB 列或校准版色块标签，且记录为 verified）")
    return np.asarray(devs, dtype=np.float64), np.asarray(labs, dtype=np.float64)


def extract_patches_from_cgats(
    raw: bytes,
    device_space: str,
) -> tuple[np.ndarray, np.ndarray]:
    """直接从原始 CGATS.17 字节流提取 ``(devices, labs)`` 样本对。"""
    channels = SPACE_CHANNELS.get(device_space, 3)
    parsed = parse_measurement_text(raw)
    devs: list[list[float]] = []
    labs: list[list[float]] = []
    for pt in parsed.patches:
        pdict = {
            "label": pt.label,
            "cmyk": pt.cmyk,
            "rgb": pt.rgb,
            "lab": pt.lab,
            "lab_integrated": pt.lab_integrated,
            "xyz": pt.xyz,
        }
        dev = _resolve_patch_device(pdict, channels)
        lab = effective_lab(pdict)
        if dev is not None and lab is not None and len(lab) == 3:
            devs.append(dev)
            labs.append([float(v) for v in lab])
    if not devs:
        raise ValueError("CGATS 文件未包含匹配当前工艺空间的设备列（CMYK_C..K / RGB_R..B）或有效 Lab")
    return np.asarray(devs, dtype=np.float64), np.asarray(labs, dtype=np.float64)


# ---------------------------------------------------------------------------
# 主动采样（Active Sampling）：序贯方差缩减推荐下一批增补色块
# ---------------------------------------------------------------------------


def _build_candidate_pool(channels: int, tac_limit: float = 300.0) -> np.ndarray:
    """构建覆盖全印刷色域与关键灰平衡/叠印区域的物理合法候选色块池。"""
    if channels == 4:
        axes = np.array([0.0, 0.2, 0.4, 0.65, 0.85, 1.0], dtype=np.float64)
        g0, g1, g2, g3 = np.meshgrid(axes, axes, axes, axes, indexing="ij")
        pool = np.stack([g0.ravel(), g1.ravel(), g2.ravel(), g3.ravel()], axis=1)
        tac_u = float(np.clip(tac_limit, 100.0, 400.0)) / 100.0
        pool = pool[np.sum(pool, axis=1) <= tac_u + 1e-6]
        # 补充典型肤色、中性灰平衡与二/三次暗调色块
        extras = np.array([
            [0.15, 0.35, 0.40, 0.0],
            [0.25, 0.45, 0.50, 0.05],
            [0.40, 0.32, 0.32, 0.15],
            [0.60, 0.50, 0.50, 0.35],
            [0.75, 0.65, 0.65, 0.55],
            [0.50, 0.25, 0.0, 0.20],
            [0.0, 0.55, 0.80, 0.15],
            [0.65, 0.0, 0.65, 0.20],
        ], dtype=np.float64)
        extras = extras[np.sum(extras, axis=1) <= tac_u + 1e-6]
        return np.vstack([pool, extras])

    axes = np.linspace(0.0, 1.0, 9, dtype=np.float64)
    if channels == 3:
        g0, g1, g2 = np.meshgrid(axes, axes, axes, indexing="ij")
        return np.stack([g0.ravel(), g1.ravel(), g2.ravel()], axis=1)
    return np.linspace(0.0, 1.0, 65, dtype=np.float64).reshape(-1, 1)


def recommend_active_patches(
    model: CalibrationModel,
    *,
    n_patches: int = 12,
    tac_limit: float = 300.0,
    min_spacing: float = 0.08,
) -> dict[str, Any]:
    """基于 GPR 后验不确定度与 Kriging Believer 序贯方差缩减推荐下一批待测增补色块。"""
    n_pick = int(np.clip(n_patches, 1, 64))
    pool = _build_candidate_pool(model.channels, tac_limit=tac_limit)

    x_obs = np.asarray(model.doc.get("x_observed") or [], dtype=np.float64)
    if x_obs.size > 0:
        x_obs = x_obs.reshape(-1, model.channels)
        # 过滤与已测色块过于接近的候选点
        min_d = np.min(_pairwise_dist(pool, x_obs), axis=1)
        pool = pool[min_d >= float(min_spacing)]
    else:
        x_obs = np.zeros((0, model.channels), dtype=np.float64)

    if len(pool) == 0:
        return {"count": 0, "patches": [], "cgats_target": ""}

    # 核超参（优先沿用当前 GPR 拟合超参）
    res_doc = model.residual or {}
    ell = float(res_doc.get("length_scale", 0.55))
    nu = float(res_doc.get("noise_ratio", 0.04))
    sf2 = float(np.sum(res_doc.get("sigma_f2") or [3.0, 3.0, 3.0]))

    # 计算初始后验协方差对角线，并通过序贯 Kriging Believer 更新方差防聚团
    active_x = x_obs.copy()
    selected_idx: list[int] = []
    selected_sigma: list[float] = []
    available = np.ones(len(pool), dtype=bool)

    for _ in range(min(n_pick, len(pool))):
        if len(active_x) == 0:
            # 尚无样本时优先选中心/纸白附近再逐次外扩
            var = np.ones(len(pool), dtype=np.float64)
        else:
            K = _matern32(_pairwise_dist(active_x, active_x), ell) + nu * np.eye(len(active_x))
            L = np.linalg.cholesky(K)
            k_star = _matern32(_pairwise_dist(pool, active_x), ell)
            v = np.linalg.solve(L, k_star.T)
            var = np.clip(1.0 - np.sum(v * v, axis=0), 0.0, 1.0)

        scores = np.where(available, var, -1.0)
        best_i = int(np.argmax(scores))
        if scores[best_i] <= 0.0:
            break
        selected_idx.append(best_i)
        selected_sigma.append(math.sqrt(max(float(var[best_i]) * sf2, 0.0)))
        available[best_i] = False
        # 同步屏蔽与刚选中点过近的候选点，确保色块分布覆盖全色域
        d_new = np.linalg.norm(pool - pool[best_i][None, :], axis=1)
        available &= d_new >= float(min_spacing)
        active_x = np.vstack([active_x, pool[best_i : best_i + 1]])

    picked_x = pool[selected_idx]
    pred_labs = model.predict(picked_x)

    patches: list[dict[str, Any]] = []
    cgats_lines = [
        "CGATS.17",
        'ORIGINATOR "Color Workshop M3 Active Sampling"',
        f'CREATED "{datetime.now().strftime("%Y-%m-%d")}"',
        "BEGIN_DATA_FORMAT",
        (
            "SAMPLE_NAME CMYK_C CMYK_M CMYK_Y CMYK_K LAB_L LAB_A LAB_B"
            if model.channels == 4
            else "SAMPLE_NAME RGB_R RGB_G RGB_B LAB_L LAB_A LAB_B"
        ),
        "END_DATA_FORMAT",
        f"NUMBER_OF_SETS {len(picked_x)}",
        "BEGIN_DATA",
    ]

    for k, (dev, lab, sig) in enumerate(zip(picked_x, pred_labs, selected_sigma), start=1):
        label = f"AS{k:02d}"
        pct = [round(float(v) * 100.0, 1) for v in dev]
        lab_r = [round(float(v), 2) for v in lab]
        patches.append({
            "label": label,
            "device": pct,
            "tac": round(float(sum(pct)), 1) if model.channels == 4 else None,
            "predicted_lab": lab_r,
            "uncertainty_de": round(float(sig), 3),
        })
        dev_str = " ".join(f"{v:.1f}" for v in pct)
        lab_str = " ".join(f"{v:.2f}" for v in lab_r)
        cgats_lines.append(f"{label} {dev_str} {lab_str}")

    cgats_lines.append("END_DATA")
    return {
        "count": len(patches),
        "tac_limit": round(float(tac_limit), 1) if model.channels == 4 else None,
        "mean_uncertainty_de": round(float(np.mean(selected_sigma)), 3) if selected_sigma else 0.0,
        "patches": patches,
        "cgats_target": "\n".join(cgats_lines) + "\n",
    }


# ---------------------------------------------------------------------------
# 持久化存储（data/flywheels.json）与统一前向构建入口
# ---------------------------------------------------------------------------


class FlywheelStore:
    """工艺级三层增量校准飞轮持久化存储（data/flywheels.json，key=process_id）。"""

    def __init__(self, path=None) -> None:
        self._store = JsonStore(path if path is not None else (lambda: get_data_dir() / "flywheels.json"))

    def get(self, process_id: str) -> dict[str, Any] | None:
        return self._store.get(process_id)

    def get_active(self, process_id: str, icc_sha256: str) -> dict[str, Any] | None:
        doc = self._store.get(process_id)
        if not doc or doc.get("icc_sha256") != icc_sha256:
            return None
        return doc

    def reset(self, process_id: str) -> bool:
        evict_flywheel_cache(process_id)
        return self._store.delete(process_id)

    def fit_and_save(
        self,
        process_doc: dict[str, Any],
        icc_bytes: bytes,
        devices: np.ndarray | list[list[float]],
        measured_labs: np.ndarray | list[list[float]],
        *,
        residual_mode: ResidualMode = "gpr",
        merge_existing: bool = True,
        device_scale: str = "auto",
        source: str = "manual",
    ) -> tuple[dict[str, Any], CalibrationModel]:
        """拟合（可选增量合并历史实测色块）并原子持久化飞轮模型，自动推进版本号 v1→v2→v3。"""
        pid = process_doc["id"]
        sha = str(process_doc.get("icc_sha256") or hashlib.sha256(icc_bytes).hexdigest()[:16])
        space = process_doc["icc_meta"]["device_space"]
        channels = SPACE_CHANNELS.get(space, 3)

        x_new = _normalize_device_array(np.asarray(devices, dtype=np.float64), channels, scale=device_scale)
        y_new = np.asarray(measured_labs, dtype=np.float64).reshape(-1, 3)

        prev = self.get_active(pid, sha)
        if merge_existing and prev is not None and prev.get("x_observed"):
            x_prev = np.asarray(prev["x_observed"], dtype=np.float64).reshape(-1, channels)
            y_prev = np.asarray(prev["y_observed"], dtype=np.float64).reshape(-1, 3)
            x_all = np.vstack([x_prev, x_new])
            y_all = np.vstack([y_prev, y_new])
        else:
            x_all, y_all = x_new, y_new

        model = fit_flywheel_model(
            icc_bytes,
            space,
            x_all,
            y_all,
            residual_mode=residual_mode,
            device_scale="unit",
        )
        version = int(prev.get("version", 0)) + 1 if prev is not None else 1
        history = list(prev.get("history") or []) if prev is not None else []
        history.append({
            "version": version,
            "source": source,
            "added_patches": int(len(x_new)),
            "total_unique_patches": int(model.doc["n_unique"]),
            "pure_icc_mean_de00": model.doc["metrics"]["pure_icc_mean_de00"],
            "after_flywheel_mean_de00": model.doc["metrics"]["after_flywheel_mean_de00"],
            "residual_loocv_rmse": model.doc["metrics"]["residual_loocv_rmse"],
            "residual_loocv_mean_de00": model.doc["metrics"].get("residual_loocv_mean_de00"),
            "fitted_at": model.doc["fitted_at"],
        })

        saved_doc = {
            **model.doc,
            "process_id": pid,
            "icc_sha256": sha,
            "version": version,
            "history": history[-20:],
        }
        model.doc = saved_doc
        self._store.put(pid, saved_doc)
        evict_flywheel_cache(pid)
        try:
            from .devicelink import evict_devicelink_cache
            evict_devicelink_cache(sha)
        except Exception:  # noqa: BLE001
            pass
        return saved_doc, model

    def load_model(
        self,
        process_id: str,
        icc_bytes: bytes,
        device_space: str,
        icc_sha256: str,
        *,
        intent: str = "relative",
    ) -> CalibrationModel | None:
        """加载并缓存工艺当前生效的校准飞轮模型；若不存在或 ICC 已换则返回 None。"""
        doc = self.get_active(process_id, icc_sha256)
        if doc is None:
            return None
        key = f"{process_id}:{icc_sha256}:v{doc.get('version', 1)}:{doc.get('fingerprint', '')}:{intent}"
        with _MODEL_CACHE_LOCK:
            hit = _MODEL_CACHE.get(key)
            if hit is not None:
                _MODEL_CACHE.move_to_end(key)
                return hit
        from .recipe import _build_forward

        channels = SPACE_CHANNELS.get(device_space, 3)
        base_forward = _build_forward(icc_bytes, channels, intent=intent)
        model = CalibrationModel(base_forward, channels, doc)
        with _MODEL_CACHE_LOCK:
            _MODEL_CACHE[key] = model
            _MODEL_CACHE.move_to_end(key)
            while len(_MODEL_CACHE) > _MODEL_CACHE_MAX:
                _MODEL_CACHE.popitem(last=False)
        return model


def build_calibrated_forward(
    icc_bytes: bytes,
    device_space: str,
    *,
    flywheel_model: CalibrationModel | None = None,
    device_bias=None,
    intent: str = "relative",
) -> Callable[[np.ndarray], np.ndarray]:
    """统一前向物理模型入口：优先使用激活的 M3 飞轮校准模型，否则回退 M1 float64 ICC + 可选 bias。"""
    if flywheel_model is not None:
        return flywheel_model.predict

    from .recipe import _build_forward

    channels = SPACE_CHANNELS.get(device_space, 3)
    base_forward = _build_forward(icc_bytes, channels, intent=intent)
    if device_bias is None:
        return base_forward
    arr = np.asarray(device_bias, dtype=np.float64)
    if arr.shape != (channels,) or not np.all(np.isfinite(arr)):
        return base_forward
    clipped = np.clip(arr, -0.15, 0.15)
    if not np.any(np.abs(clipped) > 1e-9):
        return base_forward

    def _biased(vals: np.ndarray) -> np.ndarray:
        v = np.asarray(vals, dtype=np.float64)
        if v.ndim == 1:
            v = v.reshape(1, channels)
        return base_forward(np.clip(v - clipped[None, :], 0.0, 1.0))

    return _biased
