"""路由层。"""

from .color_engine import router as router_engine
from .displays import router as router_displays
from .files import router as router_files
from .icc import router as router_icc
from .main import (
    router_convert,
    router_delta_e,
    router_system,
    router_visualization,
)
from .processes import router as router_processes
from .qc import router as router_qc
from .recipes import router as router_recipes
from .spectral import router as router_spectral

__all__ = [
    "router_convert",
    "router_delta_e",
    "router_visualization",
    "router_system",
    "router_processes",
    "router_recipes",
    "router_files",
    "router_qc",
    "router_displays",
    "router_spectral",
    "router_icc",
    "router_engine",
]
