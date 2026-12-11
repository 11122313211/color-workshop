"""零依赖 ICC 二进制解析、19 条结构校验、LUT 探测与 HDR 传输数学单元测试。"""

from __future__ import annotations

import struct

import numpy
import pytest

from app.services.icc import (
    CICP_TO_TRANSFER,
    HLG_A,
    HLG_B,
    HLG_C,
    MAX_POINTS,
    MIN_POINTS,
    PQ_C1,
    PQ_C2,
    PQ_C3,
    PQ_M1,
    PQ_M2,
    PQ_MAX_NITS,
    SUPPORTED_TRANSFERS,
    CurveTag,
    DescTag,
    HdrError,
    IccParseError,
    Lut16Tag,
    Lut8Tag,
    LutAToBTag,
    MlucTag,
    ParaTag,
    RawTag,
    Severity,
    SignatureTag,
    TextTag,
    XyzTag,
    detect_version_family,
    gamma22_oetf,
    hdr_curves_payload,
    hlg_inverse_oetf,
    hlg_oetf,
    inspect_and_validate,
    load_profile,
    parse_header,
    pq_eotf,
    pq_oetf,
    reference_points,
    srgb_oetf,
    transfer_curve_points,
    validate_bytes,
)

D50_FIXED = (0x0000F6D6, 0x00010000, 0x0000D32D)


def _s15(value: float) -> bytes:
    return struct.pack(">i", int(round(value * 65536)))


def _pad(data: bytes) -> bytes:
    return data + b"\x00" * ((-len(data)) % 4)


def _desc_payload(text: str) -> bytes:
    raw = text.encode("ascii") + b"\x00"
    return b"desc" + b"\x00" * 4 + struct.pack(">I", len(raw)) + raw + struct.pack(">III", 0, 0, 0) + b"\x00\x00"


def _mluc_std_payload(records: list[tuple[str, str, str]]) -> bytes:
    """标准 ICC v4 mluc 布局：[lang2][country2][len4][off4] + UTF-16BE 数据。"""
    table = bytearray()
    blob = bytearray()
    base = 16 + len(records) * 12
    for lang, country, text in records:
        encoded = text.encode("utf-16-be")
        table += lang.encode("ascii")[:2] + country.encode("ascii")[:2]
        table += struct.pack(">II", len(encoded), base + len(blob))
        blob += encoded
    return b"mluc" + b"\x00" * 4 + struct.pack(">II", len(records), 12) + bytes(table) + bytes(blob)


def _text_payload(text: str) -> bytes:
    return b"text" + b"\x00" * 4 + text.encode("ascii") + b"\x00"


def _xyz_payload(xyz: tuple[float, float, float]) -> bytes:
    return b"XYZ " + b"\x00" * 4 + b"".join(_s15(v) for v in xyz)


def _curv_payload(*, gamma: float | None = None, values: list[float] | None = None) -> bytes:
    if gamma is not None:
        return b"curv" + b"\x00" * 4 + struct.pack(">I", 1) + struct.pack(">H", int(round(gamma * 256))) + b"\x00\x00"
    if values is not None:
        table = b"".join(struct.pack(">H", int(round(v * 65535))) for v in values)
        return b"curv" + b"\x00" * 4 + struct.pack(">I", len(values)) + table
    return b"curv" + b"\x00" * 4 + struct.pack(">I", 0)


def _para_payload(ftype: int, params: list[float]) -> bytes:
    return b"para" + b"\x00" * 4 + struct.pack(">H", ftype) + b"\x00\x00" + b"".join(_s15(v) for v in params)


def _sig_payload(sig: bytes) -> bytes:
    return b"sig " + b"\x00" * 4 + sig.ljust(4, b" ")[:4]


def _cicp_payload(primaries: int, transfer: int, matrix: int = 0, full_range: int = 1) -> bytes:
    return b"cicp" + b"\x00" * 4 + bytes([primaries, transfer, matrix, full_range & 1]) + b"\x00" * 8


def _mft1_payload(in_ch: int = 3, out_ch: int = 3, grid: int = 2) -> bytes:
    n_clut = (grid**in_ch) * out_ch
    out = bytearray(b"mft1" + b"\x00" * 4 + bytes([in_ch, out_ch, grid, 0]))
    out += b"".join(_s15(v) for v in (1, 0, 0, 0, 1, 0, 0, 0, 1))
    out += bytes([0] * (in_ch * 256 + n_clut + out_ch * 256))
    return bytes(out)


def _mft2_payload(in_ch: int = 3, out_ch: int = 3, grid: int = 2, entries: int = 4) -> bytes:
    n_clut = (grid**in_ch) * out_ch
    out = bytearray(b"mft2" + b"\x00" * 4 + bytes([in_ch, out_ch, grid, 0]))
    out += b"".join(_s15(v) for v in (1, 0, 0, 0, 1, 0, 0, 0, 1))
    out += struct.pack(">HH", entries, entries)
    out += struct.pack(f">{(in_ch * entries + n_clut + out_ch * entries)}H", *([0] * (in_ch * entries + n_clut + out_ch * entries)))
    return bytes(out)


def _mab_payload(
    kind: bytes = b"mAB ",
    in_ch: int = 3,
    out_ch: int = 3,
    grid: tuple[int, ...] = (5, 5, 5),
    with_clut: bool = True,
    precision_bits: int = 16,
) -> bytes:
    header = bytearray(kind + b"\x00" * 4 + bytes([in_ch, out_ch, 0, 0]))
    body = bytearray()

    def place(chunk: bytes | None) -> int:
        if not chunk:
            return 0
        off = 32 + len(body)
        body.extend(_pad(chunk))
        return off

    b_off = place(_curv_payload(gamma=2.2) * in_ch)
    mat_off = place(b"".join(_s15(v) for v in (1, 0, 0, 0, 1, 0, 0, 0, 1))) if not with_clut else 0
    m_off = 0
    clut_off = 0
    if with_clut:
        pbyte = 1 if precision_bits == 8 else 2
        clut_chunk = bytes(grid[:in_ch]) + bytes([pbyte, 0, 0, 0]) + b"\x00" * 16
        clut_off = place(clut_chunk)
    a_off = 0
    header += struct.pack(">5I", b_off, mat_off, m_off, clut_off, a_off)
    return bytes(header + body)


def build_synthetic_profile(
    *,
    version: int = 0x02100000,
    device_class: bytes = b"mntr",
    color_space: bytes = b"RGB ",
    pcs: bytes = b"XYZ ",
    desc_bytes: bytes | None = None,
    with_cicp: tuple[int, int, int, int] | None = None,
    extra_tags: dict[bytes, bytes] | None = None,
    intent: int = 0,
    illuminant: tuple[int, int, int] = D50_FIXED,
    reserved: bytes = b"\x00" * 28,
) -> bytes:
    payloads: list[tuple[bytes, bytes]] = [
        (b"desc", desc_bytes if desc_bytes is not None else _desc_payload("Synthetic Test RGB")),
        (b"cprt", _text_payload("MIT Test Fixture")),
        (b"wtpt", _xyz_payload((0.9642, 1.0, 0.8249))),
        (b"rXYZ", _xyz_payload((0.4360, 0.2225, 0.0139))),
        (b"gXYZ", _xyz_payload((0.3851, 0.7169, 0.0971))),
        (b"bXYZ", _xyz_payload((0.1431, 0.0606, 0.7141))),
        (b"rTRC", _curv_payload(gamma=2.2)),
    ]
    if with_cicp is not None:
        payloads.append((b"cicp", _cicp_payload(*with_cicp)))
    if extra_tags:
        for sig, body in extra_tags.items():
            payloads.append((sig.ljust(4, b" ")[:4], body))

    n_entries = 9 + len(payloads) - 7
    data_start = 132 + n_entries * 12
    blob = bytearray()
    offsets: dict[bytes, tuple[int, int]] = {}
    for sig, body in payloads:
        offsets[sig] = (data_start + len(blob), len(body))
        blob += _pad(body)

    trc_off, trc_size = offsets[b"rTRC"]
    rows: list[tuple[bytes, int, int]] = [
        (b"desc", *offsets[b"desc"]),
        (b"cprt", *offsets[b"cprt"]),
        (b"wtpt", *offsets[b"wtpt"]),
        (b"rXYZ", *offsets[b"rXYZ"]),
        (b"gXYZ", *offsets[b"gXYZ"]),
        (b"bXYZ", *offsets[b"bXYZ"]),
        (b"rTRC", trc_off, trc_size),
        (b"gTRC", trc_off, trc_size),
        (b"bTRC", trc_off, trc_size),
    ]
    for sig, _ in payloads[7:]:
        rows.append((sig, *offsets[sig]))

    total = data_start + len(blob)
    header = bytearray()
    header += struct.pack(">I", total)
    header += b"\x00" * 4
    header += struct.pack(">I", version)
    header += device_class[:4]
    header += color_space[:4]
    header += pcs[:4]
    header += struct.pack(">6H", 2026, 12, 11, 14, 0, 0)
    header += b"acsp"
    header += b"MSFT"
    header += struct.pack(">I", 0)
    header += b"CWKP"
    header += b"TST1"
    header += struct.pack(">II", 0, 0)
    header += struct.pack(">I", intent)
    header += struct.pack(">iii", *illuminant)
    header += b"CWKP"
    header += b"\x00" * 16
    header += reserved[:28].ljust(28, b"\x00")
    table = b"".join(struct.pack(">4sII", *row) for row in rows)
    return bytes(header) + struct.pack(">I", n_entries) + table + bytes(blob)


# ---------------------------------------------------------------------------
# Header / Tags / LUTs / Real Fixtures
# ---------------------------------------------------------------------------


def test_parse_header_and_version_families():
    v2_data = build_synthetic_profile(version=0x02100000)
    h2 = parse_header(v2_data)
    assert h2.magic == "acsp"
    assert h2.version.label == "2.1.0"
    assert detect_version_family(h2.version) == "v2"
    assert h2.device_class == "mntr"
    assert h2.color_space == "RGB "
    assert h2.pcs == "XYZ "

    v4_data = build_synthetic_profile(version=0x04400000)
    assert detect_version_family(parse_header(v4_data).version) == "v4"

    v5_data = build_synthetic_profile(version=0x05000000)
    assert detect_version_family(parse_header(v5_data).version) == "v5-iccMAX"

    with pytest.raises(IccParseError):
        parse_header(b"short")
    bad_magic = bytearray(v2_data)
    bad_magic[36:40] = b"NOPE"
    with pytest.raises(IccParseError):
        parse_header(bytes(bad_magic))


def test_tags_decode_all_types_and_v4_mluc_description():
    mluc_desc = _mluc_std_payload([("en", "US", "Display P3 HDR"), ("zh", "CN", "广色域显示档案")])
    data = build_synthetic_profile(
        version=0x04400000,
        desc_bytes=mluc_desc,
        extra_tags={
            b"tech": _sig_payload(b"OLED"),
            b"kTRC": _para_payload(3, [2.4, 0.9479, 0.0521, 0.0774, 0.0405]),
            b"A2B0": _mft1_payload(),
            b"A2B1": _mft2_payload(),
            b"B2A0": _mab_payload(b"mBA ", with_clut=True, precision_bits=16),
            b"B2A1": _mab_payload(b"mBA ", with_clut=False),
            b"B2A2": b"mft1" + b"\x00" * 10,  # 故意截断：降级为 RawTag 不抛异常
        },
    )
    info = load_profile(data)
    assert info.version_family == "v4"
    assert info.description == "广色域显示档案"
    assert isinstance(info.tag_values["desc"], MlucTag)
    assert isinstance(info.tag_values["cprt"], TextTag)
    assert isinstance(info.tag_values["wtpt"], XyzTag)
    assert isinstance(info.tag_values["rTRC"], CurveTag)
    assert info.tag_values["rTRC"].gamma == pytest.approx(2.2, abs=0.01)
    assert isinstance(info.tag_values["tech"], SignatureTag)
    assert info.tag_values["tech"].signature == "OLED"
    assert isinstance(info.tag_values["kTRC"], ParaTag)
    assert isinstance(info.tag_values["A2B0"], Lut8Tag)
    assert isinstance(info.tag_values["A2B1"], Lut16Tag)
    assert isinstance(info.tag_values["B2A0"], LutAToBTag)
    assert isinstance(info.tag_values["B2A2"], RawTag)

    lut_by_sig = {lut.signature: lut for lut in info.luts}
    assert lut_by_sig["A2B0"].table_bits == 8 and lut_by_sig["A2B0"].readable is True
    assert lut_by_sig["A2B1"].table_bits == 16 and lut_by_sig["A2B1"].readable is True
    assert lut_by_sig["B2A0"].table_bits == 16 and lut_by_sig["B2A0"].clut_points == (5, 5, 5)
    assert lut_by_sig["B2A1"].has_clut is False and "无 CLUT" in lut_by_sig["B2A1"].label
    assert lut_by_sig["B2A2"].readable is False


def test_real_mit_fixtures_inspect_cleanly(cmyk_icc, rgb_icc, gray_icc):
    # RGB MIT fixture 结构完整通过
    rgb_res = inspect_and_validate(rgb_icc, filename="ibm-t61.icc")
    assert rgb_res["header"]["magic"] == "acsp"
    assert rgb_res["header"]["color_space"] == "RGB "
    assert rgb_res["validation"]["valid"] is True
    assert rgb_res["hdr"]["is_hdr"] is False

    # CMYK testbed fixture（512 KiB 截断文件）应如实报告 SIZE_MISMATCH / TAG_OUT_OF_RANGE，同时仍可解析已存 LUT
    cmyk_res = inspect_and_validate(cmyk_icc, filename="testbed_cmyk.icc")
    assert cmyk_res["header"]["color_space"] == "CMYK"
    assert cmyk_res["tag_count"] > 0
    assert len(cmyk_res["luts"]) > 0
    cmyk_codes = {it["code"] for it in cmyk_res["validation"]["issues"]}
    assert "SIZE_MISMATCH" in cmyk_codes

    # GRAY fixture 可正常解析头部与 tag
    gray_res = inspect_and_validate(gray_icc, filename="gray.icc")
    assert gray_res["header"]["color_space"] == "GRAY"
    assert gray_res["tag_count"] == 3

    # 标准规范 GRAY Monochrome（含 kTRC + D50）应全部通过 19 条校验
    mono_gray = build_synthetic_profile(
        version=0x04300000,
        device_class=b"mntr",
        color_space=b"GRAY",
        pcs=b"XYZ ",
        extra_tags={b"kTRC": _curv_payload(gamma=2.2)},
    )
    assert validate_bytes(mono_gray).valid is True


# ---------------------------------------------------------------------------
# 19-Rule Structural Validation & HDR Capability Detection
# ---------------------------------------------------------------------------


def test_validate_bytes_clean_and_mutated_rules():
    clean = build_synthetic_profile()
    rep = validate_bytes(clean)
    assert rep.valid is True
    assert rep.counts["error"] == 0
    assert rep.counts["warning"] == 0  # rTRC/gTRC/bTRC 共享区间不误报

    # 短文件 + 魔数错误
    short_rep = validate_bytes(b"tiny")
    assert short_rep.valid is False
    assert any(i.code == "HDR_SHORT_FILE" for i in short_rep.issues)

    # 尾部多余数据 + 保留区非零 + 非 D50 光源 + BAD_INTENT
    mut = bytearray(build_synthetic_profile(intent=9, illuminant=(0x00010000, 0x00010000, 0x00010000), reserved=b"\x01" + b"\x00" * 27))
    mut += b"\x00\x00\x00\x00"
    rep_mut = validate_bytes(bytes(mut))
    codes = {i.code for i in rep_mut.issues}
    assert rep_mut.valid is False
    assert {"BAD_INTENT", "ILLUMINANT_NOT_D50", "RESERVED_NOT_ZERO", "SIZE_MISMATCH"} <= codes

    # v2 内出现 v4 mAB + 截断 tag
    v2_mixed = build_synthetic_profile(
        version=0x02100000,
        extra_tags={
            b"A2B0": _mab_payload(b"mAB "),
            b"tech": b"sig \x00",  # < 12 字节截断
        },
    )
    rep_mix = validate_bytes(v2_mixed)
    mix_codes = {i.code for i in rep_mix.issues}
    assert "TAG_VERSION_MISMATCH" in mix_codes
    assert "TAG_TYPE_TRUNCATED" in mix_codes
    assert rep_mix.valid is False

    # v5-iccMAX 版本提示 INFO（不判 ERROR）
    v5_rep = validate_bytes(build_synthetic_profile(version=0x05000000))
    assert any(i.code == "VERSION_UNKNOWN" and i.severity == Severity.INFO for i in v5_rep.issues)


def test_hdr_capability_cicp_pq_hlg_adgc_hagc_and_malformed():
    # PQ + BT.2020
    pq_profile = build_synthetic_profile(version=0x04400000, with_cicp=(9, 16, 0, 1))
    pq_res = inspect_and_validate(pq_profile)
    assert pq_res["hdr"]["is_hdr"] is True
    assert pq_res["hdr"]["transfer_label"] == "PQ"
    assert pq_res["hdr"]["primaries_label"] == "BT.2020"
    assert pq_res["highlight_transfer"] == "pq"

    # HLG + P3-D65 + ADGC + HAGC 共存
    hlg_profile = build_synthetic_profile(
        version=0x04400000,
        with_cicp=(11, 18, 0, 1),
        extra_tags={b"ADGC": b"adgc" + b"\x00" * 16, b"HAGC": b"hagc" + b"\x00" * 16},
    )
    hlg_res = inspect_and_validate(hlg_profile)
    assert hlg_res["hdr"]["is_hdr"] is True
    assert hlg_res["hdr"]["transfer_label"] == "HLG"
    assert hlg_res["hdr"]["primaries_label"] == "P3-D65"
    assert hlg_res["hdr"]["has_adgc"] is True
    assert hlg_res["hdr"]["has_hagc"] is True
    assert any("superseded" in n for n in hlg_res["hdr"]["notes"])
    assert hlg_res["highlight_transfer"] == "hlg"

    # 畸形 cicp (<12B) 防御式不抛异常、不误判 HDR
    bad_cicp = build_synthetic_profile(version=0x04400000, extra_tags={b"cicp": b"cicp\x00\x00"})
    bad_res = inspect_and_validate(bad_cicp)
    assert bad_res["hdr"]["is_hdr"] is False
    assert bad_res["hdr"]["cicp"] is None
    assert any("malformed" in n for n in bad_res["hdr"]["notes"])

    # v5-iccMAX 也能识别 cicp / ADGC HDR 能力
    v5_hdr = build_synthetic_profile(version=0x05000000, with_cicp=(9, 16, 0, 1))
    v5_res = inspect_and_validate(v5_hdr)
    assert v5_res["version_family"] == "v5-iccMAX"
    assert v5_res["hdr"]["is_hdr"] is True
    assert v5_res["hdr"]["transfer_label"] == "PQ"


# ---------------------------------------------------------------------------
# HDR Transfer Math (ST 2084 PQ / BT.2100 HLG / sRGB / Gamma 2.2)
# ---------------------------------------------------------------------------


def test_pq_and_hlg_math_locked_to_spec():
    assert PQ_M1 == 2610 / 16384
    assert PQ_M2 == 2523 / 32
    assert PQ_C1 == PQ_C3 - PQ_C2 + 1.0
    assert pq_eotf(0.0) == pytest.approx(0.0, abs=1e-12)
    assert pq_eotf(0.5) == pytest.approx(92.25, abs=0.05)
    assert pq_eotf(1.0) == pytest.approx(PQ_MAX_NITS, abs=1e-6)

    grid = numpy.linspace(1e-4, 1.0, 257)
    assert float(numpy.max(numpy.abs(pq_oetf(pq_eotf(grid)) - grid))) < 1e-9

    assert HLG_B == pytest.approx(1.0 - 4.0 * HLG_A)
    assert HLG_C == pytest.approx(0.5 - HLG_A * numpy.log(4.0 * HLG_A))
    assert hlg_oetf(1.0 / 12.0) == pytest.approx(0.5, abs=1e-12)
    assert hlg_oetf(1.0) == pytest.approx(1.0, abs=1e-8)
    assert float(numpy.max(numpy.abs(hlg_inverse_oetf(hlg_oetf(grid)) - grid))) < 1e-12

    assert srgb_oetf(0.0031308) == pytest.approx(0.0031308 * 12.92, abs=1e-12)
    assert gamma22_oetf(0.5) == pytest.approx(0.5 ** (1.0 / 2.2), abs=1e-12)
    assert CICP_TO_TRANSFER == {16: "pq", 18: "hlg"}


def test_hdr_curve_points_payload_and_validation():
    for name in SUPPORTED_TRANSFERS:
        pts = transfer_curve_points(name, 65)
        assert len(pts) == 65
        assert pts[0][0] == pytest.approx(1e-4, abs=1e-9)
        assert pts[-1][0] == pytest.approx(1.0, abs=1e-12)
        assert all(b[0] > a[0] and b[1] >= a[1] for a, b in zip(pts, pts[1:]))

    payload = hdr_curves_payload(["pq", "hlg"], n=33)
    assert payload["n"] == 33
    assert [c["id"] for c in payload["curves"]] == ["pq", "hlg"]
    assert len(payload["reference_points"]) == 2
    assert reference_points()[0]["nits"] == pytest.approx(92.25, abs=0.05)

    with pytest.raises(HdrError):
        transfer_curve_points("unknown")
    with pytest.raises(HdrError):
        transfer_curve_points("pq", MIN_POINTS - 1)
    with pytest.raises(HdrError):
        transfer_curve_points("pq", MAX_POINTS + 1)
    with pytest.raises(HdrError):
        pq_oetf(-5.0)
    with pytest.raises(HdrError):
        pq_eotf(float("nan"))
