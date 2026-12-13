"""M1 阶段 0 色彩科学核心底座专项测试。

覆盖：
1. Sharma, Wu & Dalal (2005) Table 1 全部 33 组 CIEDE2000 权威验算；
2. CIE 15 白点与原生高分辨率光谱积分（含 b* = 200*(fY-fZ) 根因回归锁、LED-B1~B5）；
3. 纯 NumPy float64 ICC 评估器（mft2 / mft1 / Matrix-TRC / Gray-TRC / 合成 v4 mAB）；
4. Kuhn 单纯形插值（3D 四面体 / 4D 五胞体）vs 多线性插值精度与灰轴一致性；
5. device_bias 根因修复锁（唯一解空间严格位移、不再被精搜抵消）；
6. 非凸 3D 色域体积（SMGBD / 设备表面网格）、CIE 1976 u'v' 覆盖率与 3D 半空间交解析锁。
"""

from __future__ import annotations

import struct

import colour
import numpy as np
import pytest

from app.algorithms.core import compute_gamut_volume, delta_e, delta_e_batch, gamut_coverage
from app.services.cgats import integrate_lab, lab_from_xyz, white_xyz
from app.services.icc.eval import (
    IccEvaluator,
    eval_device_to_lab,
    eval_lab_to_device,
    interpolate_clut,
)
from app.services.processes import (
    build_smgbd_surface,
    compute_3d_lab_overlap,
    sample_process_gamut,
)
from app.services.recipe import predict_recipe
from app.services.spectral import metamerism
from benchmarks.color_science_refs import CIE15_WHITE_POINTS, SHARMA_2005_CIEDE2000_PAIRS


# ---------------------------------------------------------------------------
# 1. Sharma (2005) CIEDE2000 33 组权威验算
# ---------------------------------------------------------------------------


def test_sharma_2005_ciede2000_all_33_pairs():
    for pair_id, lab1, lab2, expected in SHARMA_2005_CIEDE2000_PAIRS:
        got = delta_e(list(lab1), list(lab2), "cie2000")
        assert abs(got - expected) < 1e-4, (
            f"Sharma (2005) pair #{pair_id}: got={got:.6f}, expected={expected:.4f}"
        )


# ---------------------------------------------------------------------------
# 2. CIE 15 白点、CIELAB b* 精确性与现代 LED 光源积分
# ---------------------------------------------------------------------------


def test_cie15_white_points_and_lab_b_star_exactness():
    for (ill, obs), ref_xyz in CIE15_WHITE_POINTS.items():
        got = white_xyz(ill, obs)
        # 380-730nm 截断窗口下与全波段 CIE 15 白点偏差在 0.05 以内
        assert np.allclose(got, ref_xyz, atol=0.05), f"{ill}/{obs}°: got={got}, ref={ref_xyz}"

    # 锁定 b* = 200*(fY - fZ) 根因修复：强黄与强蓝必须与 colour.XYZ_to_Lab 机器精度一致
    w_d50 = np.asarray(white_xyz("D50", "2"), dtype=np.float64)
    w_xy = colour.XYZ_to_xy(w_d50 / 100.0)
    for xyz_100 in ([72.0, 81.0, 8.0], [18.0, 15.0, 62.0], [45.0, 32.0, 28.0]):
        ours = np.asarray(lab_from_xyz(xyz_100, w_d50), dtype=np.float64)
        ref = np.asarray(colour.XYZ_to_Lab(np.asarray(xyz_100) / 100.0, illuminant=w_xy), dtype=np.float64)
        assert np.allclose(ours, ref, atol=1e-10), f"Lab mismatch: ours={ours}, ref={ref}"


def test_spectral_supports_cie_led_illuminants_and_5nm_grid():
    # 5nm 高分辨率反射率曲线（含蓝紫与红端斜坡）
    spec_a = {wl: 0.15 + 0.70 * ((wl - 380) / 350.0) for wl in range(380, 731, 5)}
    spec_b = {wl: 0.20 + 0.60 * ((wl - 380) / 350.0) ** 1.3 for wl in range(380, 731, 5)}

    lab_led = integrate_lab(spec_a, "LED-B3", "2")
    assert len(lab_led) == 3 and all(np.isfinite(lab_led))
    assert lab_led[2] > 20.0  # 红高蓝低反射率必呈明显正 b*（偏黄）

    res = metamerism(spec_a, spec_b, conditions=["D50", "D65", "FL11", "LED-B3", "LED-RGB1"])
    conds = {row["condition"] for row in res["conditions"]}
    assert conds == {"D50", "D65", "FL11", "LED-B3", "LED-RGB1"}
    assert res["max_delta_e"] > 0.0


# ---------------------------------------------------------------------------
# 3. float64 ICC 评估引擎（含合成 v4 mAB/mBA 与单纯形/多线性插值对比）
# ---------------------------------------------------------------------------


def _build_synthetic_v4_mab_icc() -> bytes:
    """构造最小合法 ICC v4.3 RGB->Lab profile（含 mAB 16-bit 3x3x3 CLUT + para Type0 曲线）。"""
    # 构造 mAB tag: in=3, out=3, A-curves=identity, CLUT=3x3x3 16-bit 线性映射到 Lab, B-curves=identity
    in_ch, out_ch = 3, 3
    grid = (3, 3, 3)

    # 3 条恒等 para Type0 (gamma=1.0) 曲线：每条 16 字节（已 4 字节对齐）
    para_id = b"para" + struct.pack(">IHHi", 0, 0, 0, 0x00010000)
    curves_block = para_id * 3  # 48 bytes

    # CLUT: 16B grid + 1B prec(2=16bit) + 3B pad + 27*3 uint16
    clut_hdr = bytes(grid) + bytes(16 - len(grid)) + bytes([2, 0, 0, 0])
    clut_vals: list[int] = []
    for ir in range(3):
        for ig in range(3):
            for ib in range(3):
                r, g, b = ir / 2.0, ig / 2.0, ib / 2.0
                # 线性真值：L in [20, 90], a in [-40, 40], b in [-40, 40]
                L = 20.0 + 70.0 * (0.25 * r + 0.60 * g + 0.15 * b)
                a = -40.0 + 80.0 * r
                bb = -40.0 + 80.0 * b
                # v4 16-bit Lab 编码
                clut_vals.append(int(round(L / 100.0 * 65535.0)))
                clut_vals.append(int(round((a + 128.0) / 255.0 * 65535.0)))
                clut_vals.append(int(round((bb + 128.0) / 255.0 * 65535.0)))
    clut_block = clut_hdr + struct.pack(f">{len(clut_vals)}H", *clut_vals)
    if len(clut_block) % 4:
        clut_block += b"\x00" * (4 - len(clut_block) % 4)

    b_off = 32
    a_off = b_off + len(curves_block)
    clut_off = a_off + len(curves_block)
    mab = (
        b"mAB "
        + struct.pack(">I", 0)
        + bytes([in_ch, out_ch, 0, 0])
        + struct.pack(">5I", b_off, 0, 0, clut_off, a_off)
        + curves_block
        + curves_block
        + clut_block
    )

    wtpt = b"XYZ " + struct.pack(">I", 0) + struct.pack(">iii", 0x0000F6D6, 0x00010000, 0x0000D32D)
    text = b"Synthetic v4 mAB\x00"
    mluc = b"mluc" + struct.pack(">II", 0, 1) + struct.pack(">HHII", 0x656E, 0x5553, len(text), 24) + text
    if len(mluc) % 4:
        mluc += b"\x00" * (4 - len(mluc) % 4)

    hdr = bytearray(128)
    struct.pack_into(">I", hdr, 8, 0x04300000)
    hdr[12:16] = b"prtr"
    hdr[16:20] = b"RGB "
    hdr[20:24] = b"Lab "
    hdr[24:36] = struct.pack(">6H", 2026, 1, 1, 0, 0, 0)
    hdr[36:40] = b"acsp"
    struct.pack_into(">iii", hdr, 68, 0x0000F6D6, 0x00010000, 0x0000D32D)

    tags = [(b"desc", mluc), (b"wtpt", wtpt), (b"A2B1", mab)]
    offset = 128 + 4 + 12 * len(tags)
    table = bytearray(struct.pack(">I", len(tags)))
    payload = bytearray()
    for sig, raw in tags:
        table += sig + struct.pack(">II", offset, len(raw))
        payload += raw
        offset += len(raw)
    blob = bytes(hdr) + bytes(table) + bytes(payload)
    return struct.pack(">I", len(blob)) + blob[4:]


def test_clut_simplex_and_multilinear_exact_on_linear_field():
    """Kuhn 单纯形（3D 四面体 / 4D 五胞体）与多线性插值在线性映射上必须零误差。"""
    rng = np.random.default_rng(123)
    for d in (3, 4):
        grid = (5,) * d
        axes = np.linspace(0.0, 1.0, 5)
        mesh = np.meshgrid(*([axes] * d), indexing="ij")
        nodes = np.stack([g.ravel() for g in mesh], axis=1)
        mat = rng.normal(size=(3, d))
        bias = np.array([50.0, -5.0, 12.0])
        table = nodes @ mat.T + bias[None, :]

        q = rng.random((200, d))
        truth = q @ mat.T + bias[None, :]
        pred_s = interpolate_clut(table, grid, q, method="simplex")
        pred_m = interpolate_clut(table, grid, q, method="multilinear")
        assert np.allclose(pred_s, truth, atol=1e-12)
        assert np.allclose(pred_m, truth, atol=1e-12)


def test_icc_evaluator_v4_mab_and_roundtrips(cmyk_icc, rgb_icc, gray_icc):
    # 1) 合成 v4 mAB 16-bit CLUT 精确评估（打破 8-bit 地板）
    v4_icc = _build_synthetic_v4_mab_icc()
    ev4 = IccEvaluator(v4_icc)
    assert ev4.supports_forward
    q = np.array([[0.33, 0.67, 0.21], [0.85, 0.12, 0.91]], dtype=np.float64)
    got = ev4.device_to_lab(q, intent="relative", interpolation="simplex")
    exp_L = 20.0 + 70.0 * (0.25 * q[:, 0] + 0.60 * q[:, 1] + 0.15 * q[:, 2])
    exp_a = -40.0 + 80.0 * q[:, 0]
    exp_b = -40.0 + 80.0 * q[:, 2]
    exp = np.column_stack([exp_L, exp_a, exp_b])
    assert np.allclose(got, exp, atol=0.02)

    # 2) Matrix-TRC (ibm-t61.icc) 正逆往返 ΔE00 < 0.05
    pts_rgb = np.array([[0.2, 0.5, 0.8], [0.75, 0.35, 0.15], [0.5, 0.5, 0.5]], dtype=np.float64)
    lab_rgb = eval_device_to_lab(rgb_icc, pts_rgb)
    rgb_back = eval_lab_to_device(rgb_icc, lab_rgb)
    lab_back = eval_device_to_lab(rgb_icc, rgb_back)
    assert float(np.max(delta_e_batch(lab_rgb, lab_back, "cie2000"))) < 0.05

    # 3) Monochrome Gray-TRC 正逆往返 ΔE00 < 0.02
    pts_gray = np.array([[0.1], [0.5], [0.9]], dtype=np.float64)
    lab_g = eval_device_to_lab(gray_icc, pts_gray)
    g_back = eval_lab_to_device(gray_icc, lab_g)
    assert np.allclose(g_back, pts_gray, atol=1e-3)

    # 4) CMYK relative vs absolute 纸白偏移校验（绝对比色 L* 低于相对比色 100）
    white_rel = eval_device_to_lab(cmyk_icc, np.array([0.0, 0.0, 0.0, 0.0]), intent="relative")
    white_abs = eval_device_to_lab(cmyk_icc, np.array([0.0, 0.0, 0.0, 0.0]), intent="absolute")
    assert abs(white_rel[0] - 100.0) < 0.1
    assert white_abs[0] < 98.0  # 含纸张反射吸收


def test_device_bias_exact_shift_not_undone_by_optimizer(rgb_icc):
    """锁定根因修复：在唯一解空间（RGB）中，device_bias 必须严格平移输出设备值。"""
    target = [50.0, 20.0, 5.0]
    r0 = predict_recipe(rgb_icc, "RGB", target)
    rb = predict_recipe(rgb_icc, "RGB", target, device_bias=[-0.05, 0.03, -0.02])
    assert rb["recipe"]["R"] == pytest.approx(r0["recipe"]["R"] - 5.0, abs=0.2)
    assert rb["recipe"]["G"] == pytest.approx(r0["recipe"]["G"] + 3.0, abs=0.2)
    assert rb["recipe"]["B"] == pytest.approx(r0["recipe"]["B"] - 2.0, abs=0.2)
    assert rb["delta_e"] < 0.2


# ---------------------------------------------------------------------------
# 4. 非凸 3D 色域（SMGBD / 设备表面网格）与 CIE 1976 u'v'
# ---------------------------------------------------------------------------


def test_process_gamut_nonconvex_smgbd_and_uv_prime(process_factory, cmyk_icc, rgb_icc):
    p_cmyk = process_factory("M1非凸CMYK", icc=cmyk_icc)
    p_rgb = process_factory("M1非凸RGB", icc=rgb_icc)

    g_cmyk = sample_process_gamut(p_cmyk, levels=5)
    assert g_cmyk["precision"] == "float64"
    assert g_cmyk["surface_nonconvex"]["method"] == "smgbd"
    assert 0 < g_cmyk["volume_lab_nonconvex"] < g_cmyk["volume_lab_hull"]
    assert g_cmyk["convex_overestimate_ratio"] > 0.05
    assert g_cmyk["volume"] == g_cmyk["volume_lab_nonconvex"]
    assert len(g_cmyk["uv_points"]) == len(g_cmyk["xy_points"])
    assert 0.0 < g_cmyk["coverages_uv"]["srgb"] < g_cmyk["coverages"]["srgb"]

    g_rgb = sample_process_gamut(p_rgb, levels=5)
    assert g_rgb["precision"] == "float64"
    assert g_rgb["surface_nonconvex"]["method"] == "device_cube"
    assert 0 < g_rgb["volume_lab_nonconvex"] <= g_rgb["volume_lab_hull"]

    # SMGBD 在已知球体上的体积精度自检（半径 R=40 的球体积 4/3 π R³ ≈ 268,083）
    rng = np.random.default_rng(99)
    dirs = rng.normal(size=(4000, 3))
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
    sphere_pts = dirs * 40.0 + np.array([50.0, 0.0, 0.0])
    smgbd_sphere = build_smgbd_surface(sphere_pts, n_alpha=24, n_theta=16)
    assert smgbd_sphere is not None
    expected_sphere_vol = (4.0 / 3.0) * np.pi * (40.0 ** 3)
    assert abs(smgbd_sphere["volume_lab"] - expected_sphere_vol) / expected_sphere_vol < 0.05


def test_3d_lab_overlap_analytic_cube_lock():
    """[0,1]³ 与 [0.5,1.5]³ 半空间交精确体积恒为 0.125。"""
    def _cube(origin, side=1.0):
        ox, oy, oz = origin
        return np.asarray(
            [[ox + dx * side, oy + dy * side, oz + dz * side]
             for dx in (0.0, 1.0) for dy in (0.0, 1.0) for dz in (0.0, 1.0)],
            dtype=np.float64,
        )

    res = compute_3d_lab_overlap(_cube((0, 0, 0)), _cube((0.5, 0.5, 0.5)))
    assert abs(res["volume_a"] - 1.0) < 1e-4
    assert abs(res["intersection_volume"] - 0.125) < 1e-4
    assert abs(res["inter_over_a"] - 0.125) < 1e-4


def test_standard_rgb_gamut_volumes_match_textbook():
    assert 790_000 < compute_gamut_volume("srgb") < 860_000
    assert compute_gamut_volume("rec2020") > compute_gamut_volume("dci-p3") > compute_gamut_volume("srgb")
    assert gamut_coverage("rec2020", "srgb") > 99.0
