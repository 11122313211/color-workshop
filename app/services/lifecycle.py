"""工艺生命周期：归档只读、依赖统计与永久清理。

删除策略为「归档优先」：归档工艺及其证据默认全部保留、只读；只有显式永久
清理才删除工艺与派生记录（配方/补偿/校准/飞轮），而测量会话、主观评价与
2AFC 偏好记录作为审计与偏好学习证据解绑保留：

- 测量会话 / 主观评价 / 2AFC 偏好：解绑（``process_id`` 置空）并写
  ``detached_from_process`` / ``detached_at``。

本模块只做编排，不引入 FastAPI，便于 CLI 与测试直接复用。
"""

from __future__ import annotations

from datetime import datetime

from pathlib import Path

from .filedb import JsonStore, MAINTENANCE_LOCK
from .processes import get_data_dir

ARCHIVED_CODE = "PROCESS_ARCHIVED"
ARCHIVED_MESSAGE = "工艺已归档，只读"
ARCHIVE_REASON_MANUAL = "manual_archive"


class ProcessNotArchivedError(Exception):
    """尝试永久清理未归档工艺。"""

    code = "not_archived"
    message = "仅已归档工艺可永久清理"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def archived_detail() -> dict:
    """归档只读 409 的结构化 detail（每次返回新 dict，避免调用方误改）。"""
    return {"code": ARCHIVED_CODE, "message": ARCHIVED_MESSAGE}


def is_archived(process_doc: dict | None) -> bool:
    return bool((process_doc or {}).get("archived_at"))


def dependency_report(process_doc: dict) -> dict:
    """返回工艺证据依赖的分状态计数与永久清理 blockers。"""
    from .calibration_history import CalibrationStore
    from .compensation import CompensationStore
    from .evaluations import EvaluationStore, PairwisePreferenceStore
    from .flywheel import FlywheelStore
    from .measurements import MeasurementStore
    from .recipe import RecipeStore

    pid = process_doc.get("id", "")
    archived = is_archived(process_doc)

    recipes = RecipeStore().list(pid)
    compensation = CompensationStore().get(pid)
    flywheel = FlywheelStore().get(pid)
    calibrations = CalibrationStore().list_for_process(pid)
    sessions = MeasurementStore().list_sessions()
    bound_sessions = [s for s in sessions if s.get("process_id") == pid]
    detached_sessions = [s for s in sessions if s.get("detached_from_process") == pid]
    evaluations = EvaluationStore().list_evaluations()
    bound_evaluations = [e for e in evaluations if e.get("process_id") == pid]
    detached_evaluations = [
        e for e in evaluations if e.get("detached_from_process") == pid
    ]
    gma_trials = PairwisePreferenceStore().list_trials()
    bound_gma_trials = [t for t in gma_trials if t.get("process_id") == pid]
    detached_gma_trials = [t for t in gma_trials if t.get("detached_from_process") == pid]

    blockers: list[dict] = []
    if not archived:
        blockers.append({
            "code": ProcessNotArchivedError.code,
            "message": ProcessNotArchivedError.message,
        })

    counts = {
        "recipes": len(recipes),
        "compensation": 1 if compensation else 0,
        "flywheel": 1 if flywheel else 0,
        "calibrations": len(calibrations),
        "measurement_sessions": len(bound_sessions),
        "evaluations": len(bound_evaluations),
        "gma_preferences": len(bound_gma_trials),
    }
    return {
        "process_id": pid,
        "name": process_doc.get("name", ""),
        "archived": archived,
        "archived_at": process_doc.get("archived_at", ""),
        "archive_reason": process_doc.get("archive_reason", ""),
        "archived_by": process_doc.get("archived_by", ""),
        "recipes": {
            "total": len(recipes),
            "by_state": {"active": len(recipes)},
            "latest_at": recipes[0].get("created_at", "") if recipes else "",
        },
        "compensation": {
            "exists": bool(compensation),
            "total": 1 if compensation else 0,
            "n": int((compensation or {}).get("n", 0) or 0),
            "icc_sha256": (compensation or {}).get("icc_sha256", ""),
            "updated_at": (compensation or {}).get("updated_at", ""),
        },
        "flywheel": {
            "exists": bool(flywheel),
            "total": 1 if flywheel else 0,
            "version": int((flywheel or {}).get("version", 0) or 0),
            "n_unique": int((flywheel or {}).get("n_unique", 0) or 0),
            "icc_sha256": (flywheel or {}).get("icc_sha256", ""),
            "fitted_at": (flywheel or {}).get("fitted_at", ""),
        },
        "calibrations": {
            "total": len(calibrations),
            "by_state": {"active": len(calibrations)},
        },
        "measurement_sessions": {
            "total": len(bound_sessions),
            "by_state": {
                "bound": len(bound_sessions),
                "detached": len(detached_sessions),
            },
            "records": sum(
                len(session.get("records") or {}) for session in bound_sessions
            ),
        },
        "evaluations": {
            "total": len(bound_evaluations),
            "by_state": {
                "bound": len(bound_evaluations),
                "detached": len(detached_evaluations),
            },
        },
        "gma_preferences": {
            "total": len(bound_gma_trials),
            "by_state": {
                "bound": len(bound_gma_trials),
                "detached": len(detached_gma_trials),
            },
        },
        "counts": counts,
        "blockers": blockers,
        "can_permanent_delete": not blockers,
    }


def permanently_delete_process(process_doc: dict) -> dict:
    """永久清理已归档工艺。

    删除工艺 + ICC + 派生记录（配方/补偿/飞轮/校准）；测量会话、主观评价与
    2AFC 偏好记录解绑保留。调用方需确保 ``process_doc`` 已归档。
    """
    from .calibration_history import CalibrationStore
    from .compensation import CompensationStore
    from .flywheel import FlywheelStore
    from .processes import ProcessStore
    from .recipe import RecipeStore

    pid = process_doc.get("id", "")
    with MAINTENANCE_LOCK:
        latest_proc = ProcessStore().get(pid)
        if latest_proc is None:
            raise KeyError(pid)
        if not is_archived(latest_proc):
            raise ProcessNotArchivedError(ProcessNotArchivedError.message)

        now = _now()
        data_dir = get_data_dir()
        icc_name = Path(str(latest_proc.get("icc_file", "") or "")).name
        icc_path = data_dir / "processes" / icc_name if icc_name else None
        icc_existed = bool(icc_path and icc_path.exists())

        # 1) 测量会话批量解绑保留（证据不删）
        session_store = JsonStore(data_dir / "measurements.json")

        def _detach_sessions(data: dict) -> int:
            count = 0
            for current in data.values():
                if not isinstance(current, dict) or current.get("process_id") != pid:
                    continue
                current["process_id"] = ""
                current["detached_from_process"] = pid
                current["detached_at"] = now
                count += 1
            return count

        detached_sessions = session_store.update(_detach_sessions)

        # 2) 主观评价批量解绑保留（证据不删）
        evaluation_store = JsonStore(data_dir / "evaluations.json")

        def _detach_evaluations(data: dict) -> int:
            count = 0
            for current in data.values():
                if not isinstance(current, dict) or current.get("process_id") != pid:
                    continue
                current["process_id"] = ""
                current["detached_from_process"] = pid
                current["detached_at"] = now
                count += 1
            return count

        detached_evaluations = evaluation_store.update(_detach_evaluations)

        # 3) 2AFC 偏好记录批量解绑保留（全局/场景偏好学习证据不删）
        pref_store = JsonStore(data_dir / "gma_preferences.json")

        def _detach_prefs(data: dict) -> int:
            count = 0
            for current in data.values():
                if not isinstance(current, dict) or current.get("process_id") != pid:
                    continue
                current["process_id"] = ""
                current["detached_from_process"] = pid
                current["detached_at"] = now
                count += 1
            return count

        detached_gma_preferences = pref_store.update(_detach_prefs)

        # 4) 删除派生记录
        deleted_recipes = RecipeStore().remove_process(pid)
        deleted_compensation = 1 if CompensationStore().reset(pid) else 0
        deleted_flywheel = 1 if FlywheelStore().reset(pid) else 0
        deleted_calibrations = CalibrationStore().remove_process(pid)

        # 5) 删除工艺与 ICC
        if not _hard_delete_process(pid):
            raise KeyError(pid)

    return {
        "status": "permanently_deleted",
        "process_id": pid,
        "deleted": {
            "processes": 1,
            "icc": 1 if icc_existed else 0,
            "recipes": deleted_recipes,
            "compensation": deleted_compensation,
            "flywheel": deleted_flywheel,
            "calibrations": deleted_calibrations,
        },
        "detached": {
            "measurement_sessions": detached_sessions,
            "evaluations": detached_evaluations,
            "gma_preferences": detached_gma_preferences,
        },
        "detached_at": now,
    }


def _hard_delete_process(pid: str) -> bool:
    """延迟导入的硬删除包装（避免模块级循环依赖）。"""
    from .processes import ProcessStore

    return ProcessStore().delete(pid)
