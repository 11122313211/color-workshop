"""印刷分色约束求解与一维同色异谱 K-流形分析（M2 印刷色彩工程核心）。

CMYK 四色印刷存在 4 个控制自由度（C/M/Y/K）与 3 个色度约束（L*/a*/b*），
因此色域内部绝大多数颜色对应一条 **一维同色异谱流形（Equi-Color K-Manifold）**。
在真实印刷生产中（胶印铜版纸 TAC ≤ 300%、非涂布纸 ≤ 260%、新闻纸 ≤ 240%、柔印 ≤ 280%），
必须在该流形上结合总墨量上限（TAC）、灰成分替代策略（GCR）与网点波动灵敏度
``‖∂Lab/∂x‖_F`` 择优分色。

实现基于 M1 纯 NumPy float64 ICC 正向引擎：
- 批量向量化阻尼高斯-牛顿 / Levenberg–Marquardt（LM）在固定 K 切片上反解 ``(C, M, Y)``；
- 同时计算完整 3×4 数值雅可比 ``∂Lab/∂(C,M,Y,K)``（每 1% 网点漂移引起的 ΔE 灵敏度）；
- 支持 7 种工业 GCR 策略（``none`` / ``light`` / ``medium`` / ``heavy`` / ``max_k`` /
  ``min_sensitivity`` / ``custom``）与严格 TAC 单纯形投影约束。
"""

from __future__ import annotations

from typing import Any, Callable, Final, Literal

import numpy as np

from ..algorithms.core import delta_e, delta_e_batch
from .recipe import CHANNEL_NAMES, _build_forward

__all__ = [
    "GcrStrategy",
    "SUPPORTED_GCR_STRATEGIES",
    "GCR_LABELS",
    "solve_k_manifold",
    "separate_cmyk_constrained",
]

GcrStrategy = Literal["none", "light", "medium", "heavy", "max_k", "min_sensitivity", "custom"]
SUPPORTED_GCR_STRATEGIES: Final[tuple[str, ...]] = (
    "none",
    "light",
    "medium",
    "heavy",
    "max_k",
    "min_sensitivity",
    "custom",
)
GCR_LABELS: Final[dict[str, str]] = {
    "none": "无/最小 GCR（优先彩墨，最低 K）",
    "light": "轻度 GCR（K 位于可行区间 25%）",
    "medium": "中度 GCR（K 位于可行区间 50%，均衡推荐）",
    "heavy": "重度 GCR（K 位于可行区间 75%，显著省墨）",
    "max_k": "最大 GCR（最高可行 K，最低总墨量与灰平衡最稳）",
    "min_sensitivity": "最小灵敏度 GCR（最低 ‖∂Lab/∂x‖_F，最抗机台漂移）",
    "custom": "指定目标 K%（在可行流形上最接近 k_target）",
}


def _project_box_tac(
    x: np.ndarray,
    tac_limit_unit: float,
    *,
    k_max_unit: float = 1.0,
    fix_k: bool = False,
) -> np.ndarray:
    """将 CMYK 向量（0–1 单位）投影至箱式总墨量约束集合 ``{0<=x<=1, sum(x)<=T, x[3]<=K_max}``。"""
    arr = np.asarray(x, dtype=np.float64).copy()
    single = arr.ndim == 1
    if single:
        arr = arr.reshape(1, -1)

    arr[:, :3] = np.clip(arr[:, :3], 0.0, 1.0)
    arr[:, 3] = np.clip(arr[:, 3], 0.0, min(1.0, float(k_max_unit)))

    t_lim = float(np.clip(tac_limit_unit, 0.0, 4.0))
    for i in range(len(arr)):
        row = arr[i]
        if float(np.sum(row)) <= t_lim + 1e-12:
            continue
        if fix_k:
            # 固定 K，仅在 [0, 1]^3 上将 C+M+Y 投影至 <= max(0, T - K)
            rem = max(0.0, t_lim - float(row[3]))
            cmy = row[:3].copy()
            s = float(np.sum(cmy))
            if s > rem:
                # 精确二分水填充投影：min ||v - cmy||^2 s.t. 0<=v<=1, sum(v)=rem
                lo, hi = -1.0, 1.0
                for _ in range(28):
                    mid = 0.5 * (lo + hi)
                    if float(np.sum(np.clip(cmy - mid, 0.0, 1.0))) > rem:
                        lo = mid
                    else:
                        hi = mid
                row[:3] = np.clip(cmy - hi, 0.0, 1.0)
        else:
            # 4 通道联合投影（保持 K <= k_max_unit）
            ub = np.array([1.0, 1.0, 1.0, min(1.0, float(k_max_unit))], dtype=np.float64)
            lo, hi = -1.0, 1.0
            for _ in range(28):
                mid = 0.5 * (lo + hi)
                if float(np.sum(np.clip(row - mid, 0.0, ub))) > t_lim:
                    lo = mid
                else:
                    hi = mid
            row[:] = np.clip(row - hi, 0.0, ub)
        arr[i] = row

    return arr[0] if single else arr


def _make_effective_forward(
    icc_bytes: bytes,
    device_bias=None,
    flywheel_model=None,
) -> Callable[[np.ndarray], np.ndarray]:
    if flywheel_model is not None:
        return flywheel_model.predict
    forward = _build_forward(icc_bytes, 4)
    bias = None
    if device_bias is not None:
        arr = np.asarray(device_bias, dtype=np.float64)
        if arr.shape == (4,) and np.all(np.isfinite(arr)):
            clipped = np.clip(arr, -0.15, 0.15)
            if np.any(np.abs(clipped) > 1e-9):
                bias = clipped

    def eff_forward(vals: np.ndarray) -> np.ndarray:
        v = np.asarray(vals, dtype=np.float64)
        if v.ndim == 1:
            v = v.reshape(1, 4)
        if bias is None:
            return forward(np.clip(v, 0.0, 1.0))
        return forward(np.clip(v - bias[None, :], 0.0, 1.0))

    return eff_forward


def _initial_cmy_seeds_per_k(
    eff_forward: Callable[[np.ndarray], np.ndarray],
    target_lab: np.ndarray,
    k_grid: np.ndarray,
    *,
    coarse_n: int = 7,
) -> np.ndarray:
    """在每个固定 K 切片上用粗网格（7³=343 点）快速给出全局最近邻 CMY 初值。"""
    axes = np.linspace(0.0, 1.0, coarse_n, dtype=np.float64)
    g0, g1, g2 = np.meshgrid(axes, axes, axes, indexing="ij")
    cmy_grid = np.stack([g0.ravel(), g1.ravel(), g2.ravel()], axis=1)  # (343, 3)
    n_cmy = len(cmy_grid)
    n_k = len(k_grid)

    # 一次性批量评估全部 (n_k * 343, 4) 点，避免 Python 循环多次触发开销
    all_pts = np.empty((n_k * n_cmy, 4), dtype=np.float64)
    all_pts[:, :3] = np.tile(cmy_grid, (n_k, 1))
    all_pts[:, 3] = np.repeat(k_grid, n_cmy)

    all_labs = eff_forward(all_pts).reshape(n_k, n_cmy, 3)
    dists = np.linalg.norm(all_labs - target_lab[None, None, :], axis=2)
    best_idx = np.argmin(dists, axis=1)
    return cmy_grid[best_idx].copy()


def _batch_lm_fixed_k(
    eff_forward: Callable[[np.ndarray], np.ndarray],
    target_lab: np.ndarray,
    init_cmy: np.ndarray,
    k_grid: np.ndarray,
    *,
    max_iters: int = 12,
    eps_jac: float = 1e-3,
    tac_limit_unit: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """批量向量化阻尼高斯-牛顿（Levenberg–Marquardt）在全部固定 K 切片上同时求解 CMY。

    返回:
        ``(cmyk(M,4), labs(M,3), jac_4ch(M,3,4))``，其中 ``jac_4ch`` 为每通道单位增量
        （0–1 标度）对应的 ``∂Lab/∂(C,M,Y,K)``。
    """
    m = len(k_grid)
    x = np.empty((m, 4), dtype=np.float64)
    x[:, :3] = np.clip(init_cmy, 0.0, 1.0)
    x[:, 3] = np.clip(k_grid, 0.0, 1.0)
    if tac_limit_unit is not None:
        x = _project_box_tac(x, tac_limit_unit, fix_k=True)

    labs = eff_forward(x)
    res = labs - target_lab[None, :]
    err2 = np.sum(res * res, axis=1)
    lam = np.full(m, 1.0, dtype=np.float64)
    eye3 = np.eye(3, dtype=np.float64)

    for _ in range(max_iters):
        # 构造 (3*M, 4) 扰动矩阵一次算完 3×3 雅可比 ∂Lab/∂(C,M,Y)
        pert = np.repeat(x, 3, axis=0)
        deltas = np.empty((m, 3), dtype=np.float64)
        for ch in range(3):
            # 靠近 1.0 时用后向差分，避免截断失真
            step = np.where(x[:, ch] + eps_jac <= 1.0, eps_jac, -eps_jac)
            deltas[:, ch] = step
            pert[ch::3, ch] = np.clip(x[:, ch] + step, 0.0, 1.0)

        pert_labs = eff_forward(pert).reshape(m, 3, 3)  # (M, ch, Lab)
        # J[i, lab_dim, ch] = (pert_labs[i, ch, lab_dim] - labs[i, lab_dim]) / deltas[i, ch]
        jac = np.transpose(pert_labs - labs[:, None, :], (0, 2, 1)) / deltas[:, None, :]

        # 求解 (J^T J + lam * I) du = -J^T r
        jt = np.transpose(jac, (0, 2, 1))
        jtj = jt @ jac
        jtr = np.einsum("mij,mj->mi", jt, res)
        lhs = jtj + lam[:, None, None] * eye3[None, :, :]
        try:
            du = -np.linalg.solve(lhs, jtr[..., None])[..., 0]
        except np.linalg.LinAlgError:
            du = -np.linalg.lstsq(lhs.reshape(-1, 3), jtr.reshape(-1), rcond=None)[0].reshape(m, 3)

        # 限制单步最大步长防越界震荡
        step_norm = np.linalg.norm(du, axis=1, keepdims=True)
        du = np.where(step_norm > 0.25, du * (0.25 / np.maximum(step_norm, 1e-12)), du)

        cand = x.copy()
        cand[:, :3] = np.clip(x[:, :3] + du, 0.0, 1.0)
        if tac_limit_unit is not None:
            cand = _project_box_tac(cand, tac_limit_unit, fix_k=True)

        cand_labs = eff_forward(cand)
        cand_res = cand_labs - target_lab[None, :]
        cand_err2 = np.sum(cand_res * cand_res, axis=1)

        improved = cand_err2 < err2
        x = np.where(improved[:, None], cand, x)
        labs = np.where(improved[:, None], cand_labs, labs)
        res = np.where(improved[:, None], cand_res, res)
        err2 = np.where(improved, cand_err2, err2)
        lam = np.where(improved, np.maximum(lam * 0.4, 1e-4), np.minimum(lam * 4.0, 1e4))

        if float(np.max(err2)) < 1e-4:
            break

    # 最终计算完整 3×4 雅可比 ∂Lab/∂(C,M,Y,K)（衡量每 1% 墨量漂移引起的色度灵敏度）
    pert4 = np.repeat(x, 4, axis=0)
    d4 = np.empty((m, 4), dtype=np.float64)
    for ch in range(4):
        step = np.where(x[:, ch] + eps_jac <= 1.0, eps_jac, -eps_jac)
        d4[:, ch] = step
        pert4[ch::4, ch] = np.clip(x[:, ch] + step, 0.0, 1.0)
    pert4_labs = eff_forward(pert4).reshape(m, 4, 3)
    jac4 = np.transpose(pert4_labs - labs[:, None, :], (0, 2, 1)) / d4[:, None, :]
    return x, labs, jac4


def solve_k_manifold(
    icc_bytes: bytes,
    target_lab,
    *,
    n_steps: int = 21,
    tolerance: float = 2.0,
    tac_limit: float = 400.0,
    k_max: float = 100.0,
    method: str = "cie2000",
    device_bias=None,
    flywheel_model=None,
) -> dict[str, Any]:
    """扫描目标 Lab 在 CMYK 工艺上的一维同色异谱 K-流形（K ∈ [0, k_max]）。

    返回全部采样点与可行段统计：
    - ``points``：每个 K 切片对应的 ``recipe(C/M/Y/K %)``、``tac``、``delta_e``、
      ``predicted_lab``、``feasible``（ΔE ≤ tolerance 且 TAC ≤ tac_limit）、
      ``sensitivity_per_1pct``（1% 网点整体 RMS 漂移引起的 ΔE76 灵敏度，越小越抗漂移）；
    - ``feasible_k_range``：可行黑版范围 ``[k_min_pct, k_max_pct]``；
    - ``recommended``：按 ``min_tac``、``min_sensitivity``、``min_de`` 推荐的代表配方。
    """
    n_k = int(np.clip(n_steps, 5, 51))
    k_cap = float(np.clip(k_max, 0.0, 100.0)) / 100.0
    tac_cap = float(np.clip(tac_limit, 0.0, 400.0))
    target = np.asarray(target_lab, dtype=np.float64).reshape(3)

    eff_forward = _make_effective_forward(icc_bytes, device_bias=device_bias, flywheel_model=flywheel_model)
    k_grid = np.linspace(0.0, k_cap, n_k, dtype=np.float64)
    init_cmy = _initial_cmy_seeds_per_k(eff_forward, target, k_grid)
    cmyk, labs, jac4 = _batch_lm_fixed_k(eff_forward, target, init_cmy, k_grid)
    des = delta_e_batch(labs, target, method)

    # 每 1% 墨量微扰的色度灵敏度：0.01 * ||J||_F（单位：Lab ΔE / 1% 墨量 RMS）
    sens_frob = 0.01 * np.sqrt(np.sum(jac4 * jac4, axis=(1, 2)))
    tacs = np.sum(cmyk, axis=1) * 100.0

    points: list[dict[str, Any]] = []
    feasible_pts: list[dict[str, Any]] = []
    for i in range(n_k):
        de_val = float(des[i])
        tac_val = float(tacs[i])
        ok_color = de_val <= float(tolerance)
        ok_tac = tac_val <= tac_cap + 1e-6
        item = {
            "k_pct": round(float(cmyk[i, 3] * 100.0), 1),
            "recipe": {
                "C": round(float(cmyk[i, 0] * 100.0), 1),
                "M": round(float(cmyk[i, 1] * 100.0), 1),
                "Y": round(float(cmyk[i, 2] * 100.0), 1),
                "K": round(float(cmyk[i, 3] * 100.0), 1),
            },
            "tac": round(tac_val, 1),
            "predicted_lab": [round(float(v), 2) for v in labs[i]],
            "delta_e": round(de_val, 3),
            "sensitivity_per_1pct": round(float(sens_frob[i]), 3),
            "color_ok": ok_color,
            "tac_ok": ok_tac,
            "feasible": bool(ok_color and ok_tac),
        }
        points.append(item)
        if item["feasible"]:
            feasible_pts.append(item)

    if feasible_pts:
        k_range = [feasible_pts[0]["k_pct"], feasible_pts[-1]["k_pct"]]
        rec_min_tac = min(feasible_pts, key=lambda p: (p["tac"], p["delta_e"]))
        rec_min_sens = min(feasible_pts, key=lambda p: (p["sensitivity_per_1pct"], p["delta_e"]))
        rec_min_de = min(feasible_pts, key=lambda p: p["delta_e"])
        ink_saving = round(
            max(p["tac"] for p in feasible_pts) - min(p["tac"] for p in feasible_pts), 1
        )
    else:
        k_range = None
        rec_min_tac = min(points, key=lambda p: (max(0.0, p["tac"] - tac_cap), p["delta_e"]))
        rec_min_sens = min(points, key=lambda p: p["delta_e"])
        rec_min_de = rec_min_sens
        ink_saving = 0.0

    return {
        "target_lab": [round(float(v), 2) for v in target],
        "method": method,
        "tolerance": float(tolerance),
        "tac_limit": round(tac_cap, 1),
        "k_max": round(k_cap * 100.0, 1),
        "n_steps": n_k,
        "feasible_count": len(feasible_pts),
        "feasible_k_range": k_range,
        "ink_saving_potential_pct": ink_saving,
        "recommended": {
            "min_tac": rec_min_tac,
            "min_sensitivity": rec_min_sens,
            "min_delta_e": rec_min_de,
        },
        "points": points,
    }


def _refine_fixed_k_de(
    eff_forward: Callable[[np.ndarray], np.ndarray],
    x_init: np.ndarray,
    target_lab: np.ndarray,
    *,
    method: str = "cie2000",
    tac_limit_unit: float = 4.0,
    k_max_unit: float = 1.0,
    allow_k_move: bool = False,
) -> tuple[np.ndarray, np.ndarray, float]:
    """在 TAC 单纯形约束内对初始配方执行目标色差（CIEDE2000）精搜。"""
    x = _project_box_tac(x_init, tac_limit_unit, k_max_unit=k_max_unit, fix_k=not allow_k_move)
    lab = eff_forward(x.reshape(1, 4))[0]
    de = float(delta_e(lab, target_lab, method))

    dims = 4 if allow_k_move else 3
    axes = np.array([-1.0, 0.0, 1.0], dtype=np.float64)
    grids = np.meshgrid(*([axes] * dims), indexing="ij")
    offsets = np.stack([g.ravel() for g in grids], axis=1)

    step = 0.02
    for _ in range(12):
        cand = np.repeat(x.reshape(1, 4), len(offsets), axis=0)
        cand[:, :dims] = cand[:, :dims] + step * offsets
        cand = _project_box_tac(cand, tac_limit_unit, k_max_unit=k_max_unit, fix_k=not allow_k_move)
        cand_labs = eff_forward(cand)
        des = delta_e_batch(cand_labs, target_lab, method)
        idx = int(np.argmin(des))
        if float(des[idx]) + 1e-9 < de:
            x = cand[idx].copy()
            lab = cand_labs[idx]
            de = float(des[idx])
        else:
            step *= 0.5
            if step < 1.0 / 2048.0:
                break
        if de <= 0.02:
            break
    return x, lab, de


def separate_cmyk_constrained(
    icc_bytes: bytes,
    target_lab,
    *,
    tolerance: float = 2.0,
    method: str = "cie2000",
    tac_limit: float = 300.0,
    gcr_strategy: GcrStrategy = "medium",
    k_target: float | None = None,
    k_max: float = 100.0,
    device_bias=None,
    flywheel_model=None,
) -> dict[str, Any]:
    """TAC + GCR 约束下的高精度 CMYK 分色反查（返回与 ``predict_recipe`` 兼容的超集字段）。"""
    strat = str(gcr_strategy).strip().lower()
    if strat not in SUPPORTED_GCR_STRATEGIES:
        raise ValueError(
            f"不支持的 GCR 策略: {gcr_strategy!r}（支持 {' / '.join(SUPPORTED_GCR_STRATEGIES)}）"
        )
    if strat == "custom" and k_target is None:
        raise ValueError("gcr_strategy='custom' 必须指定 k_target（0–100%）")

    tac_cap = float(np.clip(tac_limit, 0.0, 400.0))
    tac_unit = tac_cap / 100.0
    k_cap = float(np.clip(k_max, 0.0, 100.0))
    k_cap_unit = k_cap / 100.0
    target = np.asarray(target_lab, dtype=np.float64).reshape(3)

    eff_forward = _make_effective_forward(icc_bytes, device_bias=device_bias, flywheel_model=flywheel_model)

    # Step 1：沿 K 网格在 TAC 约束下求解完整同色异谱流形
    n_k = 21
    k_grid = np.linspace(0.0, k_cap_unit, n_k, dtype=np.float64)
    init_cmy = _initial_cmy_seeds_per_k(eff_forward, target, k_grid)
    cmyk, labs, jac4 = _batch_lm_fixed_k(
        eff_forward, target, init_cmy, k_grid, tac_limit_unit=tac_unit
    )
    des = delta_e_batch(labs, target, method)
    sens = 0.01 * np.sqrt(np.sum(jac4 * jac4, axis=(1, 2)))
    tacs = np.sum(cmyk, axis=1) * 100.0

    # 判定可行 K 切片（放宽至 max(tolerance, min_de + 0.25) 以覆盖域外或紧 TAC 时的近似解）
    min_de = float(np.min(des))
    de_gate = float(tolerance) if min_de <= float(tolerance) else (min_de + 0.25)
    feasible_idx = [
        i for i in range(n_k)
        if float(des[i]) <= de_gate and float(tacs[i]) <= tac_cap + 1e-4
    ]
    if not feasible_idx:
        feasible_idx = [int(np.argmin(des))]

    # Step 2：按 GCR 策略在可行流形中择优选择目标 K
    k_vals = [float(k_grid[i]) for i in feasible_idx]
    k_lo, k_hi = min(k_vals), max(k_vals)

    if strat == "none":
        chosen_i = feasible_idx[0]
    elif strat == "light":
        k_want = k_lo + 0.25 * (k_hi - k_lo)
        chosen_i = min(feasible_idx, key=lambda i: abs(float(k_grid[i]) - k_want))
    elif strat == "medium":
        k_want = k_lo + 0.50 * (k_hi - k_lo)
        chosen_i = min(feasible_idx, key=lambda i: abs(float(k_grid[i]) - k_want))
    elif strat == "heavy":
        k_want = k_lo + 0.75 * (k_hi - k_lo)
        chosen_i = min(feasible_idx, key=lambda i: abs(float(k_grid[i]) - k_want))
    elif strat == "max_k":
        chosen_i = feasible_idx[-1]
    elif strat == "min_sensitivity":
        chosen_i = min(feasible_idx, key=lambda i: (float(sens[i]), float(des[i])))
    else:  # custom
        k_want = float(np.clip(float(k_target), 0.0, k_cap)) / 100.0  # type: ignore[arg-type]
        chosen_i = min(feasible_idx, key=lambda i: abs(float(k_grid[i]) - k_want))

    # Step 3：对选定切片在精确 CIEDE2000 与 TAC 单纯形内做最终局部精搜
    x_opt, lab_opt, de_opt = _refine_fixed_k_de(
        eff_forward,
        cmyk[chosen_i],
        target,
        method=method,
        tac_limit_unit=tac_unit,
        k_max_unit=k_cap_unit,
        allow_k_move=(len(feasible_idx) == 1 and min_de > float(tolerance)),
    )

    tac_opt = float(np.sum(x_opt) * 100.0)
    tac_min_k = float(tacs[feasible_idx[0]])
    names = CHANNEL_NAMES[4]

    return {
        "target_lab": [round(float(v), 2) for v in target],
        "predicted_lab": [round(float(v), 2) for v in lab_opt],
        "recipe": {name: round(float(v) * 100.0, 1) for name, v in zip(names, x_opt)},
        "delta_e": round(de_opt, 3),
        "converged": bool(de_opt <= float(tolerance)),
        "iterations": [round(float(des[chosen_i]), 3), round(de_opt, 3)],
        "predictions": int(n_k * 343 + n_k * 36 + 324),
        "lut_points": int(n_k * 343),
        "refine_predictions": 324,
        "constraints": {
            "tac_limit": round(tac_cap, 1),
            "tac_actual": round(tac_opt, 1),
            "tac_satisfied": bool(tac_opt <= tac_cap + 0.15),
            "gcr_strategy": strat,
            "gcr_label": GCR_LABELS[strat],
            "k_max": round(k_cap, 1),
            "k_feasible_range": [round(k_lo * 100.0, 1), round(k_hi * 100.0, 1)],
            "ink_saving_vs_min_k_pct": round(max(0.0, tac_min_k - tac_opt), 1),
            "sensitivity_per_1pct": round(float(sens[chosen_i]), 3),
        },
    }
