"""运行时数据目录原子快照备份与离线验真（V0.13）。

用于保障工艺库、测量记录、工艺护照与签样审计证据的灾备可靠性：
- 持 ``MAINTENANCE_LOCK`` 做跨表一致快照，自动排除 ``.runtime.json``、``*.lock``、``*.tmp``、``*.corrupt-*`` 等易失文件；
- 生成标准 ZIP，内置 ``backup_manifest.json`` 与 ``CHECKSUMS.sha256``；
- 提供严格离线验真 ``verify_backup_archive``：防 Zip Slip 路径穿越、校验全量文件字节数与 SHA-256。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..version import __version__
from .filedb import MAINTENANCE_LOCK
from .processes import DATA_DIR

BACKUP_SCHEMA = "color-workshop.backup/1"
MAX_BACKUP_VERIFY_BYTES = 100 * 1024 * 1024

_EXCLUDED_NAMES = {".runtime.json", "Thumbs.db", ".DS_Store"}
_EXCLUDED_SUFFIXES = (".lock", ".tmp")


def _should_exclude(rel: Path) -> bool:
    for part in rel.parts:
        if part == "__pycache__":
            return True
    name = rel.name
    if name in _EXCLUDED_NAMES:
        return True
    if name.startswith(".doctor-probe-"):
        return True
    if any(name.endswith(sfx) for sfx in _EXCLUDED_SUFFIXES):
        return True
    if ".corrupt-" in name:
        return True
    return False


def _is_safe_zip_member(name: str) -> bool:
    if not name or "\x00" in name:
        return False
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        return False
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    return all(p != ".." for p in parts)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def create_backup_bytes(data_dir: Path | None = None) -> tuple[bytes, dict[str, Any]]:
    """把数据目录打包为带 SHA-256 清单的 ZIP 字节流并返回摘要。"""
    root = Path(data_dir) if data_dir is not None else Path(DATA_DIR)
    created_at = datetime.now().isoformat(timespec="seconds")

    entries: list[tuple[str, bytes]] = []
    with MAINTENANCE_LOCK:
        if root.exists():
            all_files = sorted(
                (p for p in root.rglob("*") if p.is_file()),
                key=lambda p: p.relative_to(root).as_posix().lower(),
            )
            for path in all_files:
                rel = path.relative_to(root)
                if _should_exclude(rel):
                    continue
                arcname = f"data/{rel.as_posix()}"
                entries.append((arcname, path.read_bytes()))

    file_records: list[dict[str, Any]] = []
    checksum_lines: list[str] = []
    total_bytes = 0
    for arcname, payload in entries:
        digest = _sha256_hex(payload)
        size = len(payload)
        total_bytes += size
        file_records.append({"path": arcname, "size": size, "sha256": digest})
        checksum_lines.append(f"{digest}  {arcname}")

    manifest: dict[str, Any] = {
        "schema": BACKUP_SCHEMA,
        "version": __version__,
        "created_at": created_at,
        "file_count": len(file_records),
        "total_bytes": total_bytes,
        "files": file_records,
    }
    manifest_bytes = json.dumps(
        manifest, ensure_ascii=False, indent=2, allow_nan=False
    ).encode("utf-8")
    checksum_bytes = ("\n".join(checksum_lines) + ("\n" if checksum_lines else "")).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("backup_manifest.json", manifest_bytes)
        zf.writestr("CHECKSUMS.sha256", checksum_bytes)
        for arcname, payload in entries:
            zf.writestr(arcname, payload)

    zip_bytes = buf.getvalue()
    summary = {
        **manifest,
        "archive_bytes": len(zip_bytes),
        "archive_sha256": _sha256_hex(zip_bytes),
    }
    return zip_bytes, summary


def create_backup_archive(output_path: Path, data_dir: Path | None = None) -> dict[str, Any]:
    """原子写出数据备份 ZIP 到目标路径。"""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    zip_bytes, summary = create_backup_bytes(data_dir=data_dir)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(zip_bytes)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return {**summary, "output": str(target)}


def verify_backup_archive(zip_bytes: bytes) -> dict[str, Any]:
    """离线校验备份 ZIP：路径穿越检查、manifest 合法性、全量文件字节数与 SHA-256。"""
    errors: list[str] = []
    warnings: list[str] = []
    manifest: dict[str, Any] | None = None
    checked_files = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        return {
            "valid": False,
            "checked_files": 0,
            "manifest": None,
            "errors": [f"无效的 ZIP 归档：{exc}"],
            "warnings": [],
        }

    with zf:
        members = zf.namelist()
        unsafe = [m for m in members if not _is_safe_zip_member(m)]
        if unsafe:
            errors.append(f"检测到非法路径穿越成员：{', '.join(unsafe[:5])}")

        if "backup_manifest.json" not in members:
            errors.append("缺少 backup_manifest.json 清单文件")
            return {
                "valid": False,
                "checked_files": 0,
                "manifest": None,
                "errors": errors,
                "warnings": warnings,
            }

        try:
            manifest = json.loads(zf.read("backup_manifest.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"backup_manifest.json 解析失败：{exc}")
            return {
                "valid": False,
                "checked_files": 0,
                "manifest": None,
                "errors": errors,
                "warnings": warnings,
            }

        if not isinstance(manifest, dict) or manifest.get("schema") != BACKUP_SCHEMA:
            errors.append("backup_manifest.json schema 不匹配")

        listed_files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(listed_files, list):
            errors.append("backup_manifest.json 缺少 files 列表")
            listed_files = []

        member_set = set(members)
        expected_paths: set[str] = {"backup_manifest.json", "CHECKSUMS.sha256"}
        for item in listed_files:
            if not isinstance(item, dict):
                errors.append("files 清单包含非对象条目")
                continue
            path = str(item.get("path") or "")
            expected_sha = str(item.get("sha256") or "")
            expected_size = item.get("size")
            expected_paths.add(path)
            if path not in member_set:
                errors.append(f"缺失清单文件：{path}")
                continue
            raw = zf.read(path)
            checked_files += 1
            if expected_size is not None and len(raw) != int(expected_size):
                errors.append(f"文件大小不匹配：{path}（清单 {expected_size}B，实际 {len(raw)}B）")
            actual_sha = _sha256_hex(raw)
            if actual_sha != expected_sha:
                errors.append(f"SHA-256 校验失败：{path}")

        extra = sorted(
            m for m in member_set
            if m not in expected_paths and not m.endswith("/")
        )
        if extra:
            warnings.append(f"归档内存在未列入清单的额外文件：{', '.join(extra[:5])}")

    return {
        "valid": len(errors) == 0,
        "checked_files": checked_files,
        "manifest": manifest,
        "errors": errors,
        "warnings": warnings,
    }
