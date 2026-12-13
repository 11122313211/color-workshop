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
    assert "输入↔输出映射" in shell.text and f"v{__version__}" in shell.text
    for path in (
        "/static/css/app.css",
        "/static/js/main.js",
        "/static/js/router.js",
        "/static/js/state.js",
        "/static/js/inspector.js",
        "/static/js/float-widget.js",
        "/static/js/charts.js",
    ):
        r = api_client.get(path)
        assert r.status_code == 200, path
        assert r.content, path
    css = api_client.get("/static/css/app.css")
    assert "@media print" in css.text
    bridge_js = api_client.get("/static/js/views/bridge.js")
    assert "/api/engine/softproof" in bridge_js.text and "/api/engine/devicelink/cube" in bridge_js.text
    sep_js = api_client.get("/static/js/views/separation.js")
    assert "/api/recipes/k-manifold" in sep_js.text and "/api/files/spot-check/cxf" in sep_js.text
    fw_js = api_client.get("/static/js/views/flywheel.js")
    assert "/api/engine/flywheel/fit" in fw_js.text and "active-patches" in fw_js.text
    lab_js = api_client.get("/static/js/views/lab.js")
    assert "calibration-cube" in lab_js.text and "/api/qc/preferences/2afc" in lab_js.text
    print("[PASS] 静态外壳与 M4 核心资源 200")
