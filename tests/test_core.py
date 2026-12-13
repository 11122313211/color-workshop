"""色彩核心算法单元测试。

运行: python -m pytest tests/test_core.py -v
"""

import io

from PIL import Image

from app.algorithms import (
    compute_gamut_volume,
    convert_color,
    create_srgb_profile,
    delta_e,
    delta_e_from_rgb,
    gamut_coverage,
    gamut_map_color,
    profile_to_profile,
    xy_to_uv_prime,
    xyz_to_uv_prime,
)


def test_convert_color():
    """色彩空间转换。"""
    lab = convert_color([128, 100, 60], "srgb", "lab")
    assert len(lab) == 3
    assert 0 < lab[0] < 100

    p3 = convert_color([255, 0, 0], "srgb", "dci-p3")
    assert len(p3) == 3
    assert p3[0] > 0

    adobe = convert_color([0.5, 0.3, 0.2], "srgb", "adobe-rgb")
    assert len(adobe) == 3


def test_delta_e():
    """色差计算。"""
    assert delta_e([50, 20, 30], [50, 20, 30]) == 0.0

    de = delta_e([50, 20, 30], [52, 22, 31])
    assert de > 0

    de2000 = delta_e([50, 20, 30], [52, 22, 31], "cie2000")
    de1976 = delta_e([50, 20, 30], [52, 22, 31], "cie1976")
    assert de2000 > 0 and de1976 > 0

    de_rgb = delta_e_from_rgb([255, 0, 0], [250, 5, 5])
    assert de_rgb > 0


def test_gamut_nonconvex_and_uv_prime():
    """精确非凸 3D 色域体积、覆盖率与 CIE 1976 u'v'。"""
    vol_srgb = compute_gamut_volume("srgb")
    vol_p3 = compute_gamut_volume("dci-p3")
    vol_2020 = compute_gamut_volume("rec2020")
    # 教科书 sRGB CIELAB 精确体积约 820,000 Lab³
    assert 790_000 < vol_srgb < 860_000
    assert vol_2020 > vol_p3 > vol_srgb

    assert gamut_coverage("srgb", "srgb") == 100.0
    assert gamut_coverage("dci-p3", "srgb") > 95.0
    assert gamut_coverage("srgb", "rec2020") < 55.0

    # D65 白点 CIE 1976 (u', v') 理论值 ≈ (0.1978, 0.4683)
    uv_xy = xy_to_uv_prime([0.3127, 0.3290])
    assert abs(uv_xy[0] - 0.1978) < 0.001
    assert abs(uv_xy[1] - 0.4683) < 0.001

    uv_xyz = xyz_to_uv_prime([0.95047, 1.0, 1.08883])
    assert abs(uv_xyz[0] - 0.1978) < 0.001
    assert abs(uv_xyz[1] - 0.4683) < 0.001

    outside = gamut_map_color([80, 90, -70], "srgb")
    assert len(outside) == 3
    inside = gamut_map_color([50, 20, 30], "srgb")
    assert len(inside) == 3


def test_profile():
    """ICC profile 生成与转换。"""
    prof = create_srgb_profile()
    assert prof is not None

    img = Image.new("RGB", (4, 4), (200, 150, 100))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    converted = profile_to_profile(buf.getvalue(), "srgb", "dci-p3")
    assert len(converted) > 0
