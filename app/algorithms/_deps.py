"""重型色彩科学依赖（colour-science / coloraide / scipy）延迟加载与后台预热。

说明：
- ``colour-science`` 在 ``__init__.py`` 中会连带导入 ``colour.plotting``（及本机安装的
  ``matplotlib`` / ``pandas`` / ``scipy``），同步导入耗时约 1.2–1.4s；
- 将其收敛为按需延迟加载，并在 FastAPI ``lifespan`` 启动后由守护线程异步预热，
  使 Web 服务与前端外壳在 ~350–450ms 内即刻就绪，而不牺牲任何计算精度或首算延迟。
"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

logger = logging.getLogger("color_workshop")

_LOAD_LOCK = threading.Lock()
_WARMUP_LOCK = threading.Lock()
_WARMUP_STARTED = False
_ENGINE_READY = False

_colour_mod: Any = None
_coloraide_mod: Any = None
_scipy_erf: Any = None
_pchip_cls: Any = None


def get_colour() -> Any:
    """按需加载并缓存 ``colour`` 模块。"""
    global _colour_mod
    if _colour_mod is not None:
        return _colour_mod
    with _LOAD_LOCK:
        if _colour_mod is None:
            import colour  # noqa: PLC0415

            _colour_mod = colour
    return _colour_mod


def get_coloraide() -> Any:
    """按需加载并缓存 ``coloraide`` 模块。"""
    global _coloraide_mod
    if _coloraide_mod is not None:
        return _coloraide_mod
    with _LOAD_LOCK:
        if _coloraide_mod is None:
            import coloraide  # noqa: PLC0415

            _coloraide_mod = coloraide
    return _coloraide_mod


def get_scipy_erf() -> Any:
    """按需加载并缓存 ``scipy.special.erf``。"""
    global _scipy_erf
    if _scipy_erf is not None:
        return _scipy_erf
    with _LOAD_LOCK:
        if _scipy_erf is None:
            from scipy.special import erf  # noqa: PLC0415

            _scipy_erf = erf
    return _scipy_erf


def get_pchip() -> Any:
    """按需加载并缓存 ``scipy.interpolate.PchipInterpolator``。"""
    global _pchip_cls
    if _pchip_cls is not None:
        return _pchip_cls
    with _LOAD_LOCK:
        if _pchip_cls is None:
            from scipy.interpolate import PchipInterpolator  # noqa: PLC0415

            _pchip_cls = PchipInterpolator
    return _pchip_cls


def is_engine_ready() -> bool:
    """核心色彩科学依赖是否已载入内存。"""
    return _ENGINE_READY or ("colour" in sys.modules and "coloraide" in sys.modules)


def warmup_color_engine() -> None:
    """同步预热重型色彩科学模块（幂等）。"""
    global _ENGINE_READY
    if _ENGINE_READY:
        return
    try:
        get_colour()
        get_coloraide()
        get_scipy_erf()
        get_pchip()
        _ENGINE_READY = True
    except Exception:  # noqa: BLE001
        logger.warning("色彩科学引擎后台预热失败，将在首次请求时按需重试", exc_info=True)


def start_background_warmup() -> None:
    """启动单次守护线程预热（非阻塞，供 FastAPI lifespan 调用）。"""
    global _WARMUP_STARTED
    if is_engine_ready():
        return
    with _WARMUP_LOCK:
        if _WARMUP_STARTED or is_engine_ready():
            return
        _WARMUP_STARTED = True
        thread = threading.Thread(
            target=warmup_color_engine,
            name="color-engine-warmup",
            daemon=True,
        )
        thread.start()
