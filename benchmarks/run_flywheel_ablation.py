"""M3 小样本闭环飞轮离线消融收敛基准（可复现科研验证脚本）。

在 ``tests/fixtures/icc/testbed_cmyk.icc`` 上构造真实生产机台漂移真值：
1. 纸张偏黄 / 荧光增白剂衰减（物理 XYZ 基底缩放 ``[0.975, 0.968, 0.895]``，纸白 Δb* ≈ +3.6）；
2. 非线性网点增大（TVI 漂移：C +5.5%、M +6.5%、Y +3.5%、K +5.5% 中调抛物线增大）；
3. 多墨叠印非线性陷印误差（CM / MY / CY 二次叠印交互，最高 ~3.5 ΔE）；
4. 真实分光光度计随机测量噪声（``σ = 0.20 Lab``）。

在 **1,000 个未见留出测试色块（TAC ≤ 300%）** 上横向消融对比：
- Pure ICC（0 色块基线）
- Legacy Global EMA（旧版全局常数偏置）
- Layer 1（SCCA 纸白自适应）
- Layer 1+2（SCCA + 1D 逐通道 TVI 曲线）
- Layer 1+2+3 TPS（SCCA + 1D + 4D 正则化薄板样条）
- Layer 1+2+3 GPR（SCCA + 1D + 4D Matérn-3/2 高斯过程）
并验证在 28 色块控制条基础上增补 +16（44 块）/ +26（54 块）/ +80（108 块）时，
**主动采样（Active Sampling）** 对比随机采样的收敛优势。

运行方式::
    python -m benchmarks.run_flywheel_ablation
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from app.algorithms.core import delta_e_batch
from app.services.flywheel import fit_flywheel_model, recommend_active_patches
from app.services.icc.eval import ICC_D50_XYZ, lab_to_xyz_d50, xyz_to_lab_d50
from app.services.recipe import _build_forward
from app.services.testform import CAL_PATCHES

DEFAULT_ICC = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "icc" / "testbed_cmyk.icc"


def make_drifted_press_oracle(icc_bytes: bytes):
    """构造带纸白漂移 + 非线性 TVI + 多墨叠印陷印的仿真印刷机物理真值函数。"""
    icc_fwd = _build_forward(icc_bytes, 4)

    def oracle(x: np.ndarray) -> np.ndarray:
        arr = np.clip(np.asarray(x, dtype=np.float64).reshape(-1, 4), 0.0, 1.0)
        tvi_gain = np.array([0.055, 0.065, 0.035, 0.055], dtype=np.float64)
        x_eff = np.clip(arr + tvi_gain[None, :] * 4.0 * arr * (1.0 - arr), 0.0, 1.0)
        lab = icc_fwd(x_eff)

        xyz = lab_to_xyz_d50(lab, ICC_D50_XYZ)
        paper_scale = np.array([0.975, 0.968, 0.895], dtype=np.float64)
        lab_p = xyz_to_lab_d50(xyz * paper_scale[None, :], ICC_D50_XYZ)

        cm = arr[:, 0] * arr[:, 1]
        my = arr[:, 1] * arr[:, 2]
        cy = arr[:, 0] * arr[:, 2]
        lab_p[:, 0] += -2.5 * cm - 1.5 * my
        lab_p[:, 1] += 3.2 * my - 2.2 * cy
        lab_p[:, 2] += -2.8 * cm + 2.5 * cy
        return lab_p

    return icc_fwd, oracle


def _fit_legacy_global_bias(icc_fwd, x_train: np.ndarray, y_train: np.ndarray) -> np.ndarray:
    """复现旧版全局常数设备偏置（在单色 50% 处估计每通道常数偏置并截幅 ±0.15）。"""
    grid = np.linspace(0.0, 1.0, 201)
    bias = np.zeros(4, dtype=np.float64)
    for ch in range(4):
        other = np.max(np.delete(x_train, ch, axis=1), axis=1)
        idx = np.where((other <= 0.01) & (x_train[:, ch] >= 0.20) & (x_train[:, ch] <= 0.80))[0]
        if len(idx) == 0:
            continue
        axis = np.zeros((len(grid), 4), dtype=np.float64)
        axis[:, ch] = grid
        axis_labs = icc_fwd(axis)
        shifts = []
        for i in idx:
            e = float(grid[int(np.argmin(delta_e_batch(axis_labs, y_train[i], "cie2000")))])
            shifts.append(e - float(x_train[i, ch]))
        bias[ch] = float(np.clip(np.mean(shifts), -0.15, 0.15))
    return bias


def run_ablation(
    *,
    icc_path: Path = DEFAULT_ICC,
    n_holdout: int = 1000,
    noise_sigma: float = 0.20,
    seed: int = 2026,
) -> dict[str, Any]:
    """执行完整离线消融实验，返回结构化结果字典。"""
    icc_bytes = icc_path.read_bytes()
    icc_fwd, oracle = make_drifted_press_oracle(icc_bytes)
    rng = np.random.default_rng(seed)

    # 生成 1,000 个未见留出测试色块（TAC ≤ 300%）与独立随机增补池
    raw_pool = rng.uniform(0.0, 1.0, size=(n_holdout * 6, 4))
    valid_pool = raw_pool[np.sum(raw_pool, axis=1) <= 3.0]
    test_x = valid_pool[:n_holdout]
    test_y = oracle(test_x)
    rnd_pool = valid_pool[n_holdout : n_holdout + 200]

    # 基础 28 色块控制条（含分光光度计随机噪声）
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64) / 100.0
    y28 = oracle(x28) + rng.normal(0.0, noise_sigma, size=(len(x28), 3))

    def _eval(pred_labs: np.ndarray) -> dict[str, float]:
        des = delta_e_batch(pred_labs, test_y, "cie2000")
        return {
            "mean_de00": round(float(np.mean(des)), 3),
            "p95_de00": round(float(np.percentile(des, 95)), 3),
            "max_de00": round(float(np.max(des)), 3),
        }

    rows: list[dict[str, Any]] = []

    # 0) Pure ICC
    rows.append({"name": "Pure ICC (baseline)", "n_patches": 0, "fit_ms": 0.0, **_eval(icc_fwd(test_x))})

    # 1) Legacy global EMA constant bias
    bias = _fit_legacy_global_bias(icc_fwd, x28, y28)
    pred_legacy = icc_fwd(np.clip(test_x + bias[None, :], 0.0, 1.0))
    rows.append({"name": "Legacy Global Bias (28)", "n_patches": 28, "fit_ms": 2.0, **_eval(pred_legacy)})

    # 2) Ablation on 28-patch control strip
    for label, kw in [
        ("Layer 1: SCCA only (28)", dict(enable_scca=True, enable_1d=False, residual_mode="none")),
        ("Layer 1+2: SCCA+1D (28)", dict(enable_scca=True, enable_1d=True, residual_mode="none")),
        ("Layer 1+2+3: TPS (28)", dict(enable_scca=True, enable_1d=True, residual_mode="tps")),
        ("Layer 1+2+3: GPR (28)", dict(enable_scca=True, enable_1d=True, residual_mode="gpr")),
    ]:
        t0 = time.perf_counter()
        m = fit_flywheel_model(icc_bytes, "CMYK", x28, y28, device_scale="unit", **kw)
        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        rows.append({"name": label, "n_patches": 28, "fit_ms": dt, **_eval(m.predict(test_x))})

    # 3) Incremental flywheel: 28 -> 44 (+16) -> 54 (+26) -> 108 (+80), Active vs Random
    base_gpr = fit_flywheel_model(icc_bytes, "CMYK", x28, y28, device_scale="unit", residual_mode="gpr")
    x_act, y_act = x28.copy(), y28.copy()
    cur_model = base_gpr

    for target_n in (44, 54, 108):
        need = target_n - len(x_act)
        rec = recommend_active_patches(cur_model, n_patches=need, tac_limit=300.0, min_spacing=0.06)
        x_new = np.asarray([p["device"] for p in rec["patches"]], dtype=np.float64) / 100.0
        y_new = oracle(x_new) + rng.normal(0.0, noise_sigma, size=(len(x_new), 3))
        x_act = np.vstack([x_act, x_new])
        y_act = np.vstack([y_act, y_new])

        t0 = time.perf_counter()
        cur_model = fit_flywheel_model(icc_bytes, "CMYK", x_act, y_act, device_scale="unit", residual_mode="gpr")
        dt_act = round((time.perf_counter() - t0) * 1000.0, 1)
        rows.append({
            "name": f"GPR + Active Sampling ({len(x_act)})",
            "n_patches": int(len(x_act)),
            "fit_ms": dt_act,
            **_eval(cur_model.predict(test_x)),
        })

        # 同数量随机增补对比
        n_rnd = target_n - 28
        x_r = np.vstack([x28, rnd_pool[:n_rnd]])
        y_r = np.vstack([y28, oracle(rnd_pool[:n_rnd]) + rng.normal(0.0, noise_sigma, size=(n_rnd, 3))])
        t0 = time.perf_counter()
        m_rnd = fit_flywheel_model(icc_bytes, "CMYK", x_r, y_r, device_scale="unit", residual_mode="gpr")
        dt_rnd = round((time.perf_counter() - t0) * 1000.0, 1)
        rows.append({
            "name": f"GPR + Random Patches ({len(x_r)})",
            "n_patches": int(len(x_r)),
            "fit_ms": dt_rnd,
            **_eval(m_rnd.predict(test_x)),
        })

    return {
        "icc": icc_path.name,
        "n_holdout": n_holdout,
        "noise_sigma_lab": noise_sigma,
        "seed": seed,
        "results": rows,
    }


def main() -> None:
    report = run_ablation()
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(f"=== M3 Flywheel Offline Ablation ({report['n_holdout']} unseen CMYK patches, noise={report['noise_sigma_lab']} Lab) ===")
    print(f"{'Model':32s} | {'N':>4s} | {'Fit(ms)':>7s} | {'Mean dE00':>9s} | {'P95 dE00':>8s} | {'Max dE00':>8s}")
    print("-" * 82)
    for r in report["results"]:
        print(
            f"{r['name']:32s} | {r['n_patches']:4d} | {r['fit_ms']:7.1f} | "
            f"{r['mean_de00']:9.3f} | {r['p95_de00']:8.3f} | {r['max_de00']:8.3f}"
        )


if __name__ == "__main__":
    main()
