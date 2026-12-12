"""快启动脚本（scripts/launch.py）测试：空闲端口绑定、单实例复用与启动就绪。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from app.version import __version__
from scripts import launch


def test_bind_socket_dynamic_port_zero():
    sock, port = launch.bind_socket("127.0.0.1", 0)
    try:
        assert isinstance(port, int) and port > 0
    finally:
        sock.close()


def test_runtime_info_write_stale_and_cleanup(tmp_path):
    data_dir = tmp_path / "data"
    # 指向已释放端口的陈旧记录应被判定失效并清理
    dead_sock, dead_port = launch.bind_socket("127.0.0.1", 0)
    dead_sock.close()
    rt = launch.write_runtime_info(data_dir, "127.0.0.1", dead_port)
    assert rt.exists()
    assert launch.detect_running_instance(data_dir) is None
    assert not rt.exists()

    # PID/端口不匹配时不误删新记录
    launch.write_runtime_info(data_dir, "127.0.0.1", 12345)
    launch.remove_runtime_info(data_dir, pid=os.getpid() + 9999, port=12345)
    assert rt.exists()
    launch.remove_runtime_info(data_dir, pid=os.getpid(), port=12345)
    assert not rt.exists()


def test_open_ui_app_fallback_and_none(monkeypatch):
    opened = []
    monkeypatch.setattr(launch, "find_app_browser", lambda: None)
    monkeypatch.setattr(launch.webbrowser, "open", lambda url, new=2: opened.append((url, new)) or True)

    assert launch.open_ui("http://127.0.0.1:50000", mode="none") == "none"
    assert opened == []

    mode = launch.open_ui("http://127.0.0.1:50000", mode="app")
    assert mode == "browser"
    assert opened == [("http://127.0.0.1:50000/", 2)]


def test_connect_host_for_wildcard_maps_to_loopback(tmp_path):
    assert launch.connect_host_for("0.0.0.0") == "127.0.0.1"
    assert launch.connect_host_for("::") == "127.0.0.1"
    assert launch.connect_host_for("") == "127.0.0.1"
    assert launch.connect_host_for("127.0.0.1") == "127.0.0.1"

    rt = launch.write_runtime_info(tmp_path / "data", "0.0.0.0", 23540)
    info = json.loads(rt.read_text(encoding="utf-8"))
    assert info["host"] == "0.0.0.0"
    assert info["url"] == "http://127.0.0.1:23540"


def test_check_health_verifies_product_identity(monkeypatch):
    class _FakeResp:
        def __init__(self, payload: dict, status: int = 200):
            self._data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.status = status

        def read(self) -> bytes:
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeOpener:
        def __init__(self, payload: dict):
            self._payload = payload

        def open(self, req, timeout=0.5):
            return _FakeResp(self._payload)

    # 非色彩工坊服务即使返回 status=ok 也必须拒绝
    monkeypatch.setattr(launch, "_no_proxy_opener", lambda: _FakeOpener({"status": "ok"}))
    assert launch.check_health("http://127.0.0.1:50000") is None

    monkeypatch.setattr(
        launch,
        "_no_proxy_opener",
        lambda: _FakeOpener({"status": "ok", "product": "other-app"}),
    )
    assert launch.check_health("http://127.0.0.1:50000") is None

    # 匹配色彩工坊 product 标识才放行
    expected = {"status": "ok", "product": "色彩工坊 · 数值优化与光谱证据", "version": __version__}
    monkeypatch.setattr(launch, "_no_proxy_opener", lambda: _FakeOpener(expected))
    assert launch.check_health("http://127.0.0.1:50000") == expected


def test_wait_for_ready_and_open_calls_opener_on_health(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        launch,
        "check_health",
        lambda url, timeout=0.3: {"status": "ok"} if url.endswith(":54321") else None,
    )
    stop_event = threading.Event()
    ok = launch.wait_for_ready_and_open(
        "http://127.0.0.1:54321",
        mode="app",
        data_dir=tmp_path,
        stop_event=stop_event,
        opener=lambda url, mode: calls.append((url, mode)) or "app:msedge.exe",
        timeout=2.0,
    )
    assert ok is True
    assert calls == [("http://127.0.0.1:54321", "app")]


def test_launch_subprocess_dynamic_port_and_single_instance(tmp_path):
    data_dir = tmp_path / "isolated_data"
    env = os.environ.copy()
    env["COLORFORGE_DATA_DIR"] = str(data_dir)
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "scripts/launch.py", "--mode", "none"],
        cwd=str(launch.ROOT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    rt_path = data_dir / launch.RUNTIME_FILENAME
    try:
        deadline = time.monotonic() + 15.0
        runtime = None
        while time.monotonic() < deadline:
            assert proc.poll() is None, f"启动器提前退出: {proc.stderr.read()}"
            if rt_path.exists():
                try:
                    cand = json.loads(rt_path.read_text(encoding="utf-8"))
                    if launch.check_health(cand["url"], timeout=0.3) is not None:
                        runtime = cand
                        break
                except (OSError, ValueError, KeyError):
                    pass
            time.sleep(0.1)

        assert runtime is not None, "动态端口服务未在 15 秒内就绪"
        assert isinstance(runtime["port"], int) and runtime["port"] > 0

        # 同数据目录二次拉起应复用已有实例并立即退出 0
        second = subprocess.run(
            [sys.executable, "-X", "utf8", "scripts/launch.py", "--mode", "none"],
            cwd=str(launch.ROOT_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        assert second.returncode == 0
        assert runtime["url"] in second.stdout

        # 验证静态首页也可正常访问
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{runtime['url']}/static/index.html", timeout=2.0) as resp:
            assert resp.status == 200
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
