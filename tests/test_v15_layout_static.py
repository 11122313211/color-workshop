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
        "wb-toolbar",
        "wb-statusbar",
        "wb-rail",
        "left-actions",
        "wb-float-tray",
        "btn-doctor-status",
    ):
        assert token in html, token
    assert "global-flywheel-pill" not in html


def test_float_widget_uses_tray_placeholder_persistence_and_stage_observer(api_client):
    text = _text(api_client, "/static/js/float-widget.js")
    for token in ("wb-float-tray", "dock-placeholder", "localStorage", "ResizeObserver"):
        assert token in text, token
    assert "float-pill" not in text


def test_router_passes_toolbar_and_left_actions(api_client):
    text = _text(api_client, "/static/js/router.js")
    assert "toolbar" in text
    assert "leftActions" in text


def test_bridge_view_uses_real_pixel_probe_without_hardcoded_lab(api_client):
    text = _text(api_client, "/static/js/views/bridge.js")
    assert "62.0, 22.0, 20.0" not in text
    assert "updateProbeRgb" in text


def test_separation_view_exposes_mode_switch_and_cxf_dropzone(api_client):
    text = _text(api_client, "/static/js/views/separation.js")
    assert "mode" in text
    assert "sep-cxf-drop" in text


def test_inspector_dedupes_display_gate_and_exposes_selection_detail(api_client):
    text = _text(api_client, "/static/js/inspector.js")
    assert "软打样显示器门禁" not in text
    assert "inspector-detail" in text
