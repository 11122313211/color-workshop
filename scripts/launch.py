"""色彩工坊快启动脚本（薄包装入口，核心实现位于 ``app.launcher``）。

用法：
    python scripts/launch.py                 # 优先绑定默认端口（2354），冲突自动回退空闲端口 + 独立窗口
    python scripts/launch.py --port 0        # 强制系统分配随机空闲端口
    python scripts/launch.py --mode browser  # 使用系统默认浏览器打开标签页
    python scripts/launch.py --mode none     # 仅启动服务（不弹窗，适合脚本/调试）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.launcher import (  # noqa: E402, F401
    HEALTH_PRODUCT_MARKER,
    LAUNCH_LOCK_FILENAME,
    RUNTIME_FILENAME,
    bind_socket,
    bind_socket_with_fallback,
    build_parser,
    check_health,
    connect_host_for,
    detect_running_instance,
    find_app_browser,
    launch_lock_path,
    open_ui,
    remove_runtime_info,
    resolve_data_dir,
    run_launcher,
    runtime_file_path,
    wait_for_ready_and_open,
    write_runtime_info,
)

if __name__ == "__main__":
    raise SystemExit(run_launcher())
