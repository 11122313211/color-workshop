"""API 与前端静态契约测试：ICC 零依赖深度体检、19 条校验与 HDR 曲线接口。"""

from __future__ import annotations

import pytest

from tests.test_icc_inspect import build_synthetic_profile

pytestmark = pytest.mark.api


def test_api_icc_inspect_real_and_hdr_and_v5_profiles(api_client, rgb_icc, cmyk_icc):
    # 真实 RGB ICC 深度解析（结构完整通过）
    r_rgb = api_client.post(
        "/api/icc/inspect",
        params={"filename": "ibm-t61.icc"},
        content=rgb_icc,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert r_rgb.status_code == 200, r_rgb.text
    rgb_data = r_rgb.json()
    assert rgb_data["filename"] == "ibm-t61.icc"
    assert rgb_data["header"]["color_space"] == "RGB "
    assert rgb_data["validation"]["valid"] is True
    assert rgb_data["hdr"]["is_hdr"] is False

    # 真实 CMYK ICC 深度解析（含 LUT 探测与截断告警）
    r = api_client.post(
        "/api/icc/inspect",
        params={"filename": "press.icc"},
        content=cmyk_icc,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["filename"] == "press.icc"
    assert data["header"]["color_space"] == "CMYK"
    assert len(data["luts"]) > 0
    assert data["tag_count"] > 0

    # 合成 PQ + BT.2020 HDR Profile
    hdr_bytes = build_synthetic_profile(version=0x04400000, with_cicp=(9, 16, 0, 1))
    r_hdr = api_client.post(
        "/api/icc/inspect",
        params={"filename": "bt2020_pq.icc"},
        content=hdr_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert r_hdr.status_code == 200, r_hdr.text
    hdr_data = r_hdr.json()
    assert hdr_data["version_family"] == "v4"
    assert hdr_data["hdr"]["is_hdr"] is True
    assert hdr_data["hdr"]["transfer_label"] == "PQ"
    assert hdr_data["hdr"]["primaries_label"] == "BT.2020"
    assert hdr_data["highlight_transfer"] == "pq"

    # v5-iccMAX Profile 识别（不报错）
    v5_bytes = build_synthetic_profile(version=0x05000000)
    r_v5 = api_client.post("/api/icc/inspect", content=v5_bytes)
    assert r_v5.status_code == 200, r_v5.text
    assert r_v5.json()["version_family"] == "v5-iccMAX"

    # 空体与非法魔数返回 400 结构化错误
    r_empty = api_client.post("/api/icc/inspect", content=b"")
    assert r_empty.status_code == 400
    assert r_empty.json()["detail"]["code"] == "ICC_EMPTY"

    r_bad = api_client.post("/api/icc/inspect", content=b"x" * 200)
    assert r_bad.status_code == 400
    assert r_bad.json()["detail"]["code"] == "ICC_PARSE"


def test_api_icc_validate_handles_arbitrary_bytes(api_client):
    r_short = api_client.post("/api/icc/validate", params={"filename": "broken.icc"}, content=b"short")
    assert r_short.status_code == 200, r_short.text
    d = r_short.json()
    assert d["valid"] is False
    assert d["counts"]["error"] >= 1
    assert any(it["code"] == "HDR_SHORT_FILE" for it in d["issues"])

    ok_bytes = build_synthetic_profile()
    r_ok = api_client.post("/api/icc/validate", content=ok_bytes)
    assert r_ok.status_code == 200
    assert r_ok.json()["valid"] is True


def test_api_hdr_curves_and_validation(api_client):
    r = api_client.get("/api/icc/hdr/curves")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["n"] == 65
    assert [c["id"] for c in data["curves"]] == ["pq", "hlg", "srgb", "gamma22"]
    assert len(data["reference_points"]) == 2
    assert data["cicp_map"] == {"16": "pq", "18": "hlg"}

    r_sub = api_client.get("/api/icc/hdr/curves", params={"transfers": "pq,hlg", "n": 33})
    assert r_sub.status_code == 200
    assert len(r_sub.json()["curves"]) == 2
    assert len(r_sub.json()["curves"][0]["points"]) == 33

    assert api_client.get("/api/icc/hdr/curves", params={"transfers": "bogus"}).status_code == 422
    assert api_client.get("/api/icc/hdr/curves", params={"n": 5}).status_code == 422


def test_process_icc_meta_enrichment_and_inspect_endpoint(api_client, rgb_icc):
    created = api_client.post(
        "/api/processes",
        params={"name": "ICC体检工艺", "filename": "ibm-t61.icc"},
        content=rgb_icc,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert created.status_code == 200, created.text
    proc = created.json()
    meta = proc["icc_meta"]
    assert meta["device_space"] == "RGB"
    assert meta["channels"] == 3
    assert meta["version_family"] in ("v2", "v4", "v5-iccMAX")
    assert meta["validation"]["valid"] is True
    assert meta["hdr"]["is_hdr"] is False
    assert meta["tag_count"] > 0

    # 工艺绑定 ICC 深度体检端点（active 与 archived 均只读可用）
    r = api_client.get(f"/api/processes/{proc['id']}/icc/inspect")
    assert r.status_code == 200, r.text
    insp = r.json()
    assert insp["process_id"] == proc["id"]
    assert insp["process_name"] == "ICC体检工艺"
    assert insp["validation"]["valid"] is True

    api_client.post(f"/api/processes/{proc['id']}/archive")
    r_arch = api_client.get(f"/api/processes/{proc['id']}/icc/inspect")
    assert r_arch.status_code == 200

    assert api_client.get("/api/processes/no_such_pid/icc/inspect").status_code == 404


def test_frontend_static_contracts_for_icc_and_hdr(api_client):
    insp_js = api_client.get("/static/js/icc-inspector.js")
    assert insp_js.status_code == 200
    for token in ("drawHdrCurves", "renderIccInspectReport", "openProcessIccInspectModal", "/api/icc/hdr/curves"):
        assert token in insp_js.text, token

    proc_js = api_client.get("/static/js/views/processes.js")
    assert proc_js.status_code == 200
    assert "深度体检 / HDR" in proc_js.text
    assert "openProcessIccInspectModal" in proc_js.text

    tools_js = api_client.get("/static/js/views/tools.js")
    assert tools_js.status_code == 200
    assert "ICC 体检 · HDR" in tools_js.text
    assert "/api/icc/inspect" in tools_js.text
    assert "/api/icc/hdr/curves" in tools_js.text
