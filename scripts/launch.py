"""色彩工坊快启动入口：自动申请空闲端口（port=0）并拉起独立应用窗口。

用法：
    python scripts/launch.py                 # 自动分配空闲端口 + Edge/Chrome 应用窗口
    python scripts/launch.py --mode browser  # 使用系统默认浏览器打开标签页
    python scripts/launch.py --mode none     # 仅启动服务（不弹窗，适合脚本/调试）
    python scripts/launch.py --port 2354     # 指定固定端口（默认 0=系统空闲端口）
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

ROOT_DIR = Path(__file__).resolve().parent.parent
RUNTIME_FILENAME = ".runtime.json"
HEALTH_PRODUCT_MARKER = "色彩工坊"

# 确保无论从哪个工作目录启动，都能导入项目根目录下的 app 包
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    """解析运行时数据目录（优先参数，其次 COLORFORGE_DATA_DIR，默认仓库 data/）。"""
    if data_dir is not None and str(data_dir).strip():
        return Path(data_dir).expanduser().resolve()
    env_dir = os.environ.get("COLORFORGE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (ROOT_DIR / "data").resolve()


def runtime_file_path(data_dir: Path) -> Path:
    return data_dir / RUNTIME_FILENAME


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    # 绕过系统代理，避免本机回环地址请求被 VPN/代理软件拦截
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def connect_host_for(bind_host: str) -> str:
    """将通配监听地址转换为本机可探测/可打开的回环地址。"""
    host = (bind_host or "").strip()
    if host in ("", "0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    return host


def check_health(base_url: str, timeout: float = 0.5) -> dict | None:
    """探测 /api/health，仅当确认是色彩工坊服务且状态正常时返回响应体。"""
    url = f"{base_url.rstrip('/')}/api/health"
    req = urllib.request.Request(url, method="GET")
    try:
        with _no_proxy_opener().open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
            if (
                isinstance(payload, dict)
                and payload.get("status") == "ok"
                and HEALTH_PRODUCT_MARKER in str(payload.get("product") or "")
            ):
                return payload
    except (OSError, urllib.error.URLError, ValueError):
        return None
    return None


def detect_running_instance(data_dir: Path) -> dict | None:
    """检测同一数据目录下是否已有存活实例；若记录已失效则顺带清理。"""
    rt_path = runtime_file_path(data_dir)
    if not rt_path.exists():
        return None
    try:
        info = json.loads(rt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _safe_unlink(rt_path)
        return None

    url = str(info.get("url") or "").strip()
    if not url:
        _safe_unlink(rt_path)
        return None

    if check_health(url, timeout=0.4) is not None:
        return info

    _safe_unlink(rt_path)
    return None


def write_runtime_info(data_dir: Path, host: str, port: int) -> Path:
    """记录当前活跃实例地址与 PID，供重复点击时直接复用。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    rt_path = runtime_file_path(data_dir)
    connect_host = connect_host_for(host)
    payload = {
        "pid": os.getpid(),
        "host": host,
        "port": int(port),
        "url": f"http://{connect_host}:{int(port)}",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    rt_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return rt_path


def remove_runtime_info(data_dir: Path, pid: int | None = None, port: int | None = None) -> None:
    """仅当记录仍属于当前实例时清理运行锁文件，避免误删新实例记录。"""
    rt_path = runtime_file_path(data_dir)
    if not rt_path.exists():
        return
    if pid is not None or port is not None:
        try:
            info = json.loads(rt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _safe_unlink(rt_path)
            return
        if pid is not None and info.get("pid") != pid:
            return
        if port is not None and info.get("port") != port:
            return
    _safe_unlink(rt_path)


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def bind_socket(host: str, port: int = 0) -> tuple[socket.socket, int]:
    """绑定本地 TCP 套接字；port=0 时由系统自动分配空闲端口并避免 TOCTOU 竞争。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        sock.listen(128)
        actual_port = int(sock.getsockname()[1])
        return sock, actual_port
    except Exception:
        sock.close()
        raise


def find_app_browser() -> str | None:
    """优先查找本机 Edge / Chrome 可执行文件，用于无地址栏的独立应用窗口。"""
    for cmd in ("msedge", "msedge.exe", "chrome", "chrome.exe"):
        found = shutil.which(cmd)
        if found:
            return found

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(local_app) / r"Microsoft\Edge\Application\msedge.exe" if local_app else None,
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(local_app) / r"Google\Chrome\Application\chrome.exe" if local_app else None,
    ]
    for path in candidates:
        if path is not None and path.is_file():
            return str(path)
    return None


def open_ui(url: str, mode: str = "app") -> str:
    """按指定模式打开界面；若无独立应用浏览器则自动退回默认浏览器。"""
    target = f"{url.rstrip('/')}/"
    if mode == "none":
        return "none"

    if mode == "app":
        browser_exe = find_app_browser()
        if browser_exe:
            try:
                subprocess.Popen(
                    [browser_exe, f"--app={target}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return f"app:{Path(browser_exe).name}"
            except OSError:
                pass

    webbrowser.open(target, new=2)
    return "browser"


def _print_banner(url: str, data_dir: Path, ui_desc: str) -> None:
    print("=" * 56)
    print("  色彩工坊（Color Workshop）已启动")
    print(f"  访问地址: {url}/")
    print(f"  接口文档: {url}/docs")
    print(f"  数据目录: {data_dir}")
    print(f"  打开方式: {ui_desc}")
    print("  停止服务: 按 Ctrl+C 或直接关闭此窗口即可释放端口")
    print("=" * 56)


def wait_for_ready_and_open(
    url: str,
    *,
    mode: str,
    data_dir: Path,
    stop_event: threading.Event,
    opener: Callable[[str, str], str] = open_ui,
    timeout: float = 20.0,
) -> bool:
    """等待本机服务就绪后自动拉起界面，避免刚启动时浏览器闪现连接失败。"""
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        if check_health(url, timeout=0.3) is not None:
            opened = opener(url, mode) if mode != "none" else "none"
            _print_banner(url, data_dir, opened)
            return True
        stop_event.wait(0.08)
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="色彩工坊快速启动器（动态空闲端口）")
    parser.add_argument(
        "--host",
        default=os.environ.get("COLORFORGE_HOST", "127.0.0.1"),
        help="监听地址（默认 127.0.0.1）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="监听端口；默认 0 表示由系统自动分配空闲端口",
    )
    parser.add_argument(
        "--mode",
        choices=("app", "browser", "none"),
        default="app",
        help="界面打开方式：app（独立窗口，默认）/ browser（默认浏览器标签）/ none（仅后台）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="指定运行时数据目录（默认读取 COLORFORGE_DATA_DIR 或 ./data）",
    )
    parser.add_argument(
        "--log-level",
        default="warning",
        choices=("critical", "error", "warning", "info", "debug"),
        help="Uvicorn 日志级别（默认 warning）",
    )
    parser.add_argument(
        "--new-instance",
        action="store_true",
        help="即使已有同数据目录实例在运行，也强制再启动一个新实例",
    )
    return parser


def run_launcher(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = resolve_data_dir(args.data_dir)
    os.environ["COLORFORGE_DATA_DIR"] = str(data_dir)

    if not args.new_instance:
        existing = detect_running_instance(data_dir)
        if existing is not None:
            url = str(existing["url"]).rstrip("/")
            print(f"[色彩工坊] 检测到服务已在运行（PID {existing.get('pid')}）：{url}/")
            if args.mode != "none":
                open_ui(url, args.mode)
            return 0

    try:
        sock, port = bind_socket(args.host, args.port)
    except OSError as exc:
        print(f"[错误] 无法绑定端口 {args.host}:{args.port}：{exc}", file=sys.stderr)
        return 1

    connect_host = connect_host_for(args.host)
    url = f"http://{connect_host}:{port}"
    print("[色彩工坊] 正在加载色彩引擎与服务...")

    import uvicorn
    from app.main import app

    write_runtime_info(data_dir, args.host, port)
    stop_event = threading.Event()
    ready_thread = threading.Thread(
        target=wait_for_ready_and_open,
        kwargs={
            "url": url,
            "mode": args.mode,
            "data_dir": data_dir,
            "stop_event": stop_event,
        },
        daemon=True,
    )
    ready_thread.start()

    config = uvicorn.Config(
        app,
        host=args.host,
        port=port,
        log_level=args.log_level,
    )
    server = uvicorn.Server(config)

    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        ready_thread.join(timeout=1.0)
        remove_runtime_info(data_dir, pid=os.getpid(), port=port)
        try:
            sock.close()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(run_launcher())
