"""V0.13 印前工程化核心能力测试。

覆盖：
1. ISO 17972-1 CxF3 XML 与 CSV 专色色库解析（含光谱四光源偏移与 XXE 安全拦截）；
2. 3D Lab 精确半空间交色域重合算法（单位立方体解析解 0.125 锁定 + 不相交/退化边界）；
3. 软打样色域越界诊断（round-trip Lab ΔE 统计 + 高亮越界掩图 PNG）；
4. PDF 内容流矢量色彩空间审计（无位图纯矢量 DeviceRGB 检出，纯 CMYK 矢量零误报）；
5. 纯矢量 PDF N-up 拼版（裁切线/套准标/CMYK 测控条/单页多拼/渲染验证）；
6. 离线可打印 HTML 工艺护照（含 XSS 转义）与签样门禁标准化交付包（ZIP + XJDF + 防篡改验真）。
"""

from __future__ import annotations

import base64
import io
import json
import zipfile

import numpy as np
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, FloatObject, NameObject

from app.cli import main as cli_main
from app.services.cxf import CxfParseError, parse_spot_palette
from app.services.delivery import verify_release_package
from app.services.imposition import ImpositionError, impose_pdf
from app.services.processes import compute_3d_lab_overlap


# ---------------------------------------------------------------------------
# 1. CxF3 / CSV 专色色库解析与色域/光谱核验
# ---------------------------------------------------------------------------

_SAMPLE_CXF3 = b"""<?xml version="1.0" encoding="UTF-8"?>
<cc:CxF xmlns:cc="http://colorexchangeformat.com/CxF3-core">
  <cc:Resources>
    <cc:ObjectCollection>
      <cc:Object ObjectType="Target" Name="Brand Deep Red" Id="obj-1">
        <cc:ColorValues>
          <cc:ColorCIELab ColorSpecification="cs-d50">
            <cc:L>48.0</cc:L><cc:A>62.0</cc:A><cc:B>45.0</cc:B>
          </cc:ColorCIELab>
        </cc:ColorValues>
      </cc:Object>
      <cc:Object ObjectType="Target" Name="Spectral Warm Green" Id="obj-2">
        <cc:ColorValues>
          <cc:ReflectanceSpectrum ColorSpecification="cs-spec" StartWL="400" Increment="20">
            0.08 0.10 0.14 0.22 0.42 0.56 0.48 0.31 0.18 0.12 0.09 0.08 0.08 0.09 0.10 0.11
          </cc:ReflectanceSpectrum>
        </cc:ColorValues>
      </cc:Object>
      <cc:Object ObjectType="Target" Name="CutContour" Id="obj-3">
        <cc:ColorValues>
          <cc:ColorCMYK>
            <cc:Cyan>0</cc:Cyan><cc:Magenta>100</cc:Magenta><cc:Yellow>0</cc:Yellow><cc:Black>0</cc:Black>
          </cc:ColorCMYK>
        </cc:ColorValues>
      </cc:Object>
    </cc:ObjectCollection>
    <cc:ColorSpecificationCollection>
      <cc:ColorSpecification Id="cs-d50">
        <cc:TristimulusSpec><cc:Illuminant>D50</cc:Illuminant><cc:Observer>2_Degree</cc:Observer></cc:TristimulusSpec>
      </cc:ColorSpecification>
      <cc:ColorSpecification Id="cs-spec">
        <cc:MeasurementSpec>
          <cc:MeasurementType>Spectrum_Reflectance</cc:MeasurementType>
          <cc:WavelengthRange StartWL="400" Increment="20"/>
        </cc:MeasurementSpec>
      </cc:ColorSpecification>
    </cc:ColorSpecificationCollection>
  </cc:Resources>
</cc:CxF>
"""


def test_cxf3_parser_and_xxe_defense():
    parsed = parse_spot_palette(_SAMPLE_CXF3, filename="brand.cxf")
    assert parsed["format"] == "cxf3"
    assert parsed["count"] == 3
    assert parsed["spots"][0]["lab"] == [48.0, 62.0, 45.0]
    assert "spectral" in parsed["spots"][1]
    assert parsed["spots"][1]["lab_from_spectral"] is True
    assert parsed["spots"][2]["cmyk"] == [0.0, 100.0, 0.0, 0.0]

    # XXE / DOCTYPE 必须被直接拒绝
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><CxF>&xxe;</CxF>'
    with pytest.raises(CxfParseError, match="DOCTYPE|ENTITY"):
        parse_spot_palette(xxe, filename="evil.cxf")


def test_csv_spot_parser():
    csv_text = "name,L,a,b\nCorp Blue,36.5,-8.0,-42.0\nWarm Gray,65.0,1.0,2.0\n"
    parsed = parse_spot_palette(csv_text, filename="spots.csv")
    assert parsed["format"] == "csv"
    assert parsed["count"] == 2
    assert parsed["spots"][0]["name"] == "Corp Blue"
    assert parsed["spots"][0]["lab"] == [36.5, -8.0, -42.0]


@pytest.mark.api
def test_api_spot_check_cxf_with_spectral_preview(api_client, process_factory):
    proc = process_factory("CxF 核验工艺")
    r = api_client.post(
        "/api/files/spot-check/cxf",
        params={"process_id": proc["id"], "filename": "brand.cxf", "tolerance": "2.5"},
        content=_SAMPLE_CXF3,
        headers={"Content-Type": "application/xml"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["palette"]["format"] == "cxf3"
    assert data["summary"]["total"] == 3
    assert data["summary"]["technical"] == 1
    by_name = {item["name"]: item for item in data["items"]}
    assert by_name["CutContour"]["category"] == "technical"
    assert by_name["Spectral Warm Green"]["source"] == "spectral_d50"
    sp = by_name["Spectral Warm Green"]["spectral_preview"]
    assert set(sp["labs"].keys()) == {"D50", "D65", "A", "FL11"}
    assert sp["max_shift_de"] >= 0.0


# ---------------------------------------------------------------------------
# 2. 3D Lab 精确半空间交色域重合（解析解锁定）
# ---------------------------------------------------------------------------


def _cube_vertices(origin: tuple[float, float, float], side: float = 1.0) -> np.ndarray:
    ox, oy, oz = origin
    pts = [
        [ox + dx * side, oy + dy * side, oz + dz * side]
        for dx in (0.0, 1.0)
        for dy in (0.0, 1.0)
        for dz in (0.0, 1.0)
    ]
    return np.asarray(pts, dtype=np.float64)


def test_3d_lab_overlap_analytic_cube_lock():
    """[0,1]^3 与 [0.5,1.5]^3 交集为 [0.5,1]^3，精确体积恒为 0.125。"""
    a = _cube_vertices((0.0, 0.0, 0.0), 1.0)
    b = _cube_vertices((0.5, 0.5, 0.5), 1.0)
    res = compute_3d_lab_overlap(a, b)
    assert abs(res["volume_a"] - 1.0) < 1e-4
    assert abs(res["volume_b"] - 1.0) < 1e-4
    assert abs(res["intersection_volume"] - 0.125) < 1e-4
    assert abs(res["inter_over_a"] - 0.125) < 1e-4
    assert abs(res["inter_over_b"] - 0.125) < 1e-4

    # 缩放 10 倍后精确锁定 125.0（排除两位小数舍入影响）
    a10 = _cube_vertices((0.0, 0.0, 0.0), 10.0)
    b10 = _cube_vertices((5.0, 5.0, 5.0), 10.0)
    res10 = compute_3d_lab_overlap(a10, b10)
    assert abs(res10["volume_a"] - 1000.0) < 1e-2
    assert abs(res10["intersection_volume"] - 125.0) < 1e-2
    assert abs(res10["inter_over_a"] - 0.125) < 1e-4

    # 完全不相交 -> 交集 0.0
    disjoint = compute_3d_lab_overlap(a10, _cube_vertices((20.0, 20.0, 20.0), 10.0))
    assert disjoint["intersection_volume"] == 0.0
    assert disjoint["overlap_ratio"] == 0.0

    # 退化点数 -> 0.0 不崩溃
    degen = compute_3d_lab_overlap(np.array([[0.0, 0.0, 0.0]]), a10)
    assert degen["intersection_volume"] == 0.0


@pytest.mark.api
def test_gamut_compare_api_includes_3d_lab_overlap(api_client, process_factory, cmyk_icc, rgb_icc):
    pa = process_factory("色域A-CMYK", icc=cmyk_icc)
    pb = process_factory("色域B-RGB", icc=rgb_icc)
    r = api_client.get(f"/api/processes/{pa['id']}/gamut/compare", params={"other": pb["id"], "levels": 5})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["a"]["volume_lab_hull"] > 0
    lo = data["lab_overlap"]
    assert lo["volume_a"] > 0 and lo["volume_b"] > 0
    assert 0.0 <= lo["overlap_ratio"] <= 1.0
    assert lo["intersection_volume"] <= min(lo["volume_a"], lo["volume_b"]) + 1e-2


# ---------------------------------------------------------------------------
# 3. 软打样色域越界诊断掩图
# ---------------------------------------------------------------------------


@pytest.mark.api
def test_softproof_returns_gamut_warning_mask(api_client, process_factory):
    proc = process_factory("软打样越界工艺")
    # 左半边荧光绿（高饱和超 CMYK 色域），右半边中性灰（色域内）
    img = Image.new("RGB", (64, 32), (128, 128, 128))
    for x in range(32):
        for y in range(32):
            img.putpixel((x, y), (0, 255, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()

    r = api_client.post("/api/files/convert", json={"image_b64": b64, "process_id": proc["id"]})
    assert r.status_code == 200, r.text
    gw = r.json()["gamut_warning"]
    assert gw["method"] == "roundtrip_lab_de76"
    assert gw["total_pixels"] == 64 * 32
    assert gw["out_of_gamut_pixels"] > 0
    assert 0.2 <= gw["out_of_gamut_ratio"] <= 0.85
    assert gw["max_de"] > 5.0
    assert gw["mask_b64"].startswith("data:image/png;base64,")
    mask_raw = base64.b64decode(gw["mask_b64"].split(",", 1)[1])
    assert Image.open(io.BytesIO(mask_raw)).size == (64, 32)


# ---------------------------------------------------------------------------
# 4. PDF 矢量色彩空间审计 & 纯矢量 N-up 拼版
# ---------------------------------------------------------------------------


def _make_vector_pdf(page_ops: list[bytes], width_mm: float = 105.0, height_mm: float = 148.0) -> bytes:
    mm = 72.0 / 25.4
    w, h = width_mm * mm, height_mm * mm
    writer = PdfWriter()
    for ops in page_ops:
        page = writer.add_blank_page(width=w, height=h)
        page[NameObject("/TrimBox")] = ArrayObject([FloatObject(0), FloatObject(0), FloatObject(w), FloatObject(h)])
        stream = DecodedStreamObject()
        stream.set_data(ops)
        page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.mark.api
def test_pdf_preflight_detects_vector_device_rgb_without_images(api_client):
    rgb_vec_pdf = _make_vector_pdf([b"1 0 0 rg 20 20 120 120 re f\n"])
    r = api_client.post(
        "/api/files/preflight",
        json={"image_b64": base64.b64encode(rgb_vec_pdf).decode(), "filename": "vec-rgb.pdf"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    vcs = body["pdf"]["vector_colorspaces"]
    assert vcs["has_device_rgb"] is True
    assert vcs["rgb_pages"] == [1]
    assert any("DeviceRGB 矢量" in i["message"] for i in body["issues"])

    cmyk_vec_pdf = _make_vector_pdf([b"1 0 0 0 k 20 20 120 120 re f\n"])
    r2 = api_client.post(
        "/api/files/preflight",
        json={"image_b64": base64.b64encode(cmyk_vec_pdf).decode(), "filename": "vec-cmyk.pdf"},
    )
    assert r2.status_code == 200, r2.text
    vcs2 = r2.json()["pdf"]["vector_colorspaces"]
    assert vcs2["has_device_cmyk"] is True
    assert vcs2["has_device_rgb"] is False
    assert not any("DeviceRGB 矢量" in i["message"] for i in r2.json()["issues"])


@pytest.mark.api
def test_pdf_imposition_nup_and_repeat_single(api_client):
    # 6 页矢量 PDF -> 4-up 应输出 2 大张
    pages = [
        f"0.{i} 0.2 0.1 0 k 20 20 160 220 re f\n".encode("ascii")
        for i in range(1, 7)
    ]
    src_pdf = _make_vector_pdf(pages)
    r = api_client.post(
        "/api/files/impose",
        params={"n_up": 4, "sheet": "SRA3", "filename": "booklet.pdf"},
        content=src_pdf,
        headers={"Content-Type": "application/pdf"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["source_pages"] == 6
    assert data["output_sheets"] == 2
    assert data["layout"]["cols"] * data["layout"]["rows"] == 4
    assert data["render_verification"]["verdict"] == "verified"

    out_bytes = base64.b64decode(data["file_b64"].split(",", 1)[1])
    reader = PdfReader(io.BytesIO(out_bytes))
    assert len(reader.pages) == 2
    # 验证大版尺寸为横版 SRA3（450×320 mm）
    w_mm = float(reader.pages[0].mediabox.width) * 25.4 / 72.0
    h_mm = float(reader.pages[0].mediabox.height) * 25.4 / 72.0
    assert abs(w_mm - 450.0) < 0.5 and abs(h_mm - 320.0) < 0.5

    # 单页名片 repeat_single=1 -> 8-up 铺满 8 格
    card_pdf = _make_vector_pdf([b"0 0.8 0.8 0 k 10 10 150 90 re f\n"], width_mm=90.0, height_mm=54.0)
    rep = impose_pdf(card_pdf, n_up=8, sheet="A3", repeat_single=True, filename="card.pdf")
    assert rep["source_pages"] == 1
    assert rep["placed_slots"] == 8
    assert rep["output_sheets"] == 1
    assert rep["layout"]["repeat_single"] is True

    # 非 PDF 拒绝 422
    bad = api_client.post("/api/files/impose", content=b"not-a-pdf")
    assert bad.status_code == 422
    with pytest.raises(ImpositionError):
        impose_pdf(card_pdf, sheet="UNKNOWN_SHEET")


# ---------------------------------------------------------------------------
# 5. HTML 可打印工艺护照 + 签样门禁标准化交付包与离线验真
# ---------------------------------------------------------------------------


@pytest.mark.api
def test_passport_html_export_and_release_package_lifecycle(api_client, process_factory, tmp_path, capsys):
    proc = process_factory("交付测试工艺 <script>alert(1)</script>")
    pid = proc["id"]

    # 1) 生成护照并导出 HTML（含 XSS 转义 + @media print + hash）
    pp = api_client.post(f"/api/processes/{pid}/passport").json()
    r_html = api_client.get(f"/api/processes/{pid}/passport/{pp['version']}/export", params={"format": "html"})
    assert r_html.status_code == 200
    assert "text/html" in r_html.headers["content-type"]
    assert "@media print" in r_html.text
    assert pp["passport_hash"] in r_html.text
    assert "<script>alert(1)</script>" not in r_html.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r_html.text

    # 2) 未签样时交付包必须被门禁拦截（409）
    r_blocked = api_client.get("/api/signoffs/release-package", params={"process_id": pid})
    assert r_blocked.status_code == 409

    # 3) 走完签样批准 + 锁定流程
    sg = api_client.post("/api/signoffs", json={
        "process_id": pid,
        "title": "首批生产签样",
        "job_no": "JOB-2026-001",
        "created_by": "工程师甲",
        "evidence": {"file_name": "cover-PDFX4.pdf"},
    }).json()
    assert api_client.post(f"/api/signoffs/{sg['id']}/submit", json={"actor": "工程师甲"}).status_code == 200
    assert api_client.post(f"/api/signoffs/{sg['id']}/approve", json={"actor": "质检主管", "note": "ΔE 合格"}).status_code == 200
    assert api_client.post(f"/api/signoffs/{sg['id']}/lock", json={"actor": "质检主管"}).status_code == 200

    # 4) 放行后下载交付包 ZIP
    r_pkg = api_client.get("/api/signoffs/release-package", params={"process_id": pid})
    assert r_pkg.status_code == 200, r_pkg.text
    assert r_pkg.headers["content-type"].startswith("application/zip")
    pkg_bytes = r_pkg.content

    with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zf:
        names = set(zf.namelist())
        assert {
            "manifest.json",
            "CHECKSUMS.sha256",
            "process/profile.icc",
            "signoff/release_manifest.json",
            "passport/passport.json",
            "passport/passport.md",
            "passport/passport.html",
            "recipes/recipes.csv",
        } <= names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["schema"] == "color-workshop.delivery/1"
        assert manifest["xjdf_intent"]["JobID"] == "JOB-2026-001"
        assert manifest["signoff"]["release_token"].startswith("sha256:")

    # 5) 离线验真通过（API + CLI）
    r_v = api_client.post(
        "/api/signoffs/release-package/verify",
        content=pkg_bytes,
        headers={"Content-Type": "application/zip"},
    )
    assert r_v.status_code == 200
    assert r_v.json()["valid"] is True

    pkg_file = tmp_path / "delivery.zip"
    pkg_file.write_bytes(pkg_bytes)
    assert cli_main(["verify-package", str(pkg_file)]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    # 6) 篡改 ICC 字节必须被离线验真拦截
    tampered = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "process/profile.icc":
                raw = raw[:-4] + b"XXXX"
            zout.writestr(item, raw)
    bad = verify_release_package(tampered.getvalue())
    assert bad["valid"] is False
    assert any("SHA-256" in e or "icc_sha256" in e for e in bad["errors"])

    # 7) 篡改 manifest 元数据（如伪造 release_token）必须被 package_content_sha256 拦截
    tampered_meta = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zin, zipfile.ZipFile(tampered_meta, "w") as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "manifest.json":
                obj = json.loads(raw.decode("utf-8"))
                obj["signoff"]["release_token"] = "sha256:forged"
                raw = json.dumps(obj).encode("utf-8")
            zout.writestr(item, raw)
    bad_meta = verify_release_package(tampered_meta.getvalue())
    assert bad_meta["valid"] is False
    assert any("package_content_sha256" in e for e in bad_meta["errors"])

    # 8) 工艺归档后再次请求交付包必须被门禁拦截（409）
    assert api_client.post(f"/api/processes/{pid}/archive", json={"reason": "停产"}).status_code == 200
    r_arch = api_client.get("/api/signoffs/release-package", params={"process_id": pid})
    assert r_arch.status_code == 409
