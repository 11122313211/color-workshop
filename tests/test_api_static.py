"""API 层测试：静态资源与应用外壳（吸收 e2e_http 第 0 步）。"""

import pytest

from app.version import __version__


@pytest.mark.api
def test_health(api_client):
    r = api_client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data.get("status") == "ok"
    assert data.get("version") == __version__
    print("[PASS] /api/health")


@pytest.mark.api
def test_root_redirects_to_frontend(api_client):
    r = api_client.get("/", follow_redirects=False)
    assert r.status_code in (301, 302, 307, 308)
    assert "/static/index.html" in r.headers["location"]
    print("[PASS] / 重定向到前端")


@pytest.mark.api
def test_static_shell_and_assets(api_client):
    shell = api_client.get("/static/index.html")
    assert shell.status_code == 200
    assert "工厂生产" in shell.text and "色彩实验室" in shell.text
    for path in (
        "/static/css/app.css",
        "/static/js/main.js",
        "/static/js/router.js",
        "/static/js/state.js",
        "/static/js/terminology.js",
        "/static/js/workspace-cache.js",
        "/static/js/inspector.js",
        "/static/js/float-widget.js",
        "/static/js/charts.js",
    ):
        r = api_client.get(path)
        assert r.status_code == 200, path
        assert r.content, path
    css = api_client.get("/static/css/app.css")
    assert "@media print" in css.text

    sp_js = api_client.get("/static/js/views/factory/softproof.js")
    assert "/api/engine/softproof" in sp_js.text and "/api/engine/devicelink/cube" in sp_js.text
    sep_js = api_client.get("/static/js/views/factory/separation.js")
    assert "/api/recipes/k-manifold" in sep_js.text and "/api/files/spot-check/cxf" in sep_js.text
    cal_js = api_client.get("/static/js/views/factory/calibration.js")
    assert "/api/engine/flywheel/fit" in cal_js.text and "active-patches" in cal_js.text
    proc_js = api_client.get("/static/js/views/factory/processes.js")
    assert "openProcessIccInspectModal" in proc_js.text

    gamut_js = api_client.get("/static/js/views/lab/gamut.js")
    assert "createGamutView" in gamut_js.text and "createDockableWidget" in gamut_js.text
    gma_js = api_client.get("/static/js/views/lab/gma.js")
    assert "/api/engine/gma/compare" in gma_js.text and "/api/qc/preferences/2afc" in gma_js.text
    diag_js = api_client.get("/static/js/views/lab/diagnostics.js")
    assert "drawKManifoldChart" in diag_js.text and "drawTviCurvesChart" in diag_js.text
    hw_js = api_client.get("/static/js/views/lab/hardware.js")
    assert "calibration-cube" in hw_js.text and "/api/spectral/conditions" in hw_js.text
    print("[PASS] 双工作域静态外壳与核心资源 200")
