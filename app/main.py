"""色彩管理闭环 AI 平台 —— FastAPI 应用入口。"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

from .routers import (
    router_devices,
    router_measurements,
    router_color_checker,
    router_convert,
    router_correction,
    router_delta_e,
    router_closed_loop,
    router_visualization,
    router_workflow,
    router_system,
    router_processes,
    router_recipes,
    router_files,
    router_qc,
    router_signoffs,
    router_displays,
    router_passports,
    router_spectral,
    router_icc,
)
from .routers.integrity import router as router_integrity

app = FastAPI(
    title="色彩工坊 · 工艺色彩证据平台",
    description="面向印前的数值优化与光谱证据闭环：测—析—校—验—迭代端到端自动化",
    version="0.12.0",
)

# 默认仅允许本机回环来源跨域，生产/局域网部署可通过 COLORFORGE_CORS_ORIGINS（逗号分隔）显式配置
_cors_env = os.environ.get("COLORFORGE_CORS_ORIGINS", "").strip()
if _cors_env:
    _allow_origins = [o.strip() for o in _cors_env.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allow_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept", "X-Requested-With"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept", "X-Requested-With"],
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
DEFAULT_HOST = os.environ.get("COLORFORGE_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("COLORFORGE_PORT", "2354"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=DEFAULT_HOST, port=DEFAULT_PORT)
