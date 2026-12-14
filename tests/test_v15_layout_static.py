"""V0.15 UI 布局重构静态契约：外壳结构、受限浮窗托盘、路由容器、真实像素取色与检查器去重。"""

import pytest

pytestmark = pytest.mark.api


def _text(api_client, path: str) -> str:
    response = api_client.get(path)
    assert response.status_code == 200, (path, response.status_code, response.text)
    assert response.text
    return response.text


def test_index_html_has_v15_shell_slots_and_no_legacy_flywheel_pill(api_client):
    html = _text(api_client, "/static/index.html")
    for token in (
        "wb-domain-switch",
        "wb-subnav",
        "wb-toolbar",
        "wb-statusbar",
        "wb-rail",
        "left-actions",
        "wb-float-tray",
        "btn-doctor-status",
        "工厂生产",
        "色彩实验室",
    ):
        assert token in html, token
    assert "global-flywheel-pill" not in html
    assert "btn-header-ctx" not in html
    assert "上下文" not in html


def test_float_widget_uses_tray_placeholder_persistence_and_stage_observer(api_client):
    text = _text(api_client, "/static/js/float-widget.js")
    for token in ("wb-float-tray", "dock-placeholder", "localStorage", "ResizeObserver"):
        assert token in text, token
    assert "float-pill" not in text


def test_router_passes_toolbar_and_left_actions(api_client):
    text = _text(api_client, "/static/js/router.js")
    assert "toolbar" in text
    assert "leftActions" in text
    assert "#/factory/softproof" in text
    assert "#/lab/gamut" in text


def test_bridge_view_uses_real_pixel_probe_without_hardcoded_lab(api_client):
    text = _text(api_client, "/static/js/views/factory/softproof.js")
    assert "62.0, 22.0, 20.0" not in text
    assert "updateProbeRgb" in text
    assert "formatViewingCondition" in text
    assert "canvas-probe-hud" in text


def test_separation_view_exposes_mode_switch_and_cxf_dropzone(api_client):
    text = _text(api_client, "/static/js/views/factory/separation.js")
    assert "mode" in text
    assert "sep-cxf-drop" in text


def test_lab_gma_uses_real_blind_softproof_images(api_client):
    text = _text(api_client, "/static/js/views/lab/gma.js")
    assert "afc-img-box" in text
    assert "算法已隐藏" in text
    assert "/api/engine/softproof" in text


def test_terminology_and_workspace_cache_contracts(api_client):
    term = _text(api_client, "/static/js/terminology.js")
    for token in ("DOMAIN_TABS", "formatViewingCondition", "formatGma", "formatRunPath"):
        assert token in term, token
    cache = _text(api_client, "/static/js/workspace-cache.js")
    assert "workspaceCache" in cache and "ensureSoftproofImage" in cache


def test_inspector_dedupes_display_gate_and_exposes_selection_detail(api_client):
    text = _text(api_client, "/static/js/inspector.js")
    assert "软打样显示器门禁" not in text
    assert "inspector-detail" in text


def test_inline_cmyk_splash_and_nonblocking_frontend_bootstrap(api_client):
    html = _text(api_client, "/static/index.html")
    for token in (
        'id="cw-splash"',
        "cw-reg-mark",
        "cw-reg-c",
        "cw-reg-m",
        "cw-reg-y",
        "cw-reg-k",
        "prefers-reduced-motion",
        "cw-splash-retry",
        "cw-splash-offline",
        "document.documentElement.dataset.theme",
    ):
        assert token in html, token

    state_js = _text(api_client, "/static/js/state.js")
    assert "/api/engine/viewing-conditions" not in state_js
    assert "refreshDoctor" in state_js

    main_js = _text(api_client, "/static/js/main.js")
    assert "createSplashController" in main_js
    assert "lazyView" in main_js

    # 固定端口下静态前端资源必须返回 Cache-Control: no-cache 防止 ES 模块跨版本错配
    r_js = api_client.get("/static/js/components.js")
    assert r_js.headers.get("cache-control") == "no-cache"
    r_html = api_client.get("/static/index.html")
    assert r_html.headers.get("cache-control") == "no-cache"
    r_vendor = api_client.get("/static/vendor/three/three.module.js")
    assert "max-age=" in (r_vendor.headers.get("cache-control") or "")


def test_frontend_esm_named_imports_match_exports():
    """跨文件静态校验所有 ES Module 具名导入均存在对应导出，防 node --check 漏网的链接期错误。"""
    import re
    from pathlib import Path

    js_root = Path(__file__).resolve().parents[1] / "static" / "js"
    exports_map: dict[Path, set[str]] = {}
    for path in sorted(js_root.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        names = set(
            re.findall(r"export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][\w$]*)", text)
        )
        for group in re.findall(r"export\s*\{([^}]+)\}", text):
            for item in group.split(","):
                part = item.strip()
                if part:
                    names.add(part.split(" as ")[-1].strip())
        exports_map[path.resolve()] = names

    broken: list[tuple[str, str, str]] = []
    for path in sorted(js_root.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"import\s*\{([^}]+)\}\s*from\s*['\"](\.[^'\"]+)['\"]", text):
            target = (path.parent / match.group(2)).resolve()
            avail = exports_map.get(target)
            if avail is None:
                broken.append((path.name, match.group(2), "<MISSING FILE>"))
                continue
            for item in match.group(1).split(","):
                part = item.strip()
                if not part:
                    continue
                orig = part.split(" as ")[0].strip()
                if orig not in avail:
                    broken.append((path.name, match.group(2), orig))
    assert broken == [], f"发现无效 ES Module 具名导入: {broken}"


def test_charts_and_gamut_scientific_rigor_contracts(api_client):
    """验证图表与 3D 色彩空间严谨性契约：右手等距 CIELAB、单次 Bradford、等比色度图、同量纲指标与无断链令牌。"""
    charts_js = _text(api_client, "/static/js/charts.js")
    for token in (
        "niceAxis",
        "axisDecimals",
        "drawWrappedLegend",
        "getCieHorseshoeCanvas",
        "spectrum.locus",
        "purple_line_uv",
        "D50 PCS → Bradford D65",
        "相对光谱功率（峰值归一化）",
        "相对 ICC 阶调偏移 Δφ (%)",
        "ISO 12647-2 ±4%",
        "灵敏度 ‖∂Lab/∂x‖_F (ΔE₇₆/1%)",
        "商业门禁 2.0",
        "residual_loocv_mean_de00",
    ):
        assert token in charts_js, token
    # 严禁将欧氏 Lab 雅可比灵敏度误标为 ΔE00
    assert "ΔE₀₀/1%" not in charts_js

    three_js = _text(api_client, "/static/js/gamut-three.js")
    for token in (
        "LAB_SCALE = 1 / 128",
        "-lab[2] * LAB_SCALE",
        "OrthographicCamera",
        "depthWrite: true",
        "surface_nonconvex",
        "computeVertexNormals",
        "signedVol6",
        "attribute float aLab",
        "makeArrowCone",
        "L*100",
        "+a* 红",
        "+b* 黄",
        "−b* 蓝",
        "[0, 0, -AXIS_TIP]",
        "[0, 0, AXIS_TIP]",
    ):
        assert token in three_js, token

    gamut_view_js = _text(api_client, "/static/js/gamut-view.js")
    assert "-lab[2] * LAB_SCALE" in gamut_view_js

    comp_js = _text(api_client, "/static/js/components.js")
    assert "--bg-elevated" not in comp_js
    assert "--bg-elev" in comp_js
    # 严禁在 Bradford 矩阵乘法后再次乘以 XYZ_D65 / XYZ_D50（会导致严重偏青）
    assert "XYZ_D65[i]) / XYZ_D50[i]" not in comp_js

    css = _text(api_client, "/static/css/app.css")
    assert "--indigo:" in css
    assert ".lab-gamut-grid" in css
    assert ".chart-hover-tip" in css
    assert "--lab-gamut-card-h" in css
    assert "@container cie-card" in css
    assert ".gamut-hud" in css

    gamut_js = _text(api_client, "/static/js/views/lab/gamut.js")
    for token in (
        "lab-layout-slot",
        "lab-cie-focus",
        "lab-cie-expand",
        "lab-gamut-resizer",
        "data-cie-ref",
        "computeGamutFocusView",
    ):
        assert token in gamut_js, token
    # 色度图与 3D 视口不得硬编码回退为 360px 固定高度
    assert "height:360px" not in gamut_js
    assert 'data-view-preset="' in gamut_view_js
    assert 'data-zoom-act="' in gamut_view_js
    assert "fromScreen(" in charts_js
    assert "ORTHO_HALF_W" in three_js


def test_frontend_lab_to_srgb_and_3d_handedness_math():
    """直接执行前端 components.js 的 Lab→sRGB(Bradford D50→D65) 与 3D CIELAB 右手系数学不变量校验。"""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")

    comp_path = (Path(__file__).resolve().parents[1] / "static" / "js" / "components.js").as_uri()
    script = f"""
import {{ labToHex, labToLinearRgb }} from {json.dumps(comp_path)};
const out = {{
  white: labToHex([100, 0, 0]),
  black: labToHex([0, 0, 0]),
  gray50: labToHex([50, 0, 0]),
  red: labToLinearRgb([50, 60, 0]),
  green: labToLinearRgb([50, -60, 0]),
  yellow: labToLinearRgb([85, 0, 75]),
  blue: labToLinearRgb([35, 0, -60]),
}};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert res["white"] == "#ffffff", f"D50 白点应映射为纯白 #ffffff，实得 {res['white']}"
    assert res["black"] == "#000000"
    r50 = int(res["gray50"][1:3], 16)
    g50 = int(res["gray50"][3:5], 16)
    b50 = int(res["gray50"][5:7], 16)
    assert max(r50, g50, b50) - min(r50, g50, b50) <= 1, f"中性灰 L*50 偏色: {res['gray50']}"
    assert res["red"][0] > res["red"][1] and res["red"][0] > res["red"][2]
    assert res["green"][1] > res["green"][0] and res["green"][1] > res["green"][2]
    assert res["yellow"][0] > res["yellow"][2] and res["yellow"][1] > res["yellow"][2]
    assert res["blue"][2] > res["blue"][0] and res["blue"][2] > res["blue"][1]

    # 验证 3D CIELAB 坐标映射满足严格右手定则：(+a*) × (+b*) = +L*
    def lab_pos(lab):
        s = 1.0 / 128.0
        return (lab[1] * s, (lab[0] - 50.0) * s, -lab[2] * s)

    o = lab_pos([50, 0, 0])
    ea = tuple(p - q for p, q in zip(lab_pos([50, 128, 0]), o))
    eb = tuple(p - q for p, q in zip(lab_pos([50, 0, 128]), o))
    el = tuple(p - q for p, q in zip(lab_pos([178, 0, 0]), o))
    cross = (
        ea[1] * eb[2] - ea[2] * eb[1],
        ea[2] * eb[0] - ea[0] * eb[2],
        ea[0] * eb[1] - ea[1] * eb[0],
    )
    assert cross == el == (0.0, 1.0, 0.0)


def test_flywheel_metrics_include_same_unit_loocv_de00_and_stage_p95():
    """验证飞轮拟合输出同量纲 LOOCV ΔE00 与全阶段 P95，杜绝不同单位混绘于同一纵轴。"""
    import numpy as np
    from PIL import ImageCms
    from app.services.flywheel import fit_flywheel_model

    icc_bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    rng = np.random.default_rng(7)
    # 构造带轻微单调偏色与白点漂移的 RGB 实测样本
    devs = np.vstack([
        [[1.0, 1.0, 1.0], [0.0, 0.0, 0.0]],
        [[t, 0.0, 0.0] for t in (0.25, 0.5, 0.75, 1.0)],
        [[0.0, t, 0.0] for t in (0.25, 0.5, 0.75, 1.0)],
        [[0.0, 0.0, t] for t in (0.25, 0.5, 0.75, 1.0)],
        rng.uniform(0.05, 0.95, size=(12, 3)),
    ])
    from app.services.recipe import _build_forward

    fwd = _build_forward(icc_bytes, 3)
    base_labs = fwd(devs)
    meas_labs = base_labs + np.array([1.2, 1.8, -1.5])
    meas_labs[:, 0] = np.clip(meas_labs[:, 0], 0.0, 100.0)

    model = fit_flywheel_model(icc_bytes, "RGB", devs, meas_labs, residual_mode="gpr", device_scale="unit")
    m = model.doc["metrics"]
    for key in (
        "pure_icc_p95_de00",
        "after_scca_p95_de00",
        "after_1d_p95_de00",
        "after_flywheel_p95_de00",
        "residual_loocv_mean_de00",
        "residual_loocv_rmse",
    ):
        assert m.get(key) is not None, key
        assert float(m[key]) >= 0.0, (key, m[key])
