"""ICC profile 统一深度解析与结构体检入口（零第三方依赖）。"""

from __future__ import annotations

import hashlib
import math
import os
import pathlib
from dataclasses import dataclass
from typing import Any, BinaryIO, Final

from .errors import IccInspectError
from .header import ProfileHeader, detect_version_family, parse_header
from .tags import (
    Lut16Tag,
    Lut8Tag,
    LutAToBTag,
    RawTag,
    TagTableEntry,
    decode_tag,
    get_profile_description,
    parse_tag_table,
)
from .validate import HdrCapability, ValidationReport, hdr_capability, validate_bytes

__all__ = [
    "LutDetection",
    "ProfileInfo",
    "detect_luts",
    "load_profile",
    "inspect_file",
    "inspect_and_validate",
]


class _IccIoError(IccInspectError):
    code = "ICC_IO"


_LUT_TAG_ORDER: Final[tuple[str, ...]] = ("A2B0", "A2B1", "A2B2", "B2A0", "B2A1", "B2A2")
_LUT_INTENTS: Final[dict[int, str]] = {0: "perceptual", 1: "colorimetric", 2: "saturation"}


@dataclass(frozen=True, slots=True)
class LutDetection:
    """单个变换 tag（A2B*/B2A*）的 LUT 结构与精度摘要。"""

    signature: str
    direction: str
    intent: str | None
    type_sig: str
    readable: bool
    table_bits: int | None
    input_channels: int | None
    output_channels: int | None
    has_clut: bool
    clut_points: tuple[int, ...] | None
    clut_total: int | None
    input_table_entries: int | None
    output_table_entries: int | None
    label: str

    def as_json(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "direction": self.direction,
            "intent": self.intent,
            "type_sig": self.type_sig,
            "readable": self.readable,
            "table_bits": self.table_bits,
            "input_channels": self.input_channels,
            "output_channels": self.output_channels,
            "has_clut": self.has_clut,
            "clut_points": list(self.clut_points) if self.clut_points is not None else None,
            "clut_total": self.clut_total,
            "input_table_entries": self.input_table_entries,
            "output_table_entries": self.output_table_entries,
            "label": self.label,
        }


def _grid_label(points: tuple[int, ...] | None) -> str | None:
    if not points:
        return None
    return "×".join(str(p) for p in points)


def _detect_one_lut(signature: str, value: object) -> LutDetection:
    direction = "device_to_pcs" if signature.startswith("A2B") else "pcs_to_device"
    intent = _LUT_INTENTS.get(int(signature[-1])) if signature[-1].isdigit() else None
    common: dict[str, Any] = {
        "signature": signature,
        "direction": direction,
        "intent": intent,
        "type_sig": getattr(value, "type_sig", "") or type(value).__name__,
        "readable": False,
        "table_bits": None,
        "input_channels": None,
        "output_channels": None,
        "has_clut": False,
        "clut_points": None,
        "clut_total": None,
        "input_table_entries": None,
        "output_table_entries": None,
    }
    if isinstance(value, RawTag):
        return LutDetection(label=f"无法解析（类型 {common['type_sig'] or '未知'}）", **common)

    common["readable"] = True
    if isinstance(value, (Lut8Tag, Lut16Tag)):
        grid = value.clut_points
        in_ch, out_ch = value.input_channels, value.output_channels
        bits = 8 if isinstance(value, Lut8Tag) else 16
        in_entries = 256 if isinstance(value, Lut8Tag) else value.input_entries
        out_entries = 256 if isinstance(value, Lut8Tag) else value.output_entries
        clut_total = len(value.clut)
        grid_str = _grid_label((grid,) * in_ch if in_ch and grid else None)
        clut_part = f"CLUT {grid_str}" if grid_str else "CLUT 网格不可读"
        common.update(
            type_sig="mft1" if isinstance(value, Lut8Tag) else "mft2",
            table_bits=bits,
            input_channels=in_ch,
            output_channels=out_ch,
            has_clut=True,
            clut_points=(grid,) * in_ch if in_ch else None,
            clut_total=clut_total,
            input_table_entries=in_entries,
            output_table_entries=out_entries,
        )
        common["label"] = f"{bits}-bit {clut_part}（{in_ch}→{out_ch}）"
        return LutDetection(**common)

    if isinstance(value, LutAToBTag):
        common.update(
            type_sig="mAB " if value.kind == "AtoB" else "mBA ",
            input_channels=value.input_channels,
            output_channels=value.output_channels,
            has_clut=value.has_clut,
            clut_points=value.clut_points,
            clut_total=(math.prod(value.clut_points) * value.output_channels)
            if value.clut_points
            else None,
            table_bits=value.clut_precision,
        )
        grid_str = _grid_label(value.clut_points)
        if not value.has_clut:
            common["label"] = f"无 CLUT（矩阵/曲线变换，{value.input_channels}→{value.output_channels}）"
        elif value.clut_precision is not None:
            common["label"] = (
                f"{value.clut_precision}-bit CLUT {grid_str}（{value.input_channels}→{value.output_channels}）"
            )
        else:
            common["label"] = f"CLUT {grid_str}（{value.input_channels}→{value.output_channels}，精度未知）"
        return LutDetection(**common)

    common["label"] = f"非 LUT 类型（{type(value).__name__}）"
    return LutDetection(**common)


def detect_luts(tag_values: dict[str, object]) -> tuple[LutDetection, ...]:
    """检测全部变换 LUT（A2B0-2 / B2A0-2）并汇总精度。"""
    return tuple(
        _detect_one_lut(sig, tag_values[sig]) for sig in _LUT_TAG_ORDER if sig in tag_values
    )


@dataclass(frozen=True, slots=True)
class ProfileInfo:
    """profile 全量二进制解析汇总。"""

    path: str | None
    file_size: int
    header: ProfileHeader
    tag_table: tuple[TagTableEntry, ...]
    tag_values: dict[str, object]
    description: str
    hdr: HdrCapability
    version_family: str
    luts: tuple[LutDetection, ...] = ()

    def as_json(self, *, include_tag_values: bool = False) -> dict[str, Any]:
        tags_brief: list[dict[str, Any]] = []
        for entry in self.tag_table:
            val = self.tag_values.get(entry.signature)
            type_sig = ""
            if isinstance(val, RawTag):
                type_sig = val.type_sig
            elif val is not None:
                type_sig = type(val).__name__
            tags_brief.append({
                "signature": entry.signature,
                "offset": entry.offset,
                "size": entry.size,
                "type_label": type_sig,
            })

        out: dict[str, Any] = {
            "path": self.path,
            "file_size": self.file_size,
            "header": self.header.as_json(),
            "tag_count": len(self.tag_table),
            "tag_table": tags_brief,
            "description": self.description,
            "hdr": self.hdr.as_json(),
            "luts": [lut.as_json() for lut in self.luts],
            "version_family": self.version_family,
        }
        if include_tag_values:
            out["tag_values"] = {sig: value.as_json() for sig, value in self.tag_values.items()}
        return out


def _read_source(source: bytes | str | os.PathLike[str] | BinaryIO) -> tuple[str | None, bytes]:
    if isinstance(source, (bytes, bytearray, memoryview)):
        return None, bytes(source)
    if isinstance(source, (str, os.PathLike)):
        path = pathlib.Path(source)
        try:
            return str(path), path.read_bytes()
        except OSError as exc:
            raise _IccIoError(
                f"无法读取 profile 文件: {path}（{exc.strerror or exc}）",
                detail={"path": str(path), "errno": exc.errno},
            ) from exc
    if hasattr(source, "read"):
        data = source.read()
        if not isinstance(data, (bytes, bytearray)):
            raise _IccIoError("文件对象 read() 未返回 bytes", detail={"type": type(data).__name__})
        return None, bytes(data)
    raise _IccIoError(
        f"不支持的 profile 来源类型: {type(source).__name__}",
        detail={"type": type(source).__name__},
    )


def load_profile(source: bytes | str | os.PathLike[str] | BinaryIO) -> ProfileInfo:
    """统一解析入口：bytes / 路径 / 文件对象 → :class:`ProfileInfo`。"""
    source_path, data = _read_source(source)
    header = parse_header(data)
    family = detect_version_family(header.version)
    entries = parse_tag_table(data)

    if family == "v5-iccMAX":
        # v5-iccMAX 仅识别头、tag 表与 cicp/ADGC/HAGC 存在性，不深解私有 tag
        tag_values: dict[str, object] = {}
        for entry in entries:
            if entry.signature in ("cicp", "ADGC", "HAGC", "desc", "mluc"):
                tag_values[entry.signature] = decode_tag(data, entry)
    else:
        tag_values = {entry.signature: decode_tag(data, entry) for entry in entries}

    description = get_profile_description(data, entries)
    hdr = hdr_capability(tag_values, header)
    luts = detect_luts(tag_values)

    return ProfileInfo(
        path=source_path,
        file_size=len(data),
        header=header,
        tag_table=entries,
        tag_values=tag_values,
        description=description,
        hdr=hdr,
        luts=luts,
        version_family=family,
    )


def inspect_file(path: str | os.PathLike[str]) -> ProfileInfo:
    return load_profile(path)


def inspect_and_validate(data: bytes, *, filename: str = "") -> dict[str, Any]:
    """一次完成二进制解析 + 19 条结构校验 + LUT 摘要 + HDR 检测，返回 API 友好字典。"""
    info = load_profile(data)
    report: ValidationReport = validate_bytes(data)
    sha256 = hashlib.sha256(data).hexdigest()

    # 提取推荐高亮的 HDR 曲线键（供前端在 PQ/HLG 对比图上自动高亮）
    highlight_transfer: str | None = None
    if info.hdr.transfer_label == "PQ":
        highlight_transfer = "pq"
    elif info.hdr.transfer_label == "HLG":
        highlight_transfer = "hlg"

    return {
        "filename": filename or None,
        "sha256": sha256,
        **info.as_json(include_tag_values=False),
        "validation": report.as_json(),
        "highlight_transfer": highlight_transfer,
    }
