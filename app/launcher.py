"""色彩工坊快启动器核心：固定端口优先（冲突自动回退）、跨进程单实例锁与独立应用窗口。

用法：
    color-workshop launch                    # 优先绑定默认端口（2354），冲突自动回退空闲端口 + 独立窗口
    color-workshop launch --port 0           # 强制系统分配随机空闲端口
    color-workshop launch --mode browser     # 使用系统默认浏览器打开标签页
    color-workshop launch --mode none        # 仅启动服务（不弹窗，适合脚本/调试）
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

from .config import DEFAULT_HOST, DEFAULT_PORT, ROOT_DIR, get_settings, resolve_data_dir
from .services.filedb import interprocess_file_lock

RUNTIME_FILENAME = ".runtime.json"
LAUNCH_LOCK_FILENAME = ".launch.lock"
HEALTH_PRODUCT_MARKER = "色彩工坊"
_STARTING_GRACE_S = 15.0
_STARTING_WAIT_POLL_S = 0.08
_STARTING_WAIT_MAX_S = 6.0


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def runtime_file_path(data_dir: Path) -> Path:
    return Path(data_dir) / RUNTIME_FILENAME


def launch_lock_path(data_dir: Path) -> Path:
    return Path(data_dir) / LAUNCH_LOCK_FILENAME


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    # 绕过系统代理，避免本机回环地址请求被 VPN/代理软件拦截
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def connect_host_for(bind_host: str) -> str:
    """将通配监听地址转换为本机可探测/可打开的回环地址。"""
    host = (bind_host or "").strip()
    if host in ("", "0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    if host.startswith("[") and host.endswith("]"):
        return host[1:-1]
    return host


def _format_url_host(host: str) -> str:
    """格式化 URL 主机部分（IPv6 字面量自动加方括号）。"""
    clean = host.strip()
    if ":" in clean and not (clean.startswith("[") and clean.endswith("]")):
        return f"[{clean}]"
    return clean


def _is_pid_alive(pid: object) -> bool:
    """跨平台轻量判断目标 PID 是否仍存活（用于区分正在冷启的进程与已崩溃的僵尸锁）。"""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if pid_int == os.getpid():
        return True
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int
        )
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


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


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _atomic_write_json(path: Path, payload: dict) -> Path:
    """同目录临时文件 + os.replace 原子写入 JSON，杜绝半截读导致误删。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
            fh.flush()
        os.replace(tmp_path, path)
    except BaseException:
        _safe_unlink(tmp_path)
        raise
    return path


def detect_running_instance(
    data_dir: Path,
    *,
    wait_starting: bool = False,
    wait_timeout: float = _STARTING_WAIT_MAX_S,
) -> dict | None:
    """检测同一数据目录下是否已有存活实例；若记录已失效则顺带清理。

    当 ``wait_starting=True`` 且先发实例正处于 ``state="starting"`` 且 PID 存活时，
    短暂轮询等待其 ``/api/health`` 就绪，防止双击过快触发双开。
    """
    rt_path = runtime_file_path(data_dir)
    if not rt_path.exists():
        return None
    try:
        info = json.loads(rt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _safe_unlink(rt_path)
        return None

    if not isinstance(info, dict):
        _safe_unlink(rt_path)
        return None

    url = str(info.get("url") or "").strip()
    if not url:
        _safe_unlink(rt_path)
        return None

    if check_health(url, timeout=0.4) is not None:
        return info

    if (
        wait_starting
        and info.get("state") == "starting"
        and _is_pid_alive(info.get("pid"))
        and (time.time() - float(info.get("started_epoch") or 0.0)) < _STARTING_GRACE_S
    ):
        deadline = time.monotonic() + max(0.2, float(wait_timeout))
        while time.monotonic() < deadline and _is_pid_alive(info.get("pid")):
            if check_health(url, timeout=0.3) is not None:
                return info
            time.sleep(_STARTING_WAIT_POLL_S)
        # 若先发进程依然活着且未超时，保守返回避免双开；否则清理过期记录
        if _is_pid_alive(info.get("pid")):
            return info

    _safe_unlink(rt_path)
    return None


def write_runtime_info(
    data_dir: Path,
    host: str,
    port: int,
    *,
    state: str = "ready",
) -> Path:
    """原子记录当前活跃实例地址、状态与 PID，供重复点击时直接复用。"""
    rt_path = runtime_file_path(data_dir)
    connect_host = connect_host_for(host)
    url_host = _format_url_host(connect_host)
    payload = {
        "pid": os.getpid(),
        "host": host,
        "port": int(port),
        "url": f"http://{url_host}:{int(port)}",
        "state": state,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "started_epoch": round(time.time(), 3),
    }
    return _atomic_write_json(rt_path, payload)


def _mark_runtime_ready(data_dir: Path, host: str, port: int) -> None:
    """仅当记录仍属于当前进程时更新状态为 ready。"""
    rt_path = runtime_file_path(data_dir)
    if not rt_path.exists():
        return
    try:
        info = json.loads(rt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if info.get("pid") != os.getpid() or info.get("port") != int(port):
        return
    if info.get("state") != "ready":
        write_runtime_info(data_dir, host, port, state="ready")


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


def bind_socket(host: str, port: int = 0) -> tuple[socket.socket, int]:
    """绑定本地 TCP 套接字（支持 IPv4 与 IPv6）；port=0 时由系统自动分配空闲端口。"""
    raw_host = (host or "127.0.0.1").strip()
    clean_host = raw_host[1:-1] if raw_host.startswith("[") and raw_host.endswith("]") else raw_host
    port_int = int(port)

    is_ipv6 = ":" in clean_host
    family = socket.AF_INET6 if is_ipv6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if is_ipv6 and clean_host == "::":
            # 启用双栈监听，确保 127.0.0.1 与 [::1] 均可访问
            try:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except OSError:
                pass
        sock.bind((clean_host, port_int))
        sock.listen(128)
        actual_port = int(sock.getsockname()[1])
        return sock, actual_port
    except Exception:
        sock.close()
        raise


def bind_socket_with_fallback(
    host: str,
    preferred_port: int | None,
) -> tuple[socket.socket, int, bool]:
    """绑定端口；未显式指定端口时优先尝试默认固定端口，被占则自动回退空闲端口。

    返回 ``(sock, actual_port, fell_back)``：
    - ``preferred_port is None``：优先尝试 ``get_settings().port``（默认 2354），
      保持浏览器 Origin 与 localStorage 持久化稳定；被其他程序占用时自动回退 ``port=0``。
    - ``preferred_port`` 为显式整数（如 ``0`` 或 ``8080``）：严格按该端口绑定，不静默变更。
    """
    if preferred_port is not None:
        sock, actual = bind_socket(host, preferred_port)
        return sock, actual, False

    default_port = get_settings().port
    try:
        sock, actual = bind_socket(host, default_port)
        return sock, actual, False
    except OSError:
        sock, actual = bind_socket(host, 0)
        return sock, actual, True


def find_app_browser() -> str | None:
    """优先查找本机 Edge / Chrome / Chromium 可执行文件，用于无地址栏独立应用窗口。"""
    for cmd in (
        "msedge",
        "msedge.exe",
        "microsoft-edge",
        "chrome",
        "chrome.exe",
        "google-chrome",
        "chromium",
        "chromium-browser",
    ):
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
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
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
            popen_kw: dict = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if os.name == "nt":
                popen_kw["creationflags"] = (
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0)
                )
            try:
                subprocess.Popen([browser_exe, f"--app={target}"], **popen_kw)
                return f"app:{Path(browser_exe).name}"
            except OSError:
                pass

    webbrowser.open(target, new=2)
    return "browser"


def _print_banner(url: str, data_dir: Path, ui_desc: str, *, fallback_note: str = "") -> None:
    print("=" * 56)
    print("  色彩工坊（Color Workshop）已启动")
    print(f"  访问地址: {url}/")
    print(f"  接口文档: {url}/docs")
    print(f"  数据目录: {data_dir}")
    print(f"  打开方式: {ui_desc}")
    if fallback_note:
        print(f"  端口提示: {fallback_note}")
    print("  停止服务: 按 Ctrl+C 或直接关闭此窗口即可释放端口")
    print("=" * 56)


def wait_for_ready_and_open(
    url: str,
    *,
    mode: str,
    data_dir: Path,
    stop_event: threading.Event,
    host: str = DEFAULT_HOST,
    port: int | None = None,
    fallback_note: str = "",
    opener: Callable[[str, str], str] = open_ui,
    timeout: float = 20.0,
) -> bool:
    """等待本机服务就绪后自动拉起界面，避免刚启动时浏览器闪现连接失败。"""
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        if check_health(url, timeout=0.3) is not None:
            if port is not None:
                _mark_runtime_ready(data_dir, host, port)
            opened = opener(url, mode) if mode != "none" else "none"
            _print_banner(url, data_dir, opened, fallback_note=fallback_note)
            return True
        stop_event.wait(0.05)

    if not stop_event.is_set():
        print(
            f"[警告] 服务在 {timeout:.0f}s 内未通过健康检查（{url}/api/health），请检查上方报错日志。",
            file=sys.stderr,
        )
    return False


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="色彩工坊快速启动器（优先固定端口以保留浏览器设置，冲突时自动回退空闲端口）"
    )
    parser.add_argument(
        "--host",
        default=settings.host,
        help=f"监听地址（默认读取 COLORFORGE_HOST 或 {DEFAULT_HOST}）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"监听端口；省略时优先绑定 COLORFORGE_PORT/{DEFAULT_PORT} 并在被占用时自动回退空闲端口；传 0 强制随机空闲端口",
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
        help="服务与 Uvicorn 日志级别（默认 warning）",
    )
    parser.add_argument(
        "--new-instance",
        action="store_true",
        help="即使已有同数据目录实例在运行，也强制再启动一个新实例",
    )
    return parser


def run_launcher(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    args = build_parser().parse_args(argv)
    data_dir = resolve_data_dir(args.data_dir)
    os.environ["COLORFORGE_DATA_DIR"] = str(data_dir)
    os.environ.setdefault("COLORFORGE_LOG_LEVEL", args.log_level.upper())

    sock: socket.socket | None = None
    port: int | None = None
    fell_back = False
    wrote_runtime = False

    def _acquire_and_claim() -> tuple[dict | None, socket.socket | None, int | None, bool]:
        if not args.new_instance:
            existing = detect_running_instance(data_dir, wait_starting=True)
            if existing is not None:
                return existing, None, None, False
        bound_sock, actual_port, used_fallback = bind_socket_with_fallback(args.host, args.port)
        try:
            write_runtime_info(data_dir, args.host, actual_port, state="starting")
        except BaseException:
            try:
                bound_sock.close()
            except OSError:
                pass
            raise
        return None, bound_sock, actual_port, used_fallback

    try:
        if args.new_instance:
            existing, sock, port, fell_back = _acquire_and_claim()
        else:
            with interprocess_file_lock(launch_lock_path(data_dir), timeout=15.0):
                existing, sock, port, fell_back = _acquire_and_claim()
    except TimeoutError as exc:
        print(f"[错误] 等待启动互斥锁超时：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        target_port = args.port if args.port is not None else get_settings().port
        print(f"[错误] 无法绑定端口 {args.host}:{target_port}：{exc}", file=sys.stderr)
        return 1

    if existing is not None:
        url = str(existing["url"]).rstrip("/")
        print(f"[色彩工坊] 检测到服务已在运行（PID {existing.get('pid')}）：{url}/")
        if args.mode != "none":
            open_ui(url, args.mode)
        return 0

    assert sock is not None and port is not None
    wrote_runtime = True
    connect_host = connect_host_for(args.host)
    url = f"http://{_format_url_host(connect_host)}:{port}"
    fallback_note = (
        f"默认端口 {get_settings().port} 已被占用，已自动切换至 {port}"
        if fell_back
        else ""
    )
    print("[色彩工坊] 正在启动本地服务...")

    stop_event = threading.Event()
    ready_thread: threading.Thread | None = None
    exit_code = 0

    try:
        try:
            import uvicorn
            from .main import app
        except ModuleNotFoundError as exc:
            print(
                f"[错误] 缺少必需运行依赖（{exc.name}），请先执行：pip install -r requirements.txt",
                file=sys.stderr,
            )
            return 1
        except Exception as exc:  # noqa: BLE001
            print(f"[错误] 应用加载失败：{exc}", file=sys.stderr)
            return 1

        ready_thread = threading.Thread(
            target=wait_for_ready_and_open,
            kwargs={
                "url": url,
                "mode": args.mode,
                "data_dir": data_dir,
                "stop_event": stop_event,
                "host": args.host,
                "port": port,
                "fallback_note": fallback_note,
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
            if not getattr(server, "started", False):
                print("[错误] Web 服务未能完成启动，请查看上方错误输出。", file=sys.stderr)
                exit_code = 1
        except KeyboardInterrupt:
            pass
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
            exit_code = code
    finally:
        stop_event.set()
        if ready_thread is not None:
            ready_thread.join(timeout=1.0)
        if wrote_runtime and port is not None:
            remove_runtime_info(data_dir, pid=os.getpid(), port=port)
        try:
            sock.close()
        except OSError:
            pass
    return exit_code


__all__ = [
    "ROOT_DIR",
    "RUNTIME_FILENAME",
    "LAUNCH_LOCK_FILENAME",
    "HEALTH_PRODUCT_MARKER",
    "resolve_data_dir",
    "runtime_file_path",
    "launch_lock_path",
    "connect_host_for",
    "check_health",
    "detect_running_instance",
    "write_runtime_info",
    "remove_runtime_info",
    "bind_socket",
    "bind_socket_with_fallback",
    "find_app_browser",
    "open_ui",
    "wait_for_ready_and_open",
    "build_parser",
    "run_launcher",
]


if __name__ == "__main__":
    raise SystemExit(run_launcher())
