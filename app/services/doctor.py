"""工程环境自诊断引擎。

用于 API（``GET /api/doctor``）与 CLI（``color-workshop doctor``）共用：
- Python 版本与平台信息；
- 核心依赖及版本检查（含 LittleCMS2 动态库可用性）；
- 数据目录读写权限与磁盘可用空间检查（探针文件写后即删，无残留）；
- 数据完整性只读摘要（复用 ``integrity.build_report``）；
- 可选外部印前 CLI 探测（ArgyllCMS ``spotread`` / Ghostscript ``gs``），
  仅做只读 PATH 探测，不引入任何 AGPL 源码耦合。
"""

from __future__ import annotations

import importlib.metadata
import platform
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..version import PRODUCT_NAME, __version__
from .processes import DATA_DIR

REQUIRED_DEPS: tuple[tuple[str, str], ...] = (
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("PIL", "pillow"),
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("colour", "colour-science"),
    ("coloraide", "coloraide"),
    ("pydantic", "pydantic"),
)

OPTIONAL_DEPS: tuple[tuple[str, str], ...] = ()

# 仅探测用户本机是否安装可选外部 CLI（AGPL 工具绝不随仓分发）
OPTIONAL_EXTERNAL_TOOLS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("argyll_spotread", ("spotread", "spotread.exe"), "ArgyllCMS 分光光度计实测桥接（可选）"),
    ("ghostscript", ("gs", "gswin64c", "gswin32c"), "Ghostscript TAC/分色预览桥接（可选）"),
)


def _make_check(
    check_id: str,
    status: str,
    summary: str,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": check_id,
        "status": status,
        "summary": summary,
    }
    if detail:
        out["detail"] = detail
    return out


def _check_python() -> dict[str, Any]:
    ver = platform.python_version()
    ok = sys.version_info >= (3, 12)
    return _make_check(
        "python",
        "pass" if ok else "warn",
        f"Python {ver} ({platform.system()} {platform.machine()})",
        {
            "version": ver,
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "meets_minimum_3_12": ok,
        },
    )


def _check_dependencies() -> dict[str, Any]:
    versions: dict[str, str] = {}
    missing: list[str] = []
    for _mod, dist in REQUIRED_DEPS:
        try:
            versions[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            missing.append(dist)

    optional: dict[str, str | None] = {}
    for _mod, dist in OPTIONAL_DEPS:
        try:
            optional[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            optional[dist] = None

    if missing:
        return _make_check(
            "dependencies",
            "fail",
            f"缺失必需依赖：{', '.join(missing)}",
            {"missing": missing, "installed": versions, "optional": optional},
        )
    missing_opt = [k for k, v in optional.items() if v is None]
    if missing_opt:
        return _make_check(
            "dependencies",
            "warn",
            f"核心依赖齐全（{len(versions)} 项），可选依赖缺失：{', '.join(missing_opt)}",
            {"installed": versions, "optional": optional},
        )
    dep_summary = (
        f"全部 {len(versions)} 项核心依赖与 {len(optional)} 项可选依赖可用"
        if optional
        else f"全部 {len(versions)} 项核心依赖可用"
    )
    return _make_check(
        "dependencies",
        "pass",
        dep_summary,
        {"installed": versions, "optional": optional},
    )


def _check_littlecms() -> dict[str, Any]:
    try:
        from PIL import ImageCms, features

        ver = features.version("littlecms2")
        # 烟测最小 sRGB->LAB 变换，确保 lcms2 动态库真实可用
        srgb = ImageCms.createProfile("sRGB")
        lab = ImageCms.createProfile("LAB")
        ImageCms.buildTransform(srgb, lab, "RGB", "LAB")
        if ver:
            return _make_check("littlecms", "pass", f"LittleCMS {ver} 可用", {"version": ver})
        return _make_check("littlecms", "warn", "LittleCMS 可用但版本号未知", {"version": None})
    except Exception as exc:  # noqa: BLE001
        return _make_check("littlecms", "fail", f"LittleCMS 不可用：{exc}", {"error": str(exc)})


def _check_data_dir(data_dir: Path) -> dict[str, Any]:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / f".doctor-probe-{uuid.uuid4().hex[:8]}"
        probe.write_text("ok", encoding="ascii")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        return _make_check(
            "data_dir",
            "fail",
            f"数据目录不可写：{exc}",
            {"path": str(data_dir), "error": str(exc)},
        )

    free_mb: float | None = None
    try:
        usage = shutil.disk_usage(data_dir)
        free_mb = round(usage.free / (1024 * 1024), 1)
    except OSError:
        free_mb = None

    if free_mb is not None and free_mb < 100.0:
        return _make_check(
            "data_dir",
            "warn",
            f"数据目录可写，但磁盘剩余空间偏低（{free_mb} MB）",
            {"path": str(data_dir), "writable": True, "free_mb": free_mb},
        )
    return _make_check(
        "data_dir",
        "pass",
        f"数据目录可写（剩余 {free_mb} MB）" if free_mb is not None else "数据目录可写",
        {"path": str(data_dir), "writable": True, "free_mb": free_mb},
    )


def _check_integrity() -> dict[str, Any]:
    try:
        from .integrity import build_report

        rep = build_report()
        summary = rep.get("summary") or {}
        issues = int(summary.get("issues_total", 0) or 0)
        detail = {
            "processes_active": summary.get("processes_active", 0),
            "processes_archived": summary.get("processes_archived", 0),
            "issues_total": issues,
            "missing_icc": summary.get("missing_icc", 0),
            "unreferenced_icc": summary.get("unreferenced_icc", 0),
        }
        if issues > 0:
            return _make_check(
                "integrity",
                "warn",
                f"检测到 {issues} 项数据完整性待维护项（可用数据维护 Dry Run 预览）",
                detail,
            )
        return _make_check(
            "integrity",
            "pass",
            f"数据完整性正常（活跃工艺 {detail['processes_active']} 个）",
            detail,
        )
    except Exception as exc:  # noqa: BLE001
        return _make_check("integrity", "fail", f"完整性扫描失败：{exc}", {"error": str(exc)})


def _check_external_tools() -> dict[str, Any]:
    found: dict[str, dict[str, Any]] = {}
    detected_names: list[str] = []
    for key, candidates, desc in OPTIONAL_EXTERNAL_TOOLS:
        resolved = None
        for cmd in candidates:
            hit = shutil.which(cmd)
            if hit:
                resolved = hit
                break
        found[key] = {"available": bool(resolved), "path": resolved, "note": desc}
        if resolved:
            detected_names.append(key)

    summary = (
        f"检测到本机可选印前工具：{', '.join(detected_names)}"
        if detected_names
        else "未检测到可选外部 CLI（ArgyllCMS / Ghostscript），核心功能不受影响"
    )
    return _make_check("external_tools", "pass", summary, found)


def collect_doctor_report(data_dir: Path | None = None) -> dict[str, Any]:
    """收集完整环境与运行时自诊断报告。"""
    settings = get_settings()
    target_dir = Path(data_dir) if data_dir is not None else Path(DATA_DIR)
    checks = [
        _check_python(),
        _check_dependencies(),
        _check_littlecms(),
        _check_data_dir(target_dir),
        _check_integrity(),
        _check_external_tools(),
    ]
    counts = {
        "pass": sum(1 for c in checks if c["status"] == "pass"),
        "warn": sum(1 for c in checks if c["status"] == "warn"),
        "fail": sum(1 for c in checks if c["status"] == "fail"),
    }
    verdict = "FAIL" if counts["fail"] else ("WARN" if counts["warn"] else "PASS")
    return {
        "product": PRODUCT_NAME,
        "version": __version__,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "config": {
            "host": settings.host,
            "port": settings.port,
            "data_dir": str(target_dir),
            "log_level": settings.log_level,
            "cors_custom": bool(settings.cors_origins),
        },
        "checks": checks,
        "counts": counts,
        "verdict": verdict,
    }
