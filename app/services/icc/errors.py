"""ICC 二进制解析与 HDR 计算异常层级（零第三方依赖）。"""

from __future__ import annotations

from typing import Any

__all__ = [
    "IccInspectError",
    "IccParseError",
    "HdrError",
]


class IccInspectError(Exception):
    """ICC 深度解析与校验层通用异常基类。"""

    code: str = "ICC_INSPECT_ERROR"

    def __init__(self, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.detail: dict[str, Any] = detail if detail is not None else {}


class IccParseError(IccInspectError):
    """ICC 二进制结构无法解析：长度不足 128 字节、魔数非 acsp、tag 表无法读取等。"""

    code = "ICC_PARSE"


class HdrError(IccInspectError):
    """HDR 传输特性计算参数错误（非有限值、负亮度、非法曲线名或采样点数越界）。"""

    code = "HDR_INVALID"
