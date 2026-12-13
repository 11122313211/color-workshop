"""API 层测试：图像色彩预检、专色 CxF3 色域核验与软打样转换。"""

from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from app.services.cxf import CxfParseError, parse_spot_palette

pytestmark = pytest.mark.api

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


def _png_b64(icc: bytes | None = None) -> str:
    img = Image.new("RGB", (32, 32), (170, 120, 90))
    buf = io.BytesIO()
    kw = {"format": "PNG"}
    if icc:
        kw["icc_profile"] = icc
    img.save(buf, **kw)
    return base64.b64encode(buf.getvalue()).decode()


def test_preflight_no_icc_warn(api_client):
    r = api_client.post(
        "/api/files/preflight",
        json={"image_b64": _png_b64(), "filename": "noicc.png"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "warn"
    assert data["has_embedded_icc"] is False


def test_preflight_with_cmyk_icc_pass(api_client, cmyk_icc):
    r = api_client.post(
        "/api/files/preflight",
        json={"image_b64": _png_b64(cmyk_icc), "filename": "withicc.png"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "pass"
    assert data["embedded_icc"]["device_space"] == "CMYK"


def test_convert_to_cmyk_tiff_and_softproof_de00_warning(api_client, process_factory):
    proc = process_factory("转换软打样工艺")
    # 左半边高饱和绿（越界），右半边中性灰（色域内）
    img = Image.new("RGB", (64, 32), (128, 128, 128))
    for x in range(32):
        for y in range(32):
            img.putpixel((x, y), (0, 255, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()

    r = api_client.post(
        "/api/files/convert",
        json={"image_b64": b64, "process_id": proc["id"]},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output_mode"] == "CMYK"
    assert data["file_format"] == "TIFF"
    raw = io.BytesIO(base64.b64decode(data["file_b64"].split(",", 1)[1]))
    assert Image.open(raw).mode == "CMYK"

    gw = data["gamut_warning"]
    assert gw["method"] == "roundtrip_lab_de00"
    assert gw["out_of_gamut_pixels"] > 0
    assert gw["max_de"] > 3.0
    assert gw["mask_b64"].startswith("data:image/png;base64,")


def test_convert_unknown_process_4xx(api_client):
    r = api_client.post(
        "/api/files/convert",
        json={"image_b64": _png_b64(), "process_id": "nope"},
    )
    assert r.status_code in (400, 404)


def test_convert_rejects_pdf(api_client, process_factory):
    proc = process_factory("PDF拒绝工艺")
    r = api_client.post(
        "/api/files/convert",
        json={"image_b64": base64.b64encode(b"%PDF-1.4 stub").decode(), "process_id": proc["id"]},
    )
    assert r.status_code == 400
    assert "PDF" in r.json()["detail"]


def test_cxf3_parser_and_xxe_defense():
    parsed = parse_spot_palette(_SAMPLE_CXF3, filename="brand.cxf")
    assert parsed["format"] == "cxf3"
    assert parsed["count"] == 3
    assert parsed["spots"][0]["lab"] == [48.0, 62.0, 45.0]
    assert "spectral" in parsed["spots"][1]
    assert parsed["spots"][1]["lab_from_spectral"] is True
    assert parsed["spots"][2]["cmyk"] == [0.0, 100.0, 0.0, 0.0]

    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><CxF>&xxe;</CxF>'
    with pytest.raises(CxfParseError, match="DOCTYPE|ENTITY"):
        parse_spot_palette(xxe, filename="evil.cxf")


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
