"""V0.13 工程化底座专项测试。

覆盖：
- 单一版本真理源与前端/FastAPI/健康检查一致性；
- 集中式配置解析与非法环境值降级；
- 可观测性与安全响应头（X-Request-ID / X-Process-Time-Ms / nosniff / X-Frame-Options）；
- 跨进程文件锁（重入安全 + 多进程并发写入不丢数据）；
- 环境自诊断 API（/api/doctor）与 CLI（color-workshop doctor / inspect-icc / audit）；
- 原子数据快照备份、易失文件排除、篡改检测与 Zip Slip 防护。
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from app import __version__
from app.cli import main as cli_main
from app.config import DEFAULT_HOST, DEFAULT_PORT, get_settings
from app.main import app as fastapi_app
from app.services.backup import (
    create_backup_archive,
    create_backup_bytes,
    verify_backup_archive,
)
from app.services.filedb import JsonStore, interprocess_file_lock


# ---------- 1. 单一版本源与集中配置 ----------


def test_version_single_source_of_truth(api_client):
    root = Path(__file__).resolve().parents[1]
    assert __version__ == "0.15.0"
    assert fastapi_app.version == __version__
    health = api_client.get("/api/health").json()
    assert health["version"] == __version__
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    assert f"v{__version__}" in html
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert f"v{__version__}" in readme
    assert not (root / "pytest.ini").exists(), "pytest 配置应统一归口在 pyproject.toml，避免重复配置静默覆盖"
    main_js = (root / "static" / "js" / "main.js").read_text(encoding="utf-8")
    assert "DOCTOR_CHECK_LABELS[c.id]" in main_js


def test_config_handles_invalid_env_gracefully(monkeypatch):
    monkeypatch.setenv("COLORFORGE_PORT", "not-a-port")
    monkeypatch.setenv("COLORFORGE_LOG_LEVEL", "INVALID_LVL")
    monkeypatch.setenv("COLORFORGE_CORS_ORIGINS", "http://a.local, http://b.local")
    s = get_settings()
    assert s.host == DEFAULT_HOST
    assert s.port == DEFAULT_PORT
    assert s.log_level == "INFO"
    assert s.cors_origins == ("http://a.local", "http://b.local")


# ---------- 2. 可观测性与安全响应头 ----------


@pytest.mark.api
def test_observability_and_security_headers(api_client):
    r = api_client.get("/api/health", headers={"X-Request-ID": "req-test-123"})
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID") == "req-test-123"
    assert float(r.headers["X-Process-Time-Ms"]) >= 0.0
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert r.headers.get("Referrer-Policy") == "no-referrer"

    # 未传入 X-Request-ID 时自动生成
    r2 = api_client.get("/api/health")
    assert len(r2.headers.get("X-Request-ID", "")) >= 8


# ---------- 3. 跨进程文件锁 ----------


def test_interprocess_file_lock_reentrant_same_thread(tmp_path):
    target = tmp_path / "reentrant.json"
    with interprocess_file_lock(target):
        with interprocess_file_lock(target):
            store = JsonStore(target)
            store.put("k", {"ok": True})
    assert JsonStore(target).get("k") == {"ok": True}


def test_jsonstore_multiprocess_concurrent_writes(tmp_path):
    """多个独立 Python 子进程并发写入同一 JsonStore，不得丢键或损坏 JSON。"""
    db_path = tmp_path / "mp_store.json"
    root = Path(__file__).resolve().parents[1]
    script = (
        "import sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(root)!r}); "
        "from app.services.filedb import JsonStore; "
        "st = JsonStore(Path(sys.argv[1])); "
        "wid = int(sys.argv[2]); "
        "[st.put(f'p{wid}_i{i}', {'w': wid, 'i': i}) for i in range(6)]"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", script, str(db_path), str(w)])
        for w in range(4)
    ]
    codes = [p.wait(timeout=30) for p in procs]
    assert codes == [0, 0, 0, 0]

    data = JsonStore(db_path).all()
    assert len(data) == 24
    for w in range(4):
        for i in range(6):
            assert data[f"p{w}_i{i}"] == {"w": w, "i": i}


# ---------- 4. 环境自诊断（API + CLI） ----------


@pytest.mark.api
def test_doctor_api_and_cli(api_client, capsys):
    r = api_client.get("/api/doctor")
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == __version__
    assert body["verdict"] in ("PASS", "WARN")
    check_ids = {c["id"] for c in body["checks"]}
    assert {"python", "dependencies", "littlecms", "data_dir", "integrity", "external_tools"} <= check_ids

    rc = cli_main(["doctor", "--json"])
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["version"] == __version__
    assert captured["verdict"] in ("PASS", "WARN")


def test_cli_inspect_icc_and_audit(tmp_path, rgb_icc, cmyk_icc, capsys):
    # 结构完好的 RGB profile 应返回退出码 0
    rgb_path = tmp_path / "valid_rgb.icc"
    rgb_path.write_bytes(rgb_icc)
    rc_ok = cli_main(["inspect-icc", str(rgb_path)])
    assert rc_ok == 0
    rep_ok = json.loads(capsys.readouterr().out)
    assert rep_ok["validation"]["valid"] is True
    assert rep_ok["header"]["color_space"].strip() == "RGB"

    # 截断测试 profile（testbed_cmyk.icc header.size > 实测长度）应检出 SIZE_MISMATCH 并返回退出码 1
    cmyk_path = tmp_path / "truncated_cmyk.icc"
    cmyk_path.write_bytes(cmyk_icc)
    rc_bad = cli_main(["inspect-icc", str(cmyk_path)])
    assert rc_bad == 1
    rep_bad = json.loads(capsys.readouterr().out)
    assert rep_bad["validation"]["valid"] is False
    assert rep_bad["header"]["color_space"].strip() == "CMYK"

    rc2 = cli_main(["audit", "--dry-run"])
    assert rc2 == 0
    aud = json.loads(capsys.readouterr().out)
    assert aud["dry_run"] is True
    assert aud["applied"] is False


# ---------- 5. 数据快照备份与防篡改验真 ----------


@pytest.mark.api
def test_backup_excludes_volatile_and_verifies_tampering(tmp_path, api_client, capsys):
    src_dir = tmp_path / "data"
    src_dir.mkdir()
    (src_dir / "processes.json").write_text('{"p1": {"name": "A"}}', encoding="utf-8")
    (src_dir / ".runtime.json").write_text('{"pid": 1}', encoding="utf-8")
    (src_dir / ".processes.json.lock").write_text("0", encoding="utf-8")
    (src_dir / "foo.tmp").write_text("temp", encoding="utf-8")
    (src_dir / "bad.json.corrupt-123").write_text("{", encoding="utf-8")

    zip_bytes, summary = create_backup_bytes(data_dir=src_dir)
    assert summary["file_count"] == 1
    assert [f["path"] for f in summary["files"]] == ["data/processes.json"]

    ok_res = verify_backup_archive(zip_bytes)
    assert ok_res["valid"] is True
    assert ok_res["checked_files"] == 1
    assert ok_res["errors"] == []

    # 篡改文件字节应被 SHA-256 拦截
    tampered_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zin, zipfile.ZipFile(tampered_buf, "w") as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "data/processes.json":
                raw = b'{"p1": {"name": "HACKED"}}'
            zout.writestr(item, raw)
    bad_res = verify_backup_archive(tampered_buf.getvalue())
    assert bad_res["valid"] is False
    assert any("SHA-256" in e for e in bad_res["errors"])

    # Zip Slip 路径穿越应被拦截
    slip_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zin, zipfile.ZipFile(slip_buf, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("../escape.txt", b"evil")
    slip_res = verify_backup_archive(slip_buf.getvalue())
    assert slip_res["valid"] is False
    assert any("路径穿越" in e for e in slip_res["errors"])

    # CLI backup + verify-backup 往返
    out_zip = tmp_path / "snap.zip"
    assert cli_main(["backup", str(out_zip), "--data-dir", str(src_dir)]) == 0
    _ = json.loads(capsys.readouterr().out)
    assert cli_main(["verify-backup", str(out_zip)]) == 0
    v_out = json.loads(capsys.readouterr().out)
    assert v_out["valid"] is True

    # API 备份下载与验真端点
    r_dl = api_client.get("/api/integrity/backup")
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"].startswith("application/zip")
    r_vf = api_client.post(
        "/api/integrity/backup/verify",
        content=r_dl.content,
        headers={"Content-Type": "application/zip"},
    )
    assert r_vf.status_code == 200
    assert r_vf.json()["valid"] is True
