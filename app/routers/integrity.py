"""数据完整性审计、修复与快照备份路由（V0.11 / V0.13）。

- GET  /api/integrity/report         只读扫描报告
- POST /api/integrity/repair         修复预览/应用（body {dry_run, actions}，默认 dry_run=true）
- GET  /api/integrity/backup         下载数据目录原子快照备份（ZIP + SHA-256 清单）
- POST /api/integrity/backup/verify  离线校验备份 ZIP 完整性与防路径穿越
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..models.schemas import IntegrityRepairRequest
from ..services.backup import (
    MAX_BACKUP_VERIFY_BYTES,
    create_backup_bytes,
    verify_backup_archive,
)
from ..services.integrity import build_report, repair
from ._http import content_disposition, read_body_limited

router = APIRouter(prefix="/api/integrity", tags=["integrity"])


@router.get("/report")
def integrity_report():
    """扫描 active/archived 工艺、孤儿记录、缺失与未引用 ICC。"""
    return build_report()


@router.post("/repair")
def integrity_repair(req: IntegrityRepairRequest | None = None):
    """按策略修复；默认 dry_run=true，仅显式 false 才写盘。"""
    request = req or IntegrityRepairRequest()
    try:
        return repair(dry_run=request.dry_run, actions=request.actions)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/backup")
async def download_backup():
    """打包下载运行时数据目录原子快照 ZIP（含 backup_manifest.json 与 CHECKSUMS.sha256）。"""
    zip_bytes, _summary = await asyncio.to_thread(create_backup_bytes)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"color-workshop-backup-{stamp}.zip"
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition(filename, fallback=filename)},
    )


@router.post("/backup/verify")
async def verify_backup(request: Request):
    """校验上传的备份 ZIP 归档的 SHA-256 清单与路径安全性（raw bytes body）。"""
    raw = await read_body_limited(
        request,
        MAX_BACKUP_VERIFY_BYTES,
        too_large_detail="备份归档过大（>100MB）",
    )
    if not raw:
        raise HTTPException(400, "缺少备份 ZIP 内容")
    return await asyncio.to_thread(verify_backup_archive, raw)
