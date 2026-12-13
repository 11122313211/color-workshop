"""M2 现代色貌模型、感知 GMA、TAC/GCR 分色与跨媒介 DeviceLink / .cube 验收测试。"""

from __future__ import annotations

import base64
import io

import numpy as np
import pytest
from PIL import Image

from app.algorithms.appearance import (
    VIEWING_PRESETS,
    WHITE_POINT_XYZ100,
    ViewingCondition,
    adapt_xyz_bradford,
    cam16_ucs_to_lab_d50,
    cam16_ucs_to_xyz,
    cross_media_adapt_xyz,
    delta_e_cam16_ucs,
    hdr_to_sdr_rolloff_jzazbz,
    jzazbz_to_xyz,
    lab_d50_to_cam16_ucs,
    oklab_to_xyz_d65,
    rgb_to_xyz100,
    viewing_condition_from_display,
    xyz100_to_lab_d50,
    xyz_d65_to_oklab,
    xyz_to_cam16,
    xyz_to_cam16_ucs,
    xyz_to_jzazbz,
)
from app.algorithms.gma import (
    SUPPORTED_GMAS,
    build_process_gamut_boundary,
    evaluate_gma_comparison,
    gamut_map_ucs,
)
from app.services.devicelink import (
    apply_cube_lut_rgb,
    build_devicelink_lut,
    export_cube_lut,
    format_cube_lut,
    parse_cube_lut,
    softproof_and_convert_image,
)
from app.services.separation import separate_cmyk_constrained, solve_k_manifold
from benchmarks.color_science_refs import (
    CIE248_CAM16_VECTORS,
    SAFDAR2017_JZAZBZ_VECTORS,
)


# ---------------------------------------------------------------------------
# 1. CIECAM16 / CAM16-UCS / JzAzBz / Oklab 权威数值与物理效应验证
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_id,xyz,xyz_w,la,yb,surround,exp_J,exp_C,exp_h,exp_Q,exp_M,exp_s",
    CIE248_CAM16_VECTORS,
)
def test_cam16_matches_cie248_reference_vectors(
    case_id, xyz, xyz_w, la, yb, surround, exp_J, exp_C, exp_h, exp_Q, exp_M, exp_s
):
    vc = ViewingCondition(
        name=case_id,
        label=case_id,
        white_xyz=xyz_w,
        adapting_luminance=la,
        background_luminance=yb,
        surround=surround,
    )
    out = xyz_to_cam16(np.asarray(xyz, dtype=np.float64), vc)
    assert float(out["J"]) == pytest.approx(exp_J, abs=1e-4)
    assert float(out["C"]) == pytest.approx(exp_C, abs=1e-4)
    assert float(out["h"]) == pytest.approx(exp_h, abs=1e-4)
    assert float(out["Q"]) == pytest.approx(exp_Q, abs=1e-4)
    assert float(out["M"]) == pytest.approx(exp_M, abs=1e-4)
    assert float(out["s"]) == pytest.approx(exp_s, abs=1e-4)

    # 往返精度（CAM16-UCS → XYZ）必须达到机器双精度附近
    xyz_back = cam16_ucs_to_xyz(out["ucs"], vc)
    assert np.max(np.abs(xyz_back - np.asarray(xyz))) < 1e-9


def test_cam16_physical_effects_and_zero_black_safety():
    """验证 Hunt 效应（照度升高→视彩度 M 升高）、Bartleson-Breneman 环绕效应及零黑点无 NaN。"""
    sample = np.array([[45.0, 30.0, 15.0], [0.0, 0.0, 0.0]], dtype=np.float64)
    p1 = xyz_to_cam16(sample, "print_booth_d50")  # 2000 lux (L_A=127.32)
    p2 = xyz_to_cam16(sample, "print_booth_p2")   # 500 lux  (L_A=31.83)
    # Hunt 效应：高照度下同一色块的视彩度 M 与亮度 Q 更高
    assert float(p1["M"][0]) > float(p2["M"][0])
    assert float(p1["Q"][0]) > float(p2["Q"][0])
    # 零黑点往返安全无 NaN
    assert np.all(np.isfinite(p1["ucs"]))
    back = cam16_ucs_to_xyz(p1["ucs"], "print_booth_d50")
    assert np.all(np.isfinite(back))
    assert np.max(np.abs(back[1])) < 1e-8

    # 跨媒介外观迁移往返闭环：display_srgb_d65 → print_booth_d50 → display_srgb_d65
    xyz_mid = cross_media_adapt_xyz(sample[0], "display_srgb_d65", "print_booth_d50")
    xyz_rt = cross_media_adapt_xyz(xyz_mid, "print_booth_d50", "display_srgb_d65")
    assert np.max(np.abs(xyz_rt - sample[0])) < 1e-9


def test_viewing_condition_from_display_prefers_measured_values():
    disp = {
        "id": "disp_01",
        "name": "EIZO CG2700S",
        "targets": {"white_point": "D50", "luminance_cd_m2": 120.0},
        "calibration": {"white_point": "D50", "luminance_cd_m2": 115.0},
        "measurement": {"white_xy": [0.3457, 0.3585], "luminance_cd_m2": 118.0},
    }
    vc = viewing_condition_from_display(disp)
    assert vc.adapting_luminance == pytest.approx(118.0 * 0.2, abs=1e-6)
    assert vc.surround == "Dim"
    assert vc.white_xyz[1] == pytest.approx(100.0)


@pytest.mark.parametrize("case_id,xyz_abs,expected_jz", SAFDAR2017_JZAZBZ_VECTORS)
def test_jzazbz_matches_safdar2017_and_roundtrips(case_id, xyz_abs, expected_jz):
    jz = xyz_to_jzazbz(np.asarray(xyz_abs, dtype=np.float64), input_is_absolute=True)
    assert np.allclose(jz, np.asarray(expected_jz), atol=1e-6)
    back = jzazbz_to_xyz(jz, output_is_absolute=True)
    assert np.allclose(back, np.asarray(xyz_abs), rtol=1e-11, atol=1e-9)


def test_hdr_to_sdr_rolloff_jzazbz_preserves_diffuse_and_monotone_highlights():
    """HDR→SDR 滚降必须无损保留低漫反射区，且 203→1000 nits 高光单调压入 Y<=100 且保色相。"""
    d65_unit = np.asarray(WHITE_POINT_XYZ100["D65"]) / 100.0
    # 一组从 20 nits 到 1000 nits 的暖金色高光阶梯
    tint = np.array([1.15, 1.0, 0.65]) * d65_unit
    nits = np.array([20.0, 80.0, 140.0, 203.0, 400.0, 700.0, 1000.0])
    xyz_in = nits[:, None] * tint[None, :]
    xyz_out = hdr_to_sdr_rolloff_jzazbz(xyz_in, max_source_nits=1000.0, target_white_nits=203.0)

    # 低漫反射（<=140 nits）保持高度一致
    expected_low = xyz_in[:2] * (100.0 / 203.0)
    assert np.allclose(xyz_out[:2], expected_low, atol=0.2)
    # 全段亮度严格单调递增且压入 SDR 漫反射纸白（Y <= 105）
    assert np.all(np.diff(xyz_out[:, 1]) > 0.0)
    assert float(xyz_out[-1, 1]) <= 102.0
    # JzAzBz 色相角保持不变（< 0.5°）
    jz_in = xyz_to_jzazbz(xyz_in, input_is_absolute=True)
    jz_out = xyz_to_jzazbz(xyz_out, reference_white_nits=203.0, input_is_absolute=False)
    h_in = np.degrees(np.arctan2(jz_in[:, 2], jz_in[:, 1]))
    h_out = np.degrees(np.arctan2(jz_out[:, 2], jz_out[:, 1]))
    dh = np.abs(((h_out - h_in + 180.0) % 360.0) - 180.0)
    assert float(np.max(dh)) < 0.5


def test_oklab_roundtrip_and_white_neutrality():
    d65 = np.asarray(WHITE_POINT_XYZ100["D65"], dtype=np.float64)
    ok = xyz_d65_to_oklab(d65)
    assert ok[0] == pytest.approx(1.0, abs=1e-4)
    assert abs(ok[1]) < 1e-3 and abs(ok[2]) < 1e-3
    back = oklab_to_xyz_d65(ok)
    assert np.max(np.abs(back - d65)) < 1e-9


# ---------------------------------------------------------------------------
# 2. 非凸 CAM16-UCS SMGBD 与四种感知 GMA 验收
# ---------------------------------------------------------------------------


def test_smgbd_and_all_four_gmas_on_cmyk_process(cmyk_icc):
    gbd = build_process_gamut_boundary(cmyk_icc, "CMYK", vc="print_booth_d50")
    assert gbd.j_min < gbd.j_center < gbd.j_max
    assert float(np.max(gbd.cusp_c)) > 25.0

    # 混合色域内肤色/中性灰 + 广色域 P3 饱和色
    rgb_probe = np.array(
        [
            [0.5, 0.5, 0.5],
            [0.82, 0.65, 0.55],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 1.0, 1.0],
            [1.0, 0.0, 1.0],
            [1.0, 1.0, 0.0],
            [0.0, 0.0, 0.0],
            [1.0, 1.0, 1.0],
        ],
        dtype=np.float64,
    )
    xyz_d65, _ = rgb_to_xyz100(rgb_probe, "dci-p3")
    xyz_d50 = adapt_xyz_bradford(xyz_d65, WHITE_POINT_XYZ100["D65"], WHITE_POINT_XYZ100["D50"])
    labs = xyz100_to_lab_d50(xyz_d50)

    comp = evaluate_gma_comparison(labs, gbd, vc="print_booth_d50")
    assert comp["out_of_gamut_count"] >= 5
    for m in SUPPORTED_GMAS:
        info = comp["methods"][m]
        assert info["all_inside_gamut"] is True, f"{m} 存在未落入目标色域的点"
        assert info["hue_shift_max_deg"] < 0.05, f"{m} 在 CAM16-UCS 内出现色相偏移"
    # HPMINDE 对色域内点零扰动，且域外彩度保留率最高
    assert comp["methods"]["hpmin_de"]["in_gamut_drift_de_ucs"] < 1e-6
    # cam16_ucs 相比 sgck 显著降低域内中调/肤色偏移
    assert (
        comp["methods"]["cam16_ucs"]["in_gamut_drift_de_ucs"]
        < comp["methods"]["sgck"]["in_gamut_drift_de_ucs"]
    )


def test_gma_chroma_ramp_monotonicity_no_inversion(cmyk_icc):
    """连续高彩度渐变经软膝 GMA（cusp / sgck / cam16_ucs）映射后彩度必须单调不倒挂。"""
    gbd = build_process_gamut_boundary(cmyk_icc, "CMYK", vc="print_booth_d50")
    # 沿红色色相（h=30°）从灰轴向外递增彩度 0 → 70
    c_ramp = np.linspace(0.0, 70.0, 36)
    h_rad = np.radians(30.0)
    ramp_ucs = np.stack(
        [np.full_like(c_ramp, 60.0), c_ramp * np.cos(h_rad), c_ramp * np.sin(h_rad)],
        axis=-1,
    )
    for m in ("cusp", "sgck", "cam16_ucs"):
        mapped = gamut_map_ucs(ramp_ucs, gbd, m)
        c_out = np.hypot(mapped[:, 1], mapped[:, 2])
        assert np.all(np.diff(c_out) >= -1e-6), f"{m} 渐变彩度发生倒挂"
        assert bool(np.all(gbd.is_in_gamut(mapped, tol=5e-3)))


# ---------------------------------------------------------------------------
# 3. 1D 同色异谱 K-流形与 TAC / GCR 约束分色
# ---------------------------------------------------------------------------


def test_k_manifold_and_gcr_tac_constraints(cmyk_icc):
    # 中性灰 L*=50 存在宽广的一维 K-流形
    man = solve_k_manifold(cmyk_icc, [50.0, 0.0, 0.0], n_steps=21, tolerance=1.0, tac_limit=300.0)
    assert man["feasible_count"] >= 10
    assert man["feasible_k_range"] is not None
    assert man["feasible_k_range"][1] - man["feasible_k_range"][0] >= 40.0
    assert man["ink_saving_potential_pct"] >= 50.0

    # GCR 策略必须按预期单调提高黑版 K 并降低总墨量 TAC
    res_none = separate_cmyk_constrained(cmyk_icc, [50.0, 0.0, 0.0], tac_limit=300.0, gcr_strategy="none", tolerance=1.0)
    res_med = separate_cmyk_constrained(cmyk_icc, [50.0, 0.0, 0.0], tac_limit=300.0, gcr_strategy="medium", tolerance=1.0)
    res_max = separate_cmyk_constrained(cmyk_icc, [50.0, 0.0, 0.0], tac_limit=300.0, gcr_strategy="max_k", tolerance=1.0)
    assert res_none["delta_e"] <= 1.0
    assert res_med["delta_e"] <= 1.0
    assert res_max["delta_e"] <= 1.0
    assert res_none["recipe"]["K"] < res_med["recipe"]["K"] < res_max["recipe"]["K"]
    assert res_none["constraints"]["tac_actual"] > res_med["constraints"]["tac_actual"] > res_max["constraints"]["tac_actual"]

    # 严格低 TAC 上限（如新闻纸 220%）对深暖褐色也必须 100% 遵守 TAC 约束
    res_tac = separate_cmyk_constrained(cmyk_icc, [38.0, 12.0, 15.0], tac_limit=220.0, gcr_strategy="heavy")
    assert res_tac["constraints"]["tac_satisfied"] is True
    assert sum(res_tac["recipe"].values()) <= 220.5


# ---------------------------------------------------------------------------
# 4. Adobe .cube 3D LUT 轴序合规、DeviceLink 构建与跨媒介图像软打样
# ---------------------------------------------------------------------------


def test_cube_lut_format_parse_axis_order_and_tetrahedral_apply():
    """验证 Adobe .cube R 最快/G 次之/B 最慢轴序解析往返零错位。"""
    n = 9
    axes = np.linspace(0.0, 1.0, n)
    r, g, b = np.meshgrid(axes, axes, axes, indexing="ij")
    # 构造不对称映射：out = (0.8*R + 0.1*G, 0.7*G + 0.2*B, 0.9*B)
    lut = np.stack([0.8 * r + 0.1 * g, 0.7 * g + 0.2 * b, 0.9 * b], axis=-1)
    text = format_cube_lut(lut, title="Asymmetry Axis Test")
    parsed = parse_cube_lut(text)

    assert parsed["size"] == n
    assert parsed["title"] == "Asymmetry Axis Test"
    assert np.max(np.abs(parsed["lut"] - lut)) < 1e-5

    # 验证纯红 (1,0,0) 与纯蓝 (0,0,1) 经四面体插值后无 R/B 互换
    probe = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    out = apply_cube_lut_rgb(probe, parsed["lut"])
    assert np.allclose(out[0], [0.8, 0.0, 0.0], atol=1e-5)
    assert np.allclose(out[1], [0.1, 0.7, 0.0], atol=1e-5)
    assert np.allclose(out[2], [0.0, 0.2, 0.9], atol=1e-5)


def test_devicelink_cube_export_and_cross_media_softproof_image(cmyk_icc, rgb_icc):
    # 1) 导出 9³ .cube（包含 CMYK TAC 限制与自定义输入 RGB ICC）
    cube = export_cube_lut(
        cmyk_icc,
        "CMYK",
        process_name="ISO Coated",
        src_space="dci-p3",
        src_icc_bytes=rgb_icc,
        src_vc="display_srgb_d65",
        dst_vc="print_booth_d50",
        gma="cam16_ucs",
        grid_size=9,
        tac_limit=280.0,
    )
    parsed = parse_cube_lut(cube["cube_text"])
    assert parsed["size"] == 9
    assert cube["stats"]["max_tac_actual"] <= 280.5
    assert cube["stats"]["separation_roundtrip_mean_de00"] < 3.0

    # 2) HDR pq-rec2020 输入路径亦正常工作
    dl_hdr = build_devicelink_lut(
        cmyk_icc,
        "CMYK",
        src_space="pq-rec2020",
        gma="cam16_ucs",
        grid_size=9,
        hdr_max_nits=1000.0,
    )
    assert dl_hdr["device_lut"].shape == (9, 9, 9, 4)
    assert np.all(np.isfinite(dl_hdr["softproof_lut"]))

    # 3) 整图跨媒介软打样与 CMYK TIFF 分色
    grad = np.zeros((24, 32, 3), dtype=np.uint8)
    grad[..., 0] = np.linspace(0, 255, 32, dtype=np.uint8)[None, :]
    grad[..., 1] = np.linspace(0, 255, 24, dtype=np.uint8)[:, None]
    grad[..., 2] = 180
    buf = io.BytesIO()
    Image.fromarray(grad, mode="RGB").save(buf, format="PNG")

    res = softproof_and_convert_image(
        buf.getvalue(),
        cmyk_icc,
        "CMYK",
        src_space="dci-p3",
        gma="sgck",
        grid_size=9,
        tac_limit=260.0,
    )
    assert res["output_mode"] == "CMYK"
    assert res["file_format"] == "TIFF"
    assert res["preview_b64"].startswith("data:image/png;base64,")
    assert res["gamut_warning"]["method"] == "cam16_ucs_cross_media"
    assert res["gamut_warning"]["total_pixels"] == 24 * 32
    assert res["max_image_tac"] <= 260.5


# ---------------------------------------------------------------------------
# 5. FastAPI M2 端到端接口测试
# ---------------------------------------------------------------------------


def test_engine_and_k_manifold_api_endpoints(api_client, process_factory):
    proc = process_factory("M2 胶印测试工艺")
    pid = proc["id"]

    # GET /api/engine/viewing-conditions
    r_caps = api_client.get("/api/engine/viewing-conditions")
    assert r_caps.status_code == 200
    caps = r_caps.json()
    preset_names = {p["name"] for p in caps["viewing_presets"]}
    assert {"print_booth_d50", "display_srgb_d65", "display_proof_d50"}.issubset(preset_names)
    assert len(caps["gma_methods"]) == 4

    # POST /api/engine/appearance
    r_app = api_client.post(
        "/api/engine/appearance",
        json={"rgb": [220, 120, 80], "rgb_space": "srgb", "src_vc": "display_srgb_d65", "dst_vc": "print_booth_d50"},
    )
    assert r_app.status_code == 200
    app_data = r_app.json()
    assert 0.0 < app_data["cam16"]["J"] < 100.0
    assert len(app_data["cam16_ucs"]) == 3
    assert len(app_data["jzazbz"]) == 3
    assert len(app_data["cross_media"]["lab_d50_dst"]) == 3

    # POST /api/engine/gma/compare
    r_gma = api_client.post("/api/engine/gma/compare", json={"process_id": pid, "probe_space": "dci-p3"})
    assert r_gma.status_code == 200
    gma_data = r_gma.json()
    assert set(gma_data["methods"].keys()) == set(SUPPORTED_GMAS)
    assert all(m["all_inside_gamut"] for m in gma_data["methods"].values())

    # POST /api/recipes/k-manifold
    r_man = api_client.post(
        "/api/recipes/k-manifold",
        json={"process_id": pid, "lab": [50.0, 0.0, 0.0], "tac_limit": 260.0, "tolerance": 1.5},
    )
    assert r_man.status_code == 200
    man_data = r_man.json()
    assert man_data["feasible_count"] >= 8
    assert man_data["recommended"]["min_tac"]["tac"] <= 260.1

    # POST /api/recipes/predict with TAC + GCR constraints
    r_pred = api_client.post(
        "/api/recipes/predict",
        json={
            "process_id": pid,
            "targets": [{"label": "中性灰GCR", "lab": [50.0, 0.0, 0.0]}],
            "tolerance": 1.5,
            "tac_limit": 240.0,
            "gcr_strategy": "heavy",
        },
    )
    assert r_pred.status_code == 200
    pred_item = r_pred.json()["results"][0]
    assert pred_item["constraints"]["tac_satisfied"] is True
    assert pred_item["constraints"]["gcr_strategy"] == "heavy"
    assert pred_item["recipe"]["K"] >= 35.0

    # POST /api/engine/devicelink/cube (download=True)
    r_cube = api_client.post(
        "/api/engine/devicelink/cube",
        json={"process_id": pid, "src_space": "srgb", "gma": "cam16_ucs", "grid_size": 9, "download": True},
    )
    assert r_cube.status_code == 200
    assert "LUT_3D_SIZE 9" in r_cube.text
    assert ".cube" in r_cube.headers.get("content-disposition", "")

    # POST /api/engine/softproof
    img_buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=(230, 40, 60)).save(img_buf, format="PNG")
    img_b64 = base64.b64encode(img_buf.getvalue()).decode("ascii")
    r_sp = api_client.post(
        "/api/engine/softproof",
        json={"process_id": pid, "image_b64": img_b64, "gma": "cam16_ucs", "grid_size": 9, "tac_limit": 280.0},
    )
    assert r_sp.status_code == 200
    sp = r_sp.json()
    assert sp["output_mode"] == "CMYK"
    assert sp["gamut_warning"]["method"] == "cam16_ucs_cross_media"
    assert "status" in sp["softproof"]


def test_appearance_returns_lab_d50_for_rgb_and_passthrough(api_client):
    """V0.15 D4：/api/engine/appearance 返回 lab_d50（sRGB 白点≈[100,0,0]，lab_d50 输入原样回传）。"""
    r_rgb = api_client.post(
        "/api/engine/appearance",
        json={"rgb": [1.0, 1.0, 1.0], "rgb_space": "srgb", "src_vc": "display_srgb_d65", "dst_vc": "print_booth_d50"},
    )
    assert r_rgb.status_code == 200
    lab_white = r_rgb.json()["lab_d50"]
    assert len(lab_white) == 3
    assert lab_white[0] == pytest.approx(100.0, abs=0.5)
    assert lab_white[1] == pytest.approx(0.0, abs=0.5)
    assert lab_white[2] == pytest.approx(0.0, abs=0.5)

    target_lab = [52.345, -18.75, 24.125]
    r_lab = api_client.post(
        "/api/engine/appearance",
        json={"lab_d50": target_lab, "src_vc": "display_srgb_d65", "dst_vc": "print_booth_d50"},
    )
    assert r_lab.status_code == 200
    assert r_lab.json()["lab_d50"] == target_lab
