"""色彩工坊（Color Workshop）—— FastAPI 应用入口。

工程化特性（V0.13）：
- 统一版本与配置来源（``app.version`` / ``app.config``）；
- 请求追踪与可观测性中间件（``X-Request-ID``、``X-Process-Time-Ms``、结构化日志）；
- 基础安全响应头（``X-Content-Type-Options``、``X-Frame-Options``、``Referrer-Policy``）；
- 未捕获异常结构化兜底（附带 ``request_id``，避免客户端暴露内部堆栈）。
"""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .routers import (
    router_closed_loop,
    router_color_checker,
    router_convert,
    router_correction,
    router_delta_e,
    router_devices,
    router_displays,
    router_files,
    router_icc,
    router_measurements,
    router_passports,
    router_processes,
    router_qc,
    router_recipes,
    router_signoffs,
    router_spectral,
    router_system,
    router_visualization,
    router_workflow,
)
from .routers.integrity import router as router_integrity
from .version import APP_DESCRIPTION, APP_TITLE, __version__

_settings = get_settings()

logger = logging.getLogger("color_workshop")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    logger.addHandler(_handler)
logger.setLevel(getattr(logging, _settings.log_level, logging.INFO))

app = FastAPI(
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=__version__,
)

# 默认仅允许本机回环来源跨域，生产/局域网部署可通过 COLORFORGE_CORS_ORIGINS（逗号分隔）显式配置
if _settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(_settings.cors_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "Accept",
            "X-Requested-With",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID", "X-Process-Time-Ms", "Content-Disposition"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "Accept",
            "X-Requested-With",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID", "X-Process-Time-Ms", "Content-Disposition"],
    )


@app.middleware("http")
async def observability_and_security_middleware(request: Request, call_next):
    incoming_rid = (request.headers.get("X-Request-ID") or "").strip()
    request_id = incoming_rid[:64] if incoming_rid and incoming_rid.isascii() else uuid.uuid4().hex[:16]
    request.state.request_id = request_id
    started = time.perf_counter()

    response = await call_next(request)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.1f}"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")

    if request.url.path.startswith("/api/"):
        log_fn = logger.warning if response.status_code >= 500 else logger.debug
        log_fn(
            "%s %s -> %d (%.1fms) rid=%s",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            request_id,
        )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "") or uuid.uuid4().hex[:16]
    logger.exception("Unhandled server error rid=%s path=%s", request_id, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": {
                "code": "INTERNAL_ERROR",
                "message": "服务器内部错误，请查看服务端日志定位根因",
                "request_id": request_id,
            }
        },
        headers={
            "X-Request-ID": request_id,
            "X-Content-Type-Options": "nosniff",
        },
    )


# 注册所有路由
app.include_router(router_system)
app.include_router(router_processes)
app.include_router(router_recipes)
app.include_router(router_files)
app.include_router(router_qc)
app.include_router(router_signoffs)
app.include_router(router_displays)
app.include_router(router_passports)
app.include_router(router_spectral)
app.include_router(router_icc)
app.include_router(router_integrity)
app.include_router(router_devices)
app.include_router(router_measurements)
app.include_router(router_color_checker)
app.include_router(router_convert)
app.include_router(router_correction)
app.include_router(router_delta_e)
app.include_router(router_closed_loop)
app.include_router(router_visualization)
app.include_router(router_workflow)

# 静态文件（前端页面）
_static_dir = Path(__file__).parent.parent / "static"
if _static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


@app.get("/")
def root():
    return RedirectResponse(url="/static/index.html")


# 默认服务端口（可通过 COLORFORGE_PORT / COLORFORGE_HOST 覆盖）
DEFAULT_HOST = _settings.host
DEFAULT_PORT = _settings.port


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=DEFAULT_HOST, port=DEFAULT_PORT)
