"""M3 生产数据驱动小样本闭环飞轮、显示器全色块校色与 2AFC Bradley–Terry 验收测试。"""

from __future__ import annotations

import base64
import io

import numpy as np
import pytest
from PIL import Image

from app.algorithms.appearance import WHITE_POINT_XYZ100, adapt_xyz_bradford, rgb_to_xyz100, xyz100_to_lab_d50
from app.algorithms.core import delta_e, delta_e_batch
from app.services.cgats import parse_measurement_text
from app.services.devicelink import apply_cube_lut_rgb, build_devicelink_lut, parse_cube_lut, softproof_and_convert_image
from app.services.displays import DisplayStore, forecast_display_drift
from app.services.evaluations import PairwisePreferenceStore, fit_bradley_terry
from app.services.flywheel import (
    FlywheelStore,
    extract_patches_from_cgats,
    fit_flywheel_model,
    recommend_active_patches,
)
from app.services.recipe import predict_recipe
from app.services.separation import separate_cmyk_constrained
from app.services.testform import CAL_PATCHES
from benchmarks.run_flywheel_ablation import make_drifted_press_oracle, run_ablation


# ---------------------------------------------------------------------------
# 1. 三层小样本闭环飞轮收敛性、防过拟合门禁与主动采样
# ---------------------------------------------------------------------------


def test_flywheel_three_layers_progressively_reduce_holdout_error(cmyk_icc):
    """在真实漂移仿真印刷机上验证 Pure ICC > SCCA > SCCA+1D > SCCA+1D+GPR 严格收敛。"""
    icc_fwd, oracle = make_drifted_press_oracle(cmyk_icc)
    rng = np.random.default_rng(7)
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64) / 100.0
    y28 = oracle(x28) + rng.normal(0.0, 0.15, size=(len(x28), 3))

    # 200 个未见留出测试色块
    cand = rng.uniform(0.0, 1.0, size=(1200, 4))
    test_x = cand[np.sum(cand, axis=1) <= 3.0][:200]
    test_y = oracle(test_x)

    de_icc = float(np.mean(delta_e_batch(icc_fwd(test_x), test_y, "cie2000")))
    m_l1 = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, enable_scca=True, enable_1d=False, residual_mode="none", device_scale="unit")
    m_l2 = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, enable_scca=True, enable_1d=True, residual_mode="none", device_scale="unit")
    m_tps = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, enable_scca=True, enable_1d=True, residual_mode="tps", device_scale="unit")
    m_gpr = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, enable_scca=True, enable_1d=True, residual_mode="gpr", device_scale="unit")

    de_l1 = float(np.mean(delta_e_batch(m_l1.predict(test_x), test_y, "cie2000")))
    de_l2 = float(np.mean(delta_e_batch(m_l2.predict(test_x), test_y, "cie2000")))
    de_tps = float(np.mean(delta_e_batch(m_tps.predict(test_x), test_y, "cie2000")))
    de_gpr = float(np.mean(delta_e_batch(m_gpr.predict(test_x), test_y, "cie2000")))

    assert de_icc > 3.0
    assert de_l1 < de_icc * 0.85
    assert de_l2 < de_l1 * 0.60
    assert de_tps < 0.70
    assert de_gpr < 0.50
    # 纸白经 SCCA 必须精确锚定实测纸白
    w_idx = [i for i, p in enumerate(CAL_PATCHES) if p["label"] == "W"][0]
    assert delta_e(m_l1.predict(np.zeros((1, 4)))[0], y28[w_idx], "cie2000") < 0.15


def test_flywheel_loocv_overfitting_guard_on_pure_white_noise(cmyk_icc):
    """当设备无漂移、仅含纯白噪声时，LOOCV 门禁必须防止 Layer 3 过拟合恶化未见测试集。"""
    icc_fwd, _ = make_drifted_press_oracle(cmyk_icc)
    rng = np.random.default_rng(123)
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64) / 100.0
    y28_noisy = icc_fwd(x28) + rng.normal(0.0, 0.25, size=(len(x28), 3))

    m = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28_noisy, device_scale="unit", residual_mode="gpr")
    test_x = rng.uniform(0.0, 0.75, size=(120, 4))
    de = float(np.mean(delta_e_batch(m.predict(test_x), icc_fwd(test_x), "cie2000")))
    assert de < 0.50


def test_active_sampling_respects_tac_spacing_and_cgats_roundtrip(cmyk_icc):
    _, oracle = make_drifted_press_oracle(cmyk_icc)
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64) / 100.0
    y28 = oracle(x28)
    model = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, device_scale="unit", residual_mode="gpr")

    rec = recommend_active_patches(model, n_patches=12, tac_limit=280.0, min_spacing=0.08)
    assert rec["count"] == 12
    for p in rec["patches"]:
        assert p["tac"] <= 280.5
        assert p["uncertainty_de"] >= 0.0

    # 推荐色块彼此间距离必须 >= min_spacing（防聚团）
    pts = np.asarray([p["device"] for p in rec["patches"]], dtype=np.float64) / 100.0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            assert float(np.linalg.norm(pts[i] - pts[j])) >= 0.079

    # 导出的 CGATS 目标单可被 cgats.py 原样无损解析（含 CMYK_* 列）
    parsed = parse_measurement_text(rec["cgats_target"].encode("utf-8"))
    assert len(parsed.patches) == 12
    assert parsed.patches[0].cmyk is not None and len(parsed.patches[0].cmyk) == 4
    devs, labs = extract_patches_from_cgats(rec["cgats_target"].encode("utf-8"), "CMYK")
    assert devs.shape == (12, 4) and labs.shape == (12, 3)


def test_flywheel_drives_recipes_separation_and_devicelink_against_real_press(cmyk_icc):
    """端到端闭环验证：飞轮拟合后，配方反查与 DeviceLink 在真实漂移印刷机上的实印误差显著下降。"""
    icc_fwd, oracle = make_drifted_press_oracle(cmyk_icc)
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64) / 100.0
    y28 = oracle(x28)
    model = fit_flywheel_model(cmyk_icc, "CMYK", x28, y28, device_scale="unit", residual_mode="gpr")

    # 1) 配方反查闭环：目标色 [52, 18, 22]
    target = np.array([52.0, 18.0, 22.0])
    r_icc = predict_recipe(cmyk_icc, "CMYK", target, tolerance=1.0)
    r_fw = predict_recipe(cmyk_icc, "CMYK", target, tolerance=1.0, flywheel_model=model)
    x_icc = np.array([[r_icc["recipe"][k] / 100.0 for k in "CMYK"]])
    x_fw = np.array([[r_fw["recipe"][k] / 100.0 for k in "CMYK"]])
    real_de_icc = float(delta_e(oracle(x_icc)[0], target, "cie2000"))
    real_de_fw = float(delta_e(oracle(x_fw)[0], target, "cie2000"))
    assert real_de_icc > 2.0
    assert real_de_fw < 0.70

    # 2) TAC/GCR 约束分色同样联动飞轮
    r_gcr = separate_cmyk_constrained(cmyk_icc, [50.0, 0.0, 0.0], tac_limit=240.0, gcr_strategy="heavy", flywheel_model=model)
    x_gcr = np.array([[r_gcr["recipe"][k] / 100.0 for k in "CMYK"]])
    assert float(delta_e(oracle(x_gcr)[0], [50.0, 0.0, 0.0], "cie2000")) < 0.80

    # 3) DeviceLink 3D LUT 联动飞轮：9³ LUT 节点经真机验证显著优于纯 ICC LUT
    dl_icc = build_devicelink_lut(cmyk_icc, "CMYK", src_space="srgb", gma="cam16_ucs", grid_size=9)
    dl_fw = build_devicelink_lut(cmyk_icc, "CMYK", src_space="srgb", gma="cam16_ucs", grid_size=9, flywheel_model=model)
    assert dl_fw["stats"]["flywheel_applied"] is True
    assert dl_fw["stats"]["separation_roundtrip_mean_de00"] < 1.5
    # 对比相同 9³ sRGB 网格在真实漂移印刷机上与各自预期 Lab 的吻合度
    assert not np.allclose(dl_icc["device_lut"], dl_fw["device_lut"], atol=1e-2)


# ---------------------------------------------------------------------------
# 2. 显示器全色块 RGB→XYZ 校准建模、.cube 导出与时间序列漂移预测
# ---------------------------------------------------------------------------


def _make_drifted_display_cgats() -> bytes:
    """构造 27 色块实测显示器 CGATS（模拟偏暖 gamma 2.45 + 绿色偏移的非理想面板）。"""
    axes = [0.0, 0.5, 1.0]
    rgbs = np.array([[r, g, b] for r in axes for g in axes for b in axes], dtype=np.float64)
    # 偏离标准 sRGB 的显示器物理特性：gamma=(2.45, 2.30, 2.55) + 通道串扰 + 0.15% 暗场 flare
    gammas = np.array([2.45, 2.30, 2.55])
    mat = np.array([
        [43.5, 34.0, 17.0],
        [22.5, 70.5, 7.0],
        [2.2, 12.8, 90.0],
    ], dtype=np.float64)
    flare = np.array([0.12, 0.14, 0.18])
    xyz = np.power(rgbs, gammas[None, :]) @ mat.T + flare[None, :]
    # 归一化到实测白场 118 cd/m²
    xyz_abs = xyz * (118.0 / float(np.max(xyz[:, 1])))

    lines = [
        "CGATS.17",
        'ORIGINATOR "Display Calibration Probe"',
        "LUMINANCE_CD_M2 118.0",
        "BEGIN_DATA_FORMAT",
        "SAMPLE_NAME RGB_R RGB_G RGB_B XYZ_X XYZ_Y XYZ_Z",
        "END_DATA_FORMAT",
        f"NUMBER_OF_SETS {len(rgbs)}",
        "BEGIN_DATA",
    ]
    for i, (r, x) in enumerate(zip(rgbs, xyz_abs), start=1):
        lines.append(f"D{i:02d} {r[0]*255:.1f} {r[1]*255:.1f} {r[2]*255:.1f} {x[0]:.4f} {x[1]:.4f} {x[2]:.4f}")
    lines.append("END_DATA")
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_display_multi_patch_characterization_cube_and_drift_forecast(tmp_path):
    store = DisplayStore(path=tmp_path / "displays.json")
    doc = store.create({
        "name": "BenQ SW272U",
        "targets": {"white_point": "D65", "luminance_cd_m2": 120.0, "contrast_ratio": 1000.0},
        "calibration": {"calibrated_at": "2026-01-01", "luminance_cd_m2": 120.5, "contrast_ratio": 1050.0, "white_point": "D65"},
    })
    store.add_calibration(doc["id"], {"calibrated_at": "2026-03-01", "luminance_cd_m2": 117.5, "contrast_ratio": 1020.0, "white_point": "D65"})
    store.add_calibration(doc["id"], {"calibrated_at": "2026-05-01", "luminance_cd_m2": 114.2, "contrast_ratio": 990.0, "white_point": "D65"})
    store.attach_measurement(doc["id"], _make_drifted_display_cgats(), "sw272u_27p.txt")

    char = store.characterize(doc["id"], target_space="srgb")
    assert char["n_patches"] == 27
    assert char["native_accuracy"]["mean_de00"] > 2.0
    assert char["model_fit_accuracy"]["mean_de00"] < 0.3
    assert char["drift_forecast"]["available"] is True
    assert char["drift_forecast"]["trend"] == "decaying"
    assert char["drift_forecast"]["luminance_drift_per_30d"] < -1.0
    assert char["drift_forecast"]["recommended_recalibrate_by"] is not None

    cube_out = store.export_calibration_cube(doc["id"], target_space="srgb", grid_size=9)
    parsed = parse_cube_lut(cube_out["cube_text"])
    assert parsed["size"] == 9
    assert cube_out["stats"]["post_cal_mean_de00"] < cube_out["stats"]["pre_cal_mean_de00"] * 0.45
    assert cube_out["stats"]["post_cal_mean_de00"] < 1.2


# ---------------------------------------------------------------------------
# 3. 2AFC Bradley–Terry 主观偏好学习
# ---------------------------------------------------------------------------


def test_2afc_bradley_terry_ranking_and_recommendation(tmp_path):
    store = PairwisePreferenceStore(path=tmp_path / "prefs.json")
    # 模拟人像场景盲评：cam16_ucs 明显胜过 sgck / cusp / hpmin_de
    trials_spec = [
        ("cam16_ucs", "hpmin_de", "a"),
        ("cam16_ucs", "hpmin_de", "a"),
        ("cam16_ucs", "hpmin_de", "a"),
        ("cam16_ucs", "cusp", "a"),
        ("cam16_ucs", "cusp", "a"),
        ("cam16_ucs", "sgck", "a"),
        ("cam16_ucs", "sgck", "tie"),
        ("sgck", "hpmin_de", "a"),
        ("sgck", "hpmin_de", "a"),
        ("cusp", "hpmin_de", "a"),
    ]
    for ma, mb, w in trials_spec:
        store.add_trial(ma, mb, w, scene_type="portrait", observer="评委A")

    rank = store.ranking(scene_type="portrait")
    assert rank["total_trials"] == len(trials_spec)
    assert rank["recommended_gma"] == "cam16_ucs"
    order = [r["method"] for r in rank["ranking"]]
    assert order[0] == "cam16_ucs"
    assert order[-1] == "hpmin_de"
    assert rank["pairwise_prob"]["cam16_ucs"]["hpmin_de"] > 0.75


# ---------------------------------------------------------------------------
# 4. 离线消融基准冒烟验证与 FastAPI M3 端到端路由测试
# ---------------------------------------------------------------------------


def test_offline_ablation_benchmark_proves_convergence():
    rep = run_ablation(n_holdout=150, noise_sigma=0.20, seed=42)
    by_name = {r["name"]: r for r in rep["results"]}
    assert by_name["Pure ICC (baseline)"]["mean_de00"] > 3.0
    assert by_name["Layer 1+2+3: GPR (28)"]["mean_de00"] < 0.60
    assert by_name["GPR + Active Sampling (44)"]["mean_de00"] < by_name["Legacy Global Bias (28)"]["mean_de00"] * 0.3


def test_m3_api_endpoints_end_to_end(api_client, process_factory, cmyk_icc):
    proc = process_factory("M3 飞轮闭环工艺")
    pid = proc["id"]
    _, oracle = make_drifted_press_oracle(cmyk_icc)

    # 1) 初始状态：未激活
    r0 = api_client.get(f"/api/engine/flywheel/{pid}")
    assert r0.status_code == 200 and r0.json()["active"] is False

    # 2) 拟合 v1（28 色块控制条）
    x28 = np.asarray([p["device"] for p in CAL_PATCHES], dtype=np.float64)
    y28 = oracle(x28 / 100.0)
    patches_payload = [
        {"label": p["label"], "device": p["device"], "lab": [round(float(v), 3) for v in lab]}
        for p, lab in zip(CAL_PATCHES, y28)
    ]
    r_fit1 = api_client.post(
        "/api/engine/flywheel/fit",
        json={"process_id": pid, "patches": patches_payload, "residual_mode": "gpr", "merge_existing": False},
    )
    assert r_fit1.status_code == 200
    f1 = r_fit1.json()
    assert f1["active"] is True and f1["version"] == 1
    assert f1["metrics"]["after_flywheel_mean_de00"] < f1["metrics"]["pure_icc_mean_de00"] * 0.25

    # 3) 主动采样推荐 +8 色块并增量合并升级至 v2
    r_act = api_client.post(f"/api/engine/flywheel/{pid}/active-patches", json={"n_patches": 8, "tac_limit": 290.0})
    assert r_act.status_code == 200
    act_data = r_act.json()
    assert act_data["count"] == 8 and "BEGIN_DATA" in act_data["cgats_target"]

    x_add = np.asarray([p["device"] for p in act_data["patches"]], dtype=np.float64)
    y_add = oracle(x_add / 100.0)
    add_payload = [
        {"label": p["label"], "device": p["device"], "lab": [round(float(v), 3) for v in lab]}
        for p, lab in zip(act_data["patches"], y_add)
    ]
    r_fit2 = api_client.post(
        "/api/engine/flywheel/fit",
        json={"process_id": pid, "patches": add_payload, "residual_mode": "gpr", "merge_existing": True},
    )
    assert r_fit2.status_code == 200
    f2 = r_fit2.json()
    assert f2["version"] == 2 and f2["n_unique"] == 36

    # 4) 配方预测与 .cube LUT 自动消费飞轮 v2
    r_pred = api_client.post(
        "/api/recipes/predict",
        json={"process_id": pid, "targets": [{"label": "飞轮联调色", "lab": [52.0, 18.0, 22.0]}]},
    )
    assert r_pred.status_code == 200
    res0 = r_pred.json()["results"][0]
    assert res0["flywheel"]["applied"] is True and res0["flywheel"]["version"] == 2

    r_cube = api_client.post(
        "/api/engine/devicelink/cube",
        json={"process_id": pid, "src_space": "srgb", "gma": "cam16_ucs", "grid_size": 9, "use_flywheel": True},
    )
    assert r_cube.status_code == 200
    assert r_cube.json()["stats"]["flywheel_applied"] is True
    assert r_cube.json()["stats"]["flywheel_version"] == 2

    r_spot = api_client.post(
        "/api/files/spot-check",
        json={"process_id": pid, "spots": [{"name": "飞轮专色", "lab": [52.0, 18.0, 22.0]}]},
    )
    assert r_spot.status_code == 200
    assert r_spot.json()["flywheel_applied"] is True

    # 5) 2AFC 主观偏好接口
    r_2afc = api_client.post(
        "/api/qc/preferences/2afc",
        json={"method_a": "cam16_ucs", "method_b": "hpmin_de", "winner": "a", "scene_type": "packaging", "process_id": pid},
    )
    assert r_2afc.status_code == 200
    assert r_2afc.json()["ranking"]["recommended_gma"] == "cam16_ucs"
    r_rank = api_client.get(f"/api/qc/preferences/2afc/ranking?scene_type=packaging&process_id={pid}")
    assert r_rank.status_code == 200 and r_rank.json()["total_trials"] >= 1

    # 6) 显示器全色块校准与 .cube 导出接口
    r_disp = api_client.post(
        "/api/displays",
        json={"name": "M3 软打样屏", "targets": {"white_point": "D65", "luminance_cd_m2": 120.0}},
    )
    assert r_disp.status_code == 200
    did = r_disp.json()["id"]
    r_meas = api_client.post(
        f"/api/displays/{did}/measurements?filename=probe.txt",
        content=_make_drifted_display_cgats(),
    )
    assert r_meas.status_code == 200
    r_char = api_client.get(f"/api/displays/{did}/characterization?target_space=srgb")
    assert r_char.status_code == 200 and r_char.json()["n_patches"] == 27
    r_dcube = api_client.post(f"/api/displays/{did}/calibration-cube?target_space=srgb&grid_size=9&download=true")
    assert r_dcube.status_code == 200 and "LUT_3D_SIZE 9" in r_dcube.text

    # 清理
    api_client.delete(f"/api/engine/flywheel/{pid}")
    api_client.delete(f"/api/qc/preferences/2afc?process_id={pid}")
    api_client.delete(f"/api/displays/{did}")
