"""ICC tag 表与常用 tag 类型纯 struct 解码（零第三方依赖）。

防御式设计：单个未知或损坏 tag 一律降级为 :class:`RawTag`，永不因单 tag 异常
中断整体解析；兼容 v4 的 ``desc`` tag 使用 ``mluc`` 编码以及旧版写入器 quirk。
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from .errors import IccParseError

__all__ = [
    "TagTableEntry",
    "RawTag",
    "DescTag",
    "TextTag",
    "MlucTag",
    "XyzTag",
    "SignatureTag",
    "CurveTag",
    "ParaTag",
    "Lut8Tag",
    "Lut16Tag",
    "LutAToBTag",
    "TAG_TYPE_DECODERS",
    "TAG_TYPE_MIN_SIZES",
    "parse_tag_table",
    "decode_tag",
    "get_profile_description",
]

logger = logging.getLogger("color_workshop.icc.tags")

_TAG_COUNT_OFFSET: Final[int] = 128
_TAG_TABLE_OFFSET: Final[int] = 132
_TAG_ENTRY_SIZE: Final[int] = 12

#: 各类型签名解码所需的最小数据长度（validate 规则 18 TAG_TYPE_TRUNCATED 依据）。
TAG_TYPE_MIN_SIZES: Final[dict[str, int]] = {
    "desc": 12,
    "mluc": 16,
    "text": 9,
    "XYZ ": 20,
    "curv": 12,
    "para": 12,
    "sig ": 12,
    "mft1": 48,
    "mft2": 52,
    "mAB ": 32,
    "mBA ": 32,
}

_PARA_PARAM_COUNT: Final[dict[int, int]] = {0: 1, 1: 3, 2: 4, 3: 5, 4: 7}


def _s15_fixed16(value: int) -> float:
    return round(value / 65536.0, 6)


@dataclass(frozen=True, slots=True)
class TagTableEntry:
    """tag 表项（signature / offset / size）。"""

    signature: str
    offset: int
    size: int

    def as_json(self) -> dict[str, Any]:
        return {"signature": self.signature, "offset": self.offset, "size": self.size}


@dataclass(frozen=True, slots=True)
class RawTag:
    """未知/未实现/损坏类型的 tag 原始字节。"""

    type_sig: str
    data: bytes

    def as_json(self) -> dict[str, Any]:
        return {"type_sig": self.type_sig, "data": self.data.hex()}


@dataclass(frozen=True, slots=True)
class DescTag:
    """textDescriptionType（'desc'，v2 常用）。"""

    ascii_text: str
    unicode_text: str | None
    mac_desc: str | None

    def as_json(self) -> dict[str, Any]:
        return {
            "ascii_text": self.ascii_text,
            "unicode_text": self.unicode_text,
            "mac_desc": self.mac_desc,
        }


@dataclass(frozen=True, slots=True)
class TextTag:
    """TextType（'text'，7-bit ASCII，尾部 NUL 结束）。"""

    text: str

    def as_json(self) -> dict[str, Any]:
        return {"text": self.text}


@dataclass(frozen=True, slots=True)
class MlucTag:
    """multiLocalizedUnicodeType（'mluc'，v4 常用）。"""

    records: tuple[tuple[str, str, str], ...]

    def as_json(self) -> dict[str, Any]:
        return {"records": [list(rec) for rec in self.records]}


@dataclass(frozen=True, slots=True)
class XyzTag:
    """XYZType（'XYZ '）：n 组 s15Fixed16 三元组（wtpt/rXYZ/lumi 等）。"""

    values: tuple[tuple[float, float, float], ...]

    def as_json(self) -> dict[str, Any]:
        return {"values": [list(v) for v in self.values]}


@dataclass(frozen=True, slots=True)
class SignatureTag:
    """SignatureType（'sig '）：4 字符签名。"""

    signature: str

    def as_json(self) -> dict[str, Any]:
        return {"signature": self.signature}


@dataclass(frozen=True, slots=True)
class CurveTag:
    """CurveType（'curv'）：count=0 恒等；count=1 gamma；count>1 线性化表。"""

    count: int
    gamma: float | None
    values: tuple[float, ...] | None

    def as_json(self) -> dict[str, Any]:
        values = list(self.values) if self.values is not None else None
        return {"count": self.count, "gamma": self.gamma, "values": values}


@dataclass(frozen=True, slots=True)
class ParaTag:
    """ParametricCurveType（'para'，v4）。"""

    function_type: int
    params: tuple[float, ...]

    def as_json(self) -> dict[str, Any]:
        return {"function_type": self.function_type, "params": list(self.params)}


@dataclass(frozen=True, slots=True)
class Lut8Tag:
    """lut8Type（'mft1'）结构字段。"""

    input_channels: int
    output_channels: int
    clut_points: int
    matrix: tuple[float, ...]
    input_table: tuple[int, ...]
    clut: tuple[int, ...]
    output_table: tuple[int, ...]

    def as_json(self) -> dict[str, Any]:
        return {
            "input_channels": self.input_channels,
            "output_channels": self.output_channels,
            "clut_points": self.clut_points,
            "matrix": list(self.matrix),
            "input_table": list(self.input_table),
            "clut": list(self.clut),
            "output_table": list(self.output_table),
        }


@dataclass(frozen=True, slots=True)
class Lut16Tag:
    """lut16Type（'mft2'）结构字段。"""

    input_channels: int
    output_channels: int
    clut_points: int
    input_entries: int
    output_entries: int
    matrix: tuple[float, ...]
    input_table: tuple[int, ...]
    clut: tuple[int, ...]
    output_table: tuple[int, ...]

    def as_json(self) -> dict[str, Any]:
        return {
            "input_channels": self.input_channels,
            "output_channels": self.output_channels,
            "clut_points": self.clut_points,
            "input_entries": self.input_entries,
            "output_entries": self.output_entries,
            "matrix": list(self.matrix),
            "input_table": list(self.input_table),
            "clut": list(self.clut),
            "output_table": list(self.output_table),
        }


@dataclass(frozen=True, slots=True)
class LutAToBTag:
    """lutAtoBType / lutBtoAType（'mAB '/'mBA '，v4）结构摘要与完整浮点评估载荷。"""

    kind: str
    input_channels: int
    output_channels: int
    has_b_curves: bool
    has_matrix: bool
    has_m_curves: bool
    has_clut: bool
    has_a_curves: bool
    clut_points: tuple[int, ...] | None
    element_types: tuple[str, ...]
    clut_precision: int | None = None
    b_curves: tuple[CurveTag | ParaTag, ...] = ()
    m_curves: tuple[CurveTag | ParaTag, ...] = ()
    a_curves: tuple[CurveTag | ParaTag, ...] = ()
    matrix: tuple[float, ...] | None = None
    clut: tuple[int, ...] | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "input_channels": self.input_channels,
            "output_channels": self.output_channels,
            "has_b_curves": self.has_b_curves,
            "has_matrix": self.has_matrix,
            "has_m_curves": self.has_m_curves,
            "has_clut": self.has_clut,
            "has_a_curves": self.has_a_curves,
            "clut_points": list(self.clut_points) if self.clut_points is not None else None,
            "clut_precision": self.clut_precision,
            "element_types": list(self.element_types),
        }


def _decode_desc_unicode(raw: bytes) -> str | None:
    if not raw:
        return None
    raw = raw.rstrip(b"\x00")
    if not raw:
        return None
    if all(0x20 <= b <= 0x7E for b in raw):
        return raw.decode("ascii")
    text = raw.decode("utf-16-be", errors="replace").rstrip("\x00")
    return text or None


def parse_desc(chunk: bytes) -> DescTag:
    """textDescriptionType（'desc'）解码（兼容旧版写入器布局差异）。"""
    if len(chunk) < 12:
        raise ValueError(f"desc 数据不足：{len(chunk)} < 12")
    (ascii_count,) = struct.unpack_from(">I", chunk, 8)
    ascii_count = min(ascii_count, max(0, len(chunk) - 12))
    ascii_text = chunk[12 : 12 + ascii_count].decode("ascii", errors="replace").rstrip("\x00")
    pos = 12 + ascii_count
    unicode_text: str | None = None
    mac_desc: str | None = None
    if pos + 12 <= len(chunk):
        _lang, _script, uni_count = struct.unpack_from(">III", chunk, pos)
        str_pos = pos + 12
        if not (0 <= uni_count <= len(chunk) - str_pos):
            legacy_count = struct.unpack_from(">I", chunk, pos + 7)[0] if pos + 11 <= len(chunk) else 0
            if 0 < legacy_count <= len(chunk) - (pos + 11):
                uni_count = legacy_count
                str_pos = pos + 11
            else:
                uni_count = 0
        if uni_count > 0:
            unicode_text = _decode_desc_unicode(chunk[str_pos : str_pos + uni_count])
            mac_pos = str_pos + uni_count
        else:
            mac_pos = pos + 12
        if mac_pos + 2 <= len(chunk):
            mac_count = chunk[mac_pos + 1]
            mac_count = min(mac_count, max(0, len(chunk) - mac_pos - 2))
            mac_raw = chunk[mac_pos + 2 : mac_pos + 2 + mac_count]
            mac_text = mac_raw.decode("latin-1", errors="replace").rstrip("\x00")
            mac_desc = mac_text or None
    return DescTag(ascii_text=ascii_text, unicode_text=unicode_text, mac_desc=mac_desc)


def parse_mluc(chunk: bytes) -> MlucTag:
    """multiLocalizedUnicodeType（'mluc'）解码（兼容标准 ICC v4 12B 记录布局与旧布局）。"""
    if len(chunk) < 16:
        raise ValueError(f"mluc 数据不足：{len(chunk)} < 16")
    count, record_size = struct.unpack_from(">II", chunk, 8)
    if count == 0:
        return MlucTag(records=())
    if record_size < 12:
        raise ValueError(f"mluc 记录尺寸非法：{record_size}")
    capacity = max(0, (len(chunk) - 16) // record_size)
    if count > capacity:
        count = capacity
    records: list[tuple[str, str, str]] = []
    for i in range(count):
        base = 16 + i * record_size
        # 标准 ICC v4 mluc 记录：[0:2]=lang, [2:4]=country, [4:8]=str_len, [8:12]=str_off
        lang_raw = chunk[base : base + 2]
        country_raw = chunk[base + 2 : base + 4]
        std_len, std_off = struct.unpack_from(">II", chunk, base + 4)
        is_std = (
            all(0x20 <= b <= 0x7E for b in lang_raw + country_raw)
            and std_len >= 2
            and std_off >= 16 + count * record_size
            and std_off + std_len <= len(chunk)
        )
        if is_std:
            lang = lang_raw.decode("ascii", errors="replace")
            country = country_raw.decode("ascii", errors="replace")
            text = chunk[std_off : std_off + std_len].decode("utf-16-be", errors="replace").rstrip("\x00")
            records.append((lang, country, text))
            continue

        # 兼容旧测试布局：[0:4]=str_len, [4:8]=str_off, payload 前 4 字节为 lang+country
        str_len, str_off = struct.unpack_from(">II", chunk, base)
        if str_len < 4 or str_off + str_len > len(chunk):
            continue
        rec = chunk[str_off : str_off + str_len]
        lang = rec[0:2].decode("ascii", errors="replace")
        script = rec[2:4].decode("ascii", errors="replace")
        text = rec[4:].decode("utf-16-be", errors="replace").rstrip("\x00")
        records.append((lang, script, text))
    return MlucTag(records=tuple(records))


def parse_text(chunk: bytes) -> TextTag:
    if len(chunk) < 9:
        raise ValueError(f"text 数据不足：{len(chunk)} < 9")
    raw = chunk[8:]
    nul = raw.find(b"\x00")
    if nul >= 0:
        raw = raw[:nul]
    return TextTag(text=raw.decode("ascii", errors="replace"))


def parse_xyz(chunk: bytes) -> XyzTag:
    if len(chunk) < 8:
        raise ValueError(f"XYZ 数据不足：{len(chunk)} < 8")
    n = max(0, (len(chunk) - 8) // 12)
    values = []
    for i in range(n):
        x, y, z = struct.unpack_from(">iii", chunk, 8 + i * 12)
        values.append((_s15_fixed16(x), _s15_fixed16(y), _s15_fixed16(z)))
    return XyzTag(values=tuple(values))


def parse_curv(chunk: bytes) -> CurveTag:
    if len(chunk) < 12:
        raise ValueError(f"curv 数据不足：{len(chunk)} < 12")
    (count,) = struct.unpack_from(">I", chunk, 8)
    if count == 0:
        return CurveTag(count=0, gamma=1.0, values=None)
    available = max(0, (len(chunk) - 12) // 2)
    if count == 1:
        if available < 1:
            raise ValueError("curv count=1 但 gamma 值缺失")
        (v,) = struct.unpack_from(">H", chunk, 12)
        return CurveTag(count=1, gamma=round(v / 256.0, 6), values=None)
    n = min(count, available)
    values = tuple(struct.unpack_from(">H", chunk, 12 + 2 * i)[0] / 65535.0 for i in range(n))
    return CurveTag(count=count, gamma=None, values=values)


def parse_para(chunk: bytes) -> ParaTag:
    if len(chunk) < 12:
        raise ValueError(f"para 数据不足：{len(chunk)} < 12")
    (ftype,) = struct.unpack_from(">H", chunk, 8)
    n = _PARA_PARAM_COUNT.get(ftype)
    if n is None:
        raise ValueError(f"para functionType {ftype} 未知")
    n = min(n, max(0, (len(chunk) - 12) // 4))
    params = tuple(_s15_fixed16(v) for v in struct.unpack_from(f">{n}i", chunk, 12))
    return ParaTag(function_type=ftype, params=params)


def parse_sig(chunk: bytes) -> SignatureTag:
    if len(chunk) < 12:
        raise ValueError(f"sig 数据不足：{len(chunk)} < 12")
    return SignatureTag(signature=chunk[8:12].decode("latin-1", errors="replace"))


def parse_mft1(chunk: bytes) -> Lut8Tag:
    if len(chunk) < 48:
        raise ValueError(f"mft1 数据不足：{len(chunk)} < 48")
    in_ch, out_ch, grid = chunk[8], chunk[9], chunk[10]
    matrix = tuple(_s15_fixed16(v) for v in struct.unpack_from(">9i", chunk, 12))
    n_clut = (grid**in_ch if in_ch else 0) * out_ch
    needed = 48 + in_ch * 256 + n_clut + out_ch * 256
    if len(chunk) < needed:
        raise ValueError(f"mft1 结构不完整：需要 {needed} 字节，实际 {len(chunk)}")
    pos = 48
    input_table = tuple(chunk[pos : pos + in_ch * 256])
    pos += in_ch * 256
    clut = tuple(chunk[pos : pos + n_clut])
    pos += n_clut
    output_table = tuple(chunk[pos : pos + out_ch * 256])
    return Lut8Tag(
        input_channels=in_ch,
        output_channels=out_ch,
        clut_points=grid,
        matrix=matrix,
        input_table=input_table,
        clut=clut,
        output_table=output_table,
    )


def parse_mft2(chunk: bytes) -> Lut16Tag:
    if len(chunk) < 52:
        raise ValueError(f"mft2 数据不足：{len(chunk)} < 52")
    in_ch, out_ch, grid = chunk[8], chunk[9], chunk[10]
    matrix = tuple(_s15_fixed16(v) for v in struct.unpack_from(">9i", chunk, 12))
    in_entries, out_entries = struct.unpack_from(">HH", chunk, 48)
    n_clut = (grid**in_ch if in_ch else 0) * out_ch
    needed = 52 + (in_ch * in_entries + n_clut + out_ch * out_entries) * 2
    if len(chunk) < needed:
        raise ValueError(f"mft2 结构不完整：需要 {needed} 字节，实际 {len(chunk)}")
    pos = 52
    input_table = struct.unpack_from(f">{in_ch * in_entries}H", chunk, pos)
    pos += in_ch * in_entries * 2
    clut = struct.unpack_from(f">{n_clut}H", chunk, pos)
    pos += n_clut * 2
    output_table = struct.unpack_from(f">{out_ch * out_entries}H", chunk, pos)
    return Lut16Tag(
        input_channels=in_ch,
        output_channels=out_ch,
        clut_points=grid,
        input_entries=in_entries,
        output_entries=out_entries,
        matrix=matrix,
        input_table=input_table,
        clut=clut,
        output_table=output_table,
    )


def _parse_embedded_curves(chunk: bytes, offset: int, count: int) -> tuple[CurveTag | ParaTag, ...]:
    """解析 mAB/mBA 内部连续 4 字节对齐的 curv / para 曲线序列。"""
    if offset <= 0 or count <= 0 or offset >= len(chunk):
        return ()
    curves: list[CurveTag | ParaTag] = []
    pos = offset
    for _ in range(count):
        if pos + 12 > len(chunk):
            return ()
        sig = chunk[pos : pos + 4]
        if sig == b"curv":
            (n_entries,) = struct.unpack_from(">I", chunk, pos + 8)
            raw_len = 12 + 2 * n_entries
            if pos + raw_len > len(chunk):
                return ()
            curves.append(parse_curv(chunk[pos : pos + raw_len]))
            pos += (raw_len + 3) & ~3
        elif sig == b"para":
            (ftype,) = struct.unpack_from(">H", chunk, pos + 8)
            n_params = _PARA_PARAM_COUNT.get(ftype)
            if n_params is None:
                return ()
            raw_len = 12 + 4 * n_params
            if pos + raw_len > len(chunk):
                return ()
            curves.append(parse_para(chunk[pos : pos + raw_len]))
            pos += (raw_len + 3) & ~3
        else:
            return ()
    return tuple(curves)


def parse_mab(chunk: bytes) -> LutAToBTag:
    if len(chunk) < 32:
        raise ValueError(f"mAB/mBA 数据不足：{len(chunk)} < 32")
    type_sig = chunk[0:4].decode("latin-1", errors="replace")
    kind = "AtoB" if type_sig == "mAB " else "BtoA"
    in_ch, out_ch = chunk[8], chunk[9]
    b_off, mat_off, m_off, clut_off, a_off = struct.unpack_from(">5I", chunk, 12)
    has_b, has_matrix, has_m, has_clut, has_a = (
        off != 0 for off in (b_off, mat_off, m_off, clut_off, a_off)
    )

    clut_points: tuple[int, ...] | None = None
    clut_precision: int | None = None
    clut_data: tuple[int, ...] | None = None
    if has_clut and clut_off + in_ch <= len(chunk):
        clut_points = tuple(chunk[clut_off : clut_off + in_ch])
        # ICC.1:2022 Clause 10.10: CLUT 头固定 20 字节（16B grid + 1B precision + 3B pad）
        if clut_off + 20 <= len(chunk) and chunk[clut_off + 16] in (1, 2):
            clut_precision = 8 if chunk[clut_off + 16] == 1 else 16
            data_start = clut_off + 20
        elif clut_off + in_ch + 1 <= len(chunk) and chunk[clut_off + in_ch] in (1, 2):
            # 兼容精简测试片段布局（紧跟 in_ch 后的精度字节）
            clut_precision = 8 if chunk[clut_off + in_ch] == 1 else 16
            data_start = clut_off + 20
        else:
            data_start = clut_off + 20

        if clut_precision in (8, 16) and clut_points and all(p >= 1 for p in clut_points):
            n_entries = 1
            for p in clut_points:
                n_entries *= p
            n_entries *= out_ch
            elem_bytes = 1 if clut_precision == 8 else 2
            if data_start + n_entries * elem_bytes <= len(chunk):
                if clut_precision == 8:
                    clut_data = tuple(chunk[data_start : data_start + n_entries])
                else:
                    clut_data = struct.unpack_from(f">{n_entries}H", chunk, data_start)

    matrix_vals: tuple[float, ...] | None = None
    if has_matrix and mat_off + 48 <= len(chunk):
        matrix_vals = tuple(_s15_fixed16(v) for v in struct.unpack_from(">12i", chunk, mat_off))

    # mAB: A(in_ch) -> CLUT -> M(out_ch) -> Matrix -> B(out_ch)
    # mBA: B(in_ch) -> Matrix -> M(in_ch) -> CLUT -> A(out_ch)
    b_count = out_ch if kind == "AtoB" else in_ch
    m_count = out_ch if kind == "AtoB" else in_ch
    a_count = in_ch if kind == "AtoB" else out_ch
    b_curves = _parse_embedded_curves(chunk, b_off, b_count) if has_b else ()
    m_curves = _parse_embedded_curves(chunk, m_off, m_count) if has_m else ()
    a_curves = _parse_embedded_curves(chunk, a_off, a_count) if has_a else ()

    element_types: list[str] = []
    for role, present, off in (
        ("B", has_b, b_off),
        ("matrix", has_matrix, mat_off),
        ("M", has_m, m_off),
        ("clut", has_clut, clut_off),
        ("A", has_a, a_off),
    ):
        if not present:
            continue
        if role in ("matrix", "clut"):
            element_types.append(role)
        elif off + 4 <= len(chunk):
            element_types.append(chunk[off : off + 4].decode("latin-1", errors="replace").rstrip("\x00 "))
        else:
            element_types.append("?")
    return LutAToBTag(
        kind=kind,
        input_channels=in_ch,
        output_channels=out_ch,
        has_b_curves=has_b,
        has_matrix=has_matrix,
        has_m_curves=has_m,
        has_clut=has_clut,
        has_a_curves=has_a,
        clut_points=clut_points,
        clut_precision=clut_precision,
        element_types=tuple(element_types),
        b_curves=b_curves,
        m_curves=m_curves,
        a_curves=a_curves,
        matrix=matrix_vals,
        clut=clut_data,
    )


TAG_TYPE_DECODERS: Final[dict[str, Callable[[bytes], object]]] = {
    "desc": parse_desc,
    "mluc": parse_mluc,
    "text": parse_text,
    "XYZ ": parse_xyz,
    "curv": parse_curv,
    "para": parse_para,
    "sig ": parse_sig,
    "mft1": parse_mft1,
    "mft2": parse_mft2,
    "mAB ": parse_mab,
    "mBA ": parse_mab,
}


def parse_tag_table(data: bytes) -> tuple[TagTableEntry, ...]:
    """解析偏移 128 起的 tag count 与表项，越界项跳过交由 validate 报告。"""
    if len(data) < _TAG_TABLE_OFFSET:
        raise IccParseError(
            f"数据长度 {len(data)} 字节，不足 132 字节，无法读取 tag count",
            detail={"offset": _TAG_COUNT_OFFSET, "actual": len(data)},
        )
    (count,) = struct.unpack_from(">I", data, _TAG_COUNT_OFFSET)
    limit = len(data) // _TAG_ENTRY_SIZE + 2
    if count > limit:
        count = limit
    entries: list[TagTableEntry] = []
    for i in range(count):
        base = _TAG_TABLE_OFFSET + i * _TAG_ENTRY_SIZE
        if base + _TAG_ENTRY_SIZE > len(data):
            break
        sig_raw, offset, size = struct.unpack_from(">4sII", data, base)
        entry = TagTableEntry(
            signature=sig_raw.decode("latin-1", errors="replace"),
            offset=offset,
            size=size,
        )
        if entry.offset + entry.size > len(data):
            continue
        entries.append(entry)
    return tuple(entries)


def decode_tag(data: bytes, entry: TagTableEntry) -> object:
    """按类型签名解码单个 tag，失败或未知类型降级为 RawTag。"""
    if entry.offset < 0 or entry.size < 4 or entry.offset + entry.size > len(data):
        return RawTag(type_sig="", data=b"")
    chunk = data[entry.offset : entry.offset + entry.size]
    type_sig = chunk[:4].decode("latin-1", errors="replace")
    decoder = TAG_TYPE_DECODERS.get(type_sig)
    if decoder is None:
        return RawTag(type_sig=type_sig, data=chunk)
    try:
        return decoder(chunk)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tag %r（类型 %r）解码失败，降级为 RawTag：%s", entry.signature, type_sig, exc)
        return RawTag(type_sig=type_sig, data=chunk)


def _pick_mluc_text(tag: MlucTag) -> str:
    if not tag.records:
        return ""
    for lang, script in (("zh", "CN"), ("zh", None), ("en", None)):
        for rec_lang, rec_script, rec_text in tag.records:
            if rec_lang == lang and (script is None or rec_script == script):
                if rec_text.strip():
                    return rec_text.strip()
    return tag.records[0][2].strip()


def get_profile_description(data: bytes, entries: tuple[TagTableEntry, ...]) -> str:
    """提取 profile 描述：desc（兼容 v2 DescTag 与 v4 MlucTag）→ mluc → header.model。"""
    by_sig: dict[str, TagTableEntry] = {}
    for entry in entries:
        by_sig.setdefault(entry.signature, entry)

    desc_entry = by_sig.get("desc")
    if desc_entry is not None:
        value = decode_tag(data, desc_entry)
        if isinstance(value, DescTag):
            text = value.ascii_text.strip()
            if text:
                return text
            if value.unicode_text and value.unicode_text.strip():
                return value.unicode_text.strip()
        elif isinstance(value, MlucTag):
            text = _pick_mluc_text(value)
            if text:
                return text

    mluc_entry = by_sig.get("mluc")
    if mluc_entry is not None:
        value = decode_tag(data, mluc_entry)
        if isinstance(value, MlucTag):
            text = _pick_mluc_text(value)
            if text:
                return text

    model = data[52:56].decode("latin-1", errors="replace").strip("\x00 ").strip()
    return model or "<unnamed>"
