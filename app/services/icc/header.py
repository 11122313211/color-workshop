"""ICC profile 头部（128 字节）纯 struct 二进制解析（零第三方依赖）。

支持：
- ``ProfileVersion`` / ``ProfileHeader`` 不可变数据模型；
- ``parse_header``：128 字节头解析与魔数 ``acsp`` 校验；
- ``detect_version_family``：v2 / v4 / v5-iccMAX 版本族判定；
- 未知枚举签名原样保留，不丢失原始字段。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Final, Literal

from .errors import IccParseError

__all__ = [
    "HEADER_SIZE",
    "MAGIC",
    "DEVICE_CLASSES",
    "COLOR_SPACES",
    "PCS_SPACES",
    "PLATFORM_SIGS",
    "RENDERING_INTENTS",
    "ProfileVersion",
    "ProfileHeader",
    "parse_header",
    "detect_version_family",
]

HEADER_SIZE: Final[int] = 128
MAGIC: Final[bytes] = b"acsp"

DEVICE_CLASSES: Final[dict[str, str]] = {
    "scnr": "输入设备（扫描仪/相机）",
    "mntr": "显示设备",
    "prtr": "输出设备（打印机/印刷机）",
    "link": "设备链接 profile",
    "spac": "色彩空间转换 profile",
    "abst": "抽象 profile",
    "nmcl": "命名色彩 profile",
    "ictr": "输入设备（ICC.1 早期别名）",
    "nm": "命名色彩 profile（别名）",
}

COLOR_SPACES: Final[dict[str, str]] = {
    "XYZ ": "CIEXYZ",
    "Lab ": "CIELAB",
    "Luv ": "CIELUV",
    "Yxy ": "CIEYxy",
    "YCbr": "YCbCr",
    "RGB ": "RGB",
    "GRAY": "Gray",
    "HSV ": "HSV",
    "HLS ": "HLS",
    "CMYK": "CMYK",
    "CMY ": "CMY",
    "nMCL": "命名色彩",
}

PCS_SPACES: Final[dict[str, str]] = {
    "XYZ ": "CIEXYZ (D50)",
    "Lab ": "CIELAB (D50)",
}

PLATFORM_SIGS: Final[dict[str, str]] = {
    "APPL": "Apple Computer",
    "MSFT": "Microsoft",
    "SGI ": "Silicon Graphics",
    "SUNW": "Sun Microsystems",
    "\0\0\0\0": "（未指定）",
}

RENDERING_INTENTS: Final[dict[str, str]] = {
    "0": "感性（Perceptual）",
    "1": "相对比色（Relative Colorimetric）",
    "2": "饱和度（Saturation）",
    "3": "绝对比色（Absolute Colorimetric）",
}


def _sig_str(raw: bytes) -> str:
    """4 字节签名按 latin-1 逐字节映射，未知值原样保留。"""
    return raw.decode("latin-1")


def _s15_fixed16(value: int) -> float:
    """s15Fixed16 定点数 → float（保留 6 位小数）。"""
    return round(value / 65536.0, 6)


@dataclass(frozen=True, slots=True)
class ProfileVersion:
    """ICC 版本号（原始 uint32 与主/次/修订三元组并存）。"""

    major: int
    minor: int
    bugfix: int
    raw: int

    @property
    def label(self) -> str:
        return f"{self.major}.{self.minor}.{self.bugfix}"

    def as_json(self) -> dict[str, Any]:
        return {
            "major": self.major,
            "minor": self.minor,
            "bugfix": self.bugfix,
            "raw": self.raw,
            "label": self.label,
        }


@dataclass(frozen=True, slots=True)
class ProfileHeader:
    """ICC profile 头部 128 字节的全字段解析结果。"""

    size: int
    preferred_cmm: str
    version: ProfileVersion
    device_class: str
    color_space: str
    pcs: str
    date_time: str
    magic: str
    platform: str
    flags: int
    manufacturer: str
    model: str
    attributes: tuple[int, int]
    rendering_intent: int
    illuminant_xyz: tuple[float, float, float]
    creator: str
    profile_id: str
    reserved: bytes

    def as_json(self) -> dict[str, Any]:
        return {
            "size": self.size,
            "preferred_cmm": self.preferred_cmm,
            "version": self.version.as_json(),
            "device_class": self.device_class,
            "device_class_label": DEVICE_CLASSES.get(self.device_class, self.device_class),
            "color_space": self.color_space,
            "color_space_label": COLOR_SPACES.get(self.color_space, self.color_space.strip()),
            "pcs": self.pcs,
            "pcs_label": PCS_SPACES.get(self.pcs, self.pcs.strip()),
            "date_time": self.date_time,
            "magic": self.magic,
            "platform": self.platform,
            "platform_label": PLATFORM_SIGS.get(self.platform, self.platform),
            "flags": self.flags,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "attributes": list(self.attributes),
            "rendering_intent": self.rendering_intent,
            "rendering_intent_label": RENDERING_INTENTS.get(
                str(self.rendering_intent), f"未知 ({self.rendering_intent})"
            ),
            "illuminant_xyz": list(self.illuminant_xyz),
            "creator": self.creator,
            "profile_id": self.profile_id,
            "reserved": self.reserved.hex(),
        }


def parse_header(data: bytes) -> ProfileHeader:
    """解析 ICC profile 前 128 字节头部。"""
    if len(data) < HEADER_SIZE:
        raise IccParseError(
            f"数据长度 {len(data)} 字节，不足以容纳 {HEADER_SIZE} 字节的 ICC header",
            detail={"offset": 0, "expected": HEADER_SIZE, "actual": len(data)},
        )
    if data[36:40] != MAGIC:
        raise IccParseError(
            "不是 ICC profile：偏移 36 处魔数不是 'acsp'",
            detail={"offset": 36, "actual": data[36:40].hex()},
        )

    (size,) = struct.unpack_from(">I", data, 0)
    (version_raw,) = struct.unpack_from(">I", data, 8)
    version = ProfileVersion(
        major=(version_raw >> 24) & 0xFF,
        minor=(version_raw >> 20) & 0x0F,
        bugfix=(version_raw >> 16) & 0x0F,
        raw=version_raw,
    )
    year, month, day, hour, minute, second = struct.unpack_from(">6H", data, 24)
    (flags,) = struct.unpack_from(">I", data, 44)
    attr0, attr1 = struct.unpack_from(">II", data, 56)
    (rendering_intent,) = struct.unpack_from(">I", data, 64)
    ix, iy, iz = struct.unpack_from(">iii", data, 68)

    return ProfileHeader(
        size=size,
        preferred_cmm=_sig_str(data[4:8]),
        version=version,
        device_class=_sig_str(data[12:16]),
        color_space=_sig_str(data[16:20]),
        pcs=_sig_str(data[20:24]),
        date_time=f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}",
        magic=data[36:40].decode("ascii"),
        platform=_sig_str(data[40:44]),
        flags=flags,
        manufacturer=_sig_str(data[48:52]),
        model=_sig_str(data[52:56]),
        attributes=(attr0, attr1),
        rendering_intent=rendering_intent,
        illuminant_xyz=(_s15_fixed16(ix), _s15_fixed16(iy), _s15_fixed16(iz)),
        creator=_sig_str(data[80:84]),
        profile_id=data[84:100].hex(),
        reserved=bytes(data[100:128]),
    )


def detect_version_family(version: ProfileVersion) -> Literal["v2", "v4", "v5-iccMAX"]:
    """判定 profile 版本族（v2 / v4 / v5-iccMAX）。"""
    major = (version.raw >> 24) & 0xFF
    if major >= 5:
        return "v5-iccMAX"
    if major == 4:
        return "v4"
    return "v2"
