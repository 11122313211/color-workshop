"""V0.11 前端静态契约：归档入口、数据维护与模态 / 光谱可达性。"""

import pytest

pytestmark = pytest.mark.api


def _text(api_client, path: str) -> str:
    response = api_client.get(path)
    assert response.status_code == 200, (path, response.status_code, response.text)
    assert response.text
    return response.text


def test_lab_js_exposes_archive_restore_and_dockable_3d_gamut(api_client):
    text = _text(api_client, "/static/js/views/lab/gamut.js")
    for phrase in ("归档", "恢复", "createDockableWidget", "createGamutView", "openProcessIccInspectModal"):
        assert phrase in text, phrase
    proc_text = _text(api_client, "/static/js/views/factory/processes.js")
    assert "归档" in proc_text and "恢复" in proc_text
    state_text = _text(api_client, "/static/js/state.js")
    assert "include_archived" in state_text


def test_main_and_float_widget_expose_doctor_and_pip_controls(api_client):
    main_text = _text(api_client, "/static/js/main.js")
    assert "btn-doctor-status" in main_text
    assert "btn-toggle-left" in main_text
    assert "btn-toggle-right" in main_text
    fw_text = _text(api_client, "/static/js/float-widget.js")
    assert "setFloating" in fw_text and "setDocked" in fw_text and "setMinimized" in fw_text


def test_components_modal_sets_labelledby_and_background_inert(api_client):
    text = _text(api_client, "/static/js/components.js")
    assert "inert" in text
    assert "aria-labelledby" in text
    assert "aria-label" in text


def test_lab_spectral_canvas_exposes_cie15_spd_chart(api_client):
    text = _text(api_client, "/static/js/views/lab/hardware.js")
    assert "lab-spd-canvas" in text
    assert "drawSpdChart" in text
    assert "/api/spectral/conditions" in text


def test_api_js_handles_structured_error_detail(api_client):
    text = _text(api_client, "/static/js/api.js")
    assert "data.detail" in text
    assert ".message" in text
    assert ".code" in text
    assert "PROCESS_ARCHIVED" in text or "String(detail" in text


def test_gamut_view_exposes_reference_gamuts_hull_toggle_and_remapped_indices(api_client):
    text = _text(api_client, "/static/js/gamut-view.js")
    for token in ("STANDARD_GAMUTS", "dci-p3", "adobe-rgb", "rec2020", 'data-layer="hull"', "orderedHull", "orderedLabs"):
        assert token in text, token
    three_text = _text(api_client, "/static/js/gamut-three.js")
    assert "state.showHull" in three_text and "state.showPoints" in three_text
