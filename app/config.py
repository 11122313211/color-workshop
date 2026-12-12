"""集中式运行时配置解析与校验。

统一读取 ``COLORFORGE_*`` 环境变量，避免默认值与解析逻辑散落在入口、路由和脚本中。
所有路径解析均支持运行期动态重定向（测试隔离通过 ``COLORFORGE_DATA_DIR`` 生效）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 2354
DEFAULT_LOG_LEVEL = "INFO"
VALID_LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    cors_origins: tuple[str, ...]
    log_level: str


def resolve_data_dir(override: str | Path | None = None) -> Path:
    """解析运行时数据目录（显式参数 > COLORFORGE_DATA_DIR > 仓库 ./data）。"""
    if override is not None and str(override).strip():
        return Path(override).expanduser().resolve()
    env_dir = os.environ.get("COLORFORGE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (ROOT_DIR / "data").resolve()


def _parse_port(raw: str | None, default: int = DEFAULT_PORT) -> int:
    text = (raw or "").strip()
    if not text:
        return default
    try:
        port = int(text)
    except ValueError:
        return default
    return port if 1 <= port <= 65535 else default


def _parse_log_level(raw: str | None) -> str:
    level = (raw or DEFAULT_LOG_LEVEL).strip().upper()
    return level if level in VALID_LOG_LEVELS else DEFAULT_LOG_LEVEL


def get_settings() -> Settings:
    """读取当前环境快照并返回规范化配置对象。"""
    host = os.environ.get("COLORFORGE_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
    port = _parse_port(os.environ.get("COLORFORGE_PORT"), DEFAULT_PORT)
    data_dir = resolve_data_dir()
    cors_raw = os.environ.get("COLORFORGE_CORS_ORIGINS", "").strip()
    cors_origins = tuple(o.strip() for o in cors_raw.split(",") if o.strip()) if cors_raw else ()
    log_level = _parse_log_level(os.environ.get("COLORFORGE_LOG_LEVEL"))
    return Settings(
        host=host,
        port=port,
        data_dir=data_dir,
        cors_origins=cors_origins,
        log_level=log_level,
    )
