"""色彩工坊统一工程 CLI（``color-workshop`` / ``python -m app.cli``）。

子命令：
- ``serve``          以固定地址端口运行 FastAPI 服务（适合服务器/容器/CI）；
- ``launch``         动态空闲端口快启动并拉起独立应用窗口（复用 ``scripts/launch.py`` 逻辑）；
- ``doctor``         环境与数据健康度自诊断（FAIL 返回退出码 1）；
- ``audit``          数据完整性审计（默认 ``--dry-run``，显式 ``--apply`` 修复）；
- ``inspect-icc``    零依赖 ICC 二进制解析、19 条校验与 HDR 识别；
- ``backup``         原子打包数据目录快照（含 SHA-256 清单 ZIP）；
- ``verify-backup``  校验备份包文件完整性与路径安全；
- ``verify-package`` 校验签样放行标准化交付包（ZIP）防篡改与 SHA-256 清单。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import get_settings
from .version import __version__


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.data_dir:
        os.environ["COLORFORGE_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=int(args.port),
        log_level=args.log_level,
        reload=bool(args.reload),
    )
    return 0


def _cmd_launch(args: argparse.Namespace) -> int:
    from scripts.launch import run_launcher

    argv: list[str] = [
        "--host", args.host,
        "--port", str(args.port),
        "--mode", args.mode,
        "--log-level", args.log_level,
    ]
    if args.data_dir:
        argv.extend(["--data-dir", str(args.data_dir)])
    if args.new_instance:
        argv.append("--new-instance")
    return run_launcher(argv)


def _cmd_doctor(args: argparse.Namespace) -> int:
    if args.data_dir:
        os.environ["COLORFORGE_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    from .services.doctor import collect_doctor_report

    target_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None
    report = collect_doctor_report(data_dir=target_dir)
    if args.json:
        _print_json(report)
    else:
        print(f"色彩工坊 v{report['version']} · 环境自诊断结果: {report['verdict']}")
        print(f"数据目录: {report['config']['data_dir']}")
        for item in report["checks"]:
            tag = item["status"].upper().ljust(4)
            print(f"  [{tag}] {item['id']}: {item['summary']}")
    return 1 if report["verdict"] == "FAIL" else 0


def _cmd_audit(args: argparse.Namespace) -> int:
    if args.data_dir:
        os.environ["COLORFORGE_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    from .services.integrity import repair

    result = repair(dry_run=not args.apply)
    _print_json(result)
    return 0


def _cmd_inspect_icc(args: argparse.Namespace) -> int:
    from .services.icc import IccInspectError, inspect_and_validate

    path = Path(args.file)
    if not path.is_file():
        print(f"错误：ICC 文件不存在：{path}", file=sys.stderr)
        return 2
    try:
        report = inspect_and_validate(path.read_bytes(), filename=path.name)
    except IccInspectError as exc:
        print(f"错误：ICC 解析失败：{exc}", file=sys.stderr)
        return 1
    _print_json(report)
    val = report["validation"]
    if not val["valid"]:
        return 1
    if args.strict and int((val.get("counts") or {}).get("warning", 0)) > 0:
        return 1
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    from .services.backup import create_backup_archive

    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else None
    out_path = Path(args.output).expanduser().resolve()
    summary = create_backup_archive(out_path, data_dir=data_dir)
    _print_json(summary)
    return 0


def _cmd_verify_backup(args: argparse.Namespace) -> int:
    from .services.backup import verify_backup_archive

    path = Path(args.file)
    if not path.is_file():
        print(f"错误：备份文件不存在：{path}", file=sys.stderr)
        return 2
    result = verify_backup_archive(path.read_bytes())
    _print_json(result)
    return 0 if result["valid"] else 1


def _cmd_verify_package(args: argparse.Namespace) -> int:
    from .services.delivery import verify_release_package

    path = Path(args.file)
    if not path.is_file():
        print(f"错误：交付包不存在：{path}", file=sys.stderr)
        return 2
    result = verify_release_package(path.read_bytes())
    _print_json(result)
    return 0 if result["valid"] else 1


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="color-workshop",
        description="色彩工坊（Color Workshop）印前色彩工程统一命令行入口",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"color-workshop {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="以固定端口启动 Web API 与前端服务")
    p_serve.add_argument("--host", default=settings.host, help=f"监听地址（默认 {settings.host}）")
    p_serve.add_argument("--port", type=int, default=settings.port, help=f"监听端口（默认 {settings.port}）")
    p_serve.add_argument("--data-dir", default=None, help="数据目录路径")
    p_serve.add_argument("--log-level", default="info", choices=("critical", "error", "warning", "info", "debug"))
    p_serve.add_argument("--reload", action="store_true", help="开发热重载模式")
    p_serve.set_defaults(func=_cmd_serve)

    p_launch = sub.add_parser("launch", help="动态空闲端口快启动并拉起应用窗口")
    p_launch.add_argument("--host", default=settings.host)
    p_launch.add_argument("--port", type=int, default=0)
    p_launch.add_argument("--mode", choices=("app", "browser", "none"), default="app")
    p_launch.add_argument("--data-dir", default=None)
    p_launch.add_argument("--log-level", default="warning", choices=("critical", "error", "warning", "info", "debug"))
    p_launch.add_argument("--new-instance", action="store_true")
    p_launch.set_defaults(func=_cmd_launch)

    p_doc = sub.add_parser("doctor", help="环境依赖、LittleCMS、磁盘与数据完整性自诊断")
    p_doc.add_argument("--data-dir", default=None, help="指定待检查的数据目录")
    p_doc.add_argument("--json", action="store_true", help="输出机读 JSON")
    p_doc.set_defaults(func=_cmd_doctor)

    p_audit = sub.add_parser("audit", help="数据完整性审计与修复（默认 dry-run）")
    mode = p_audit.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="仅预览计划，不写盘（默认）")
    mode.add_argument("--apply", action="store_true", help="执行完整性修复")
    p_audit.add_argument("--data-dir", default=None)
    p_audit.set_defaults(func=_cmd_audit)

    p_icc = sub.add_parser("inspect-icc", help="零依赖二进制 ICC 深度解析、19 条校验与 HDR 识别")
    p_icc.add_argument("file", help="ICC/ICM 文件路径")
    p_icc.add_argument("--strict", action="store_true", help="严格模式（WARNING 也判失败）")
    p_icc.set_defaults(func=_cmd_inspect_icc)

    p_bak = sub.add_parser("backup", help="打包运行时数据目录原子快照（ZIP + SHA-256 清单）")
    p_bak.add_argument("output", help="输出备份 ZIP 路径")
    p_bak.add_argument("--data-dir", default=None, help="源数据目录")
    p_bak.set_defaults(func=_cmd_backup)

    p_vbak = sub.add_parser("verify-backup", help="校验数据备份 ZIP 的 SHA-256 与路径安全")
    p_vbak.add_argument("file", help="备份 ZIP 路径")
    p_vbak.set_defaults(func=_cmd_verify_backup)

    p_vpkg = sub.add_parser("verify-package", help="校验签样标准化交付包（ZIP）完整性与防篡改")
    p_vpkg.add_argument("file", help="交付包 ZIP 路径")
    p_vpkg.set_defaults(func=_cmd_verify_package)

    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
