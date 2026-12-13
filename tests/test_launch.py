"""快启动路径（app.launcher / scripts/launch.py / app.cli）测试：
固定端口优先与冲突回退、跨进程单实例锁、IPv6、防 CWD 劫持、动态 DATA_DIR 与懒加载。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from app import launcher
from app.services.doctor import collect_doctor_report
from app.services.integrity import repair
from app.version import __version__


def test_bind_socket_dynamic_port_zero():
    sock, port = launcher.bind_socket("127.0.0.1", 0)
    try:
        assert isinstance(port, int) and port > 0
    finally:
        sock.close()


def test_bind_socket_with_fallback_prefers_default_and_falls_back(monkeypatch):
    # 先获取一个空闲端口作为测试默认端口，避免影响本机 2354
    probe_sock, free_port = launcher.bind_socket("127.0.0.1", 0)
    probe_sock.close()
    monkeypatch.setenv("COLORFORGE_PORT", str(free_port))

    # 1) 默认端口空闲时优先绑定该固定端口（保持浏览器 Origin 与 localStorage 稳定）
    s1, p1, fb1 = launcher.bind_socket_with_fallback("127.0.0.1", None)
    try:
        assert p1 == free_port
        assert fb1 is False

        # 2) 默认端口被占用时自动回退至空闲端口
        s2, p2, fb2 = launcher.bind_socket_with_fallback("127.0.0.1", None)
        try:
            assert fb2 is True
            assert p2 > 0 and p2 != free_port
        finally:
            s2.close()
    finally:
        s1.close()

    # 3) 显式传 0 直接分配随机端口，不触发回退提示
    s3, p3, fb3 = launcher.bind_socket_with_fallback("127.0.0.1", 0)
    try:
        assert p3 > 0
        assert fb3 is False
    finally:
        s3.close()


def test_bind_socket_ipv6_loopback_and_runtime_url(tmp_path):
    try:
        sock, port = launcher.bind_socket("::1", 0)
    except OSError:
        pytest.skip("当前环境不支持 IPv6 回环绑定")
    try:
        assert port > 0
        rt = launcher.write_runtime_info(tmp_path / "data", "::1", port)
        info = json.loads(rt.read_text(encoding="utf-8"))
        assert info["url"] == f"http://[::1]:{port}"
    finally:
        sock.close()


def test_runtime_info_write_stale_and_cleanup(tmp_path):
    data_dir = tmp_path / "data"
    # 指向已释放端口的陈旧记录应被判定失效并清理
    dead_sock, dead_port = launcher.bind_socket("127.0.0.1", 0)
    dead_sock.close()
    rt = launcher.write_runtime_info(data_dir, "127.0.0.1", dead_port)
    assert rt.exists()
    assert launcher.detect_running_instance(data_dir) is None
    assert not rt.exists()

    # PID/端口不匹配时不误删新记录
    launcher.write_runtime_info(data_dir, "127.0.0.1", 12345)
    launcher.remove_runtime_info(data_dir, pid=os.getpid() + 9999, port=12345)
    assert rt.exists()
    launcher.remove_runtime_info(data_dir, pid=os.getpid(), port=12345)
    assert not rt.exists()


def test_detect_running_instance_waits_for_starting_peer(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    launcher.write_runtime_info(data_dir, "127.0.0.1", 54321, state="starting")

    attempts = {"n": 0}

    def fake_health(url: str, timeout: float = 0.5):
        attempts["n"] += 1
        return {"status": "ok", "product": "色彩工坊"} if attempts["n"] >= 3 else None

    monkeypatch.setattr(launcher, "check_health", fake_health)
    info = launcher.detect_running_instance(data_dir, wait_starting=True, wait_timeout=2.0)
    assert info is not None
    assert info["port"] == 54321
    assert attempts["n"] >= 3


def test_open_ui_app_fallback_and_none(monkeypatch):
    opened = []
    monkeypatch.setattr(launcher, "find_app_browser", lambda: None)
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url, new=2: opened.append((url, new)) or True)

    assert launcher.open_ui("http://127.0.0.1:50000", mode="none") == "none"
    assert opened == []

    mode = launcher.open_ui("http://127.0.0.1:50000", mode="app")
    assert mode == "browser"
    assert opened == [("http://127.0.0.1:50000/", 2)]


def test_connect_host_for_wildcard_maps_to_loopback(tmp_path):
    assert launcher.connect_host_for("0.0.0.0") == "127.0.0.1"
    assert launcher.connect_host_for("::") == "127.0.0.1"
    assert launcher.connect_host_for("[::]") == "127.0.0.1"
    assert launcher.connect_host_for("") == "127.0.0.1"
    assert launcher.connect_host_for("127.0.0.1") == "127.0.0.1"

    rt = launcher.write_runtime_info(tmp_path / "data", "0.0.0.0", 23540)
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
    monkeypatch.setattr(launcher, "_no_proxy_opener", lambda: _FakeOpener({"status": "ok"}))
    assert launcher.check_health("http://127.0.0.1:50000") is None

    monkeypatch.setattr(
        launcher,
        "_no_proxy_opener",
        lambda: _FakeOpener({"status": "ok", "product": "other-app"}),
    )
    assert launcher.check_health("http://127.0.0.1:50000") is None

    # 匹配色彩工坊 product 标识才放行
    expected = {"status": "ok", "product": "色彩工坊 · 数值优化与光谱证据", "version": __version__}
    monkeypatch.setattr(launcher, "_no_proxy_opener", lambda: _FakeOpener(expected))
    assert launcher.check_health("http://127.0.0.1:50000") == expected


def test_wait_for_ready_and_open_calls_opener_on_health(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        launcher,
        "check_health",
        lambda url, timeout=0.3: {"status": "ok"} if url.endswith(":54321") else None,
    )
    stop_event = threading.Event()
    ok = launcher.wait_for_ready_and_open(
        "http://127.0.0.1:54321",
        mode="app",
        data_dir=tmp_path,
        stop_event=stop_event,
        opener=lambda url, mode: calls.append((url, mode)) or "app:msedge.exe",
        timeout=2.0,
    )
    assert ok is True
    assert calls == [("http://127.0.0.1:54321", "app")]


def test_cli_launch_immune_to_foreign_cwd_scripts_shadowing(tmp_path):
    """在含外来 scripts/launch.py 的目录运行 app.cli launch 时，不得被 CWD 劫持。"""
    decoy_dir = tmp_path / "scripts"
    decoy_dir.mkdir()
    (decoy_dir / "launch.py").write_text(
        "def run_launcher(argv=None):\n    raise RuntimeError('HIJACKED')\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(launcher.ROOT_DIR)
    res = subprocess.run(
        [sys.executable, "-m", "app.cli", "launch", "--help"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    assert res.returncode == 0
    assert "HIJACKED" not in res.stderr


def test_dynamic_data_dir_doctor_and_readonly_audit_no_side_effects(tmp_path):
    """传入显式 data_dir 时 doctor 与只读 audit 不得串库，也不得误建 processes/ 目录。"""
    isolated = tmp_path / "brand_new_data"
    rep = collect_doctor_report(data_dir=isolated)
    integ = next(c for c in rep["checks"] if c["id"] == "integrity")
    assert integ["detail"]["processes_active"] == 0
    assert not (isolated / "processes").exists()

    dry_dir = tmp_path / "strict_dry_run"
    dry_res = repair(dry_run=True, data_dir=dry_dir)
    assert dry_res["dry_run"] is True
    assert not dry_dir.exists()


def test_app_main_import_lazy_loads_heavy_scientific_libs():
    """导入 app.main 时不应同步拉起 colour-science / matplotlib / pandas，保障毫秒级冷启动。"""
    res = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, app.main; "
            "assert 'colour' not in sys.modules; "
            "assert 'matplotlib' not in sys.modules; "
            "assert 'pandas' not in sys.modules",
        ],
        cwd=str(launcher.ROOT_DIR),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res.returncode == 0, res.stderr


def test_launch_subprocess_preferred_port_and_concurrent_single_instance(tmp_path):
    """验证优先固定端口、极短间隔双击并发单实例复用，以及 scripts/launch.py 薄入口。"""
    probe_sock, preferred_port = launcher.bind_socket("127.0.0.1", 0)
    probe_sock.close()

    data_dir = tmp_path / "isolated_data"
    env = os.environ.copy()
    env["COLORFORGE_DATA_DIR"] = str(data_dir)
    env["COLORFORGE_PORT"] = str(preferred_port)

    proc1 = subprocess.Popen(
        [sys.executable, "-X", "utf8", "scripts/launch.py", "--mode", "none"],
        cwd=str(launcher.ROOT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    # 模拟用户极快双击：仅隔 50ms 并发拉起第二个实例
    time.sleep(0.05)
    proc2 = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "app.launcher", "--mode", "none"],
        cwd=str(launcher.ROOT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    rt_path = data_dir / launcher.RUNTIME_FILENAME
    try:
        # 两个进程中应恰有一个复用先发实例并退出 0，另一个持续服务
        deadline = time.monotonic() + 15.0
        reuser = None
        server_proc = None
        while time.monotonic() < deadline:
            r1 = proc1.poll()
            r2 = proc2.poll()
            if r1 is not None and r2 is None:
                reuser, server_proc = proc1, proc2
                break
            if r2 is not None and r1 is None:
                reuser, server_proc = proc2, proc1
                break
            if r1 is not None and r2 is not None:
                raise AssertionError(
                    f"两个启动进程都退出了: p1={r1} ({proc1.stderr.read()}), p2={r2} ({proc2.stderr.read()})"
                )
            time.sleep(0.08)

        assert reuser is not None and server_proc is not None, "并发双击未收敛为单实例"
        assert reuser.returncode == 0
        assert rt_path.exists()
        runtime = json.loads(rt_path.read_text(encoding="utf-8"))
        assert runtime["port"] == preferred_port
        assert launcher.check_health(runtime["url"], timeout=1.0) is not None

        # 验证静态首页含 CMYK 套准启动屏与反闪白脚本
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{runtime['url']}/static/index.html", timeout=2.0) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "cw-splash" in html and "cw-reg-mark" in html
    finally:
        for p in (proc1, proc2):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)
