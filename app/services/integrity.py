"""数据完整性审计与修复。

审计范围
--------
- active / archived 工艺计数；
- 孤儿派生记录：配方、补偿模型、飞轮校准模型、校准轮次（``process_id`` 已不存在）；
- 孤儿证据记录：测量会话、主观评价、2AFC 偏好记录（未 detach）；
- 缺失 ICC（仅报告，绝不伪造）；
- 未被任何工艺引用的 ICC 文件（移至 ``data/orphaned_icc/`` 隔离）。

修复策略（显式 apply 才写盘）
----------------------------
- 测量会话 / 主观评价 / 2AFC 偏好：解绑保留，写 ``detached_from_process`` / ``detached_at``；
- 派生记录（配方/补偿/飞轮/校准）：删除；
- 未引用 ICC：移动到隔离目录，重名自动追加序号。

``dry_run=True`` 为默认值，只生成计划，绝不创建目录或写任何文件。
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from .filedb import JsonStore, MAINTENANCE_LOCK
from .processes import DATA_DIR, PROFILE_DIR, ProcessStore, get_data_dir, get_profile_dir

ORPHANED_ICC_DIR = DATA_DIR / "orphaned_icc"


def _orphaned_icc_dir(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "orphaned_icc"

# 修复动作定义：action 为稳定标识；aliases 兼容按类别/详情键筛选。
ACTION_SPECS: tuple[dict, ...] = (
    {
        "action": "detach_orphan_measurement_sessions",
        "category": "measurement_sessions",
        "detail": "orphan_measurement_sessions",
        "description": "孤儿测量会话解绑保留（写 detached_from_process/detached_at）",
        "aliases": (
            "detach_measurements",
            "detach_measurement_sessions",
            "detach_orphan_measurements",
            "orphan_measurement_sessions",
            "orphan_measurements",
            "measurements",
        ),
    },
    {
        "action": "detach_orphan_evaluations",
        "category": "evaluations",
        "detail": "orphan_evaluations",
        "description": "孤儿主观评价解绑保留（写 detached_from_process/detached_at）",
        "aliases": (
            "detach_evaluations",
            "detach_orphan_evaluation",
            "orphan_evaluations",
            "evaluation",
        ),
    },
    {
        "action": "detach_orphan_gma_preferences",
        "category": "gma_preferences",
        "detail": "orphan_gma_preferences",
        "description": "孤儿 2AFC 偏好记录解绑保留（写 detached_from_process/detached_at）",
        "aliases": (
            "detach_gma_preferences",
            "detach_preferences",
            "orphan_gma_preferences",
            "gma_preferences",
            "preferences",
        ),
    },
    {
        "action": "delete_orphan_recipes",
        "category": "recipes",
        "detail": "orphan_recipes",
        "description": "删除孤儿配方记录（派生数据）",
        "aliases": (
            "delete_recipes",
            "orphan_recipes",
            "recipe",
        ),
    },
    {
        "action": "delete_orphan_compensations",
        "category": "compensations",
        "detail": "orphan_compensations",
        "description": "删除孤儿补偿模型（派生数据）",
        "aliases": (
            "delete_compensations",
            "orphan_compensations",
            "compensation",
        ),
    },
    {
        "action": "delete_orphan_flywheels",
        "category": "flywheels",
        "detail": "orphan_flywheels",
        "description": "删除孤儿飞轮校准模型（派生数据）",
        "aliases": (
            "delete_flywheels",
            "orphan_flywheels",
            "flywheel",
            "flywheels",
        ),
    },
    {
        "action": "delete_orphan_calibrations",
        "category": "calibrations",
        "detail": "orphan_calibrations",
        "description": "删除孤儿校准轮次（派生数据）",
        "aliases": (
            "delete_calibrations",
            "orphan_calibrations",
            "calibration",
        ),
    },
    {
        "action": "quarantine_unreferenced_icc",
        "category": "icc_files",
        "detail": "unreferenced_icc",
        "description": "未引用 ICC 移至 data/orphaned_icc/ 隔离",
        "aliases": (
            "quarantine_icc",
            "quarantine_orphan_icc",
            "unreferenced_icc",
            "icc",
            "icc_files",
        ),
    },
)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _store(name: str, data_dir: Path | None = None) -> JsonStore:
    return JsonStore(get_data_dir(data_dir) / name)


def _issue_item_process(doc: dict, key: str = "process_id") -> str:
    return str(doc.get(key, "") or "")


def build_report(data_dir: Path | None = None) -> dict:
    """构建只读完整性报告（不写盘）。"""
    root = get_data_dir(data_dir)
    profile_dir = get_profile_dir(root)
    orphaned_dir = _orphaned_icc_dir(root)

    process_docs = ProcessStore(data_dir=root).list(include_archived=True)
    process_ids = {
        str(doc.get("id", "")) for doc in process_docs if doc.get("id")
    }
    active = [doc for doc in process_docs if not doc.get("archived_at")]
    archived = [doc for doc in process_docs if doc.get("archived_at")]

    recipe_docs = list(_store("recipes.json", root).all().values())
    compensation_docs = _store("compensations.json", root).all()
    flywheel_docs = _store("flywheels.json", root).all()
    calibration_docs = list(_store("calibrations.json", root).all().values())

    from .evaluations import EvaluationStore, PairwisePreferenceStore
    from .measurements import MeasurementStore

    sessions = MeasurementStore(path=root / "measurements.json").list_sessions()
    evaluations = EvaluationStore(path=root / "evaluations.json").list_evaluations()
    gma_preferences = PairwisePreferenceStore(path=root / "gma_preferences.json").list_trials()

    orphan_recipes = [
        doc for doc in recipe_docs
        if _issue_item_process(doc) and _issue_item_process(doc) not in process_ids
    ]
    orphan_compensations = [
        {**doc, "process_id": str(pid)}
        for pid, doc in compensation_docs.items()
        if isinstance(doc, dict) and str(pid) not in process_ids
    ]
    orphan_flywheels = [
        {**doc, "process_id": str(pid)}
        for pid, doc in flywheel_docs.items()
        if isinstance(doc, dict) and str(pid) not in process_ids
    ]
    orphan_calibrations = [
        doc for doc in calibration_docs
        if _issue_item_process(doc) and _issue_item_process(doc) not in process_ids
    ]
    orphan_sessions = [
        session for session in sessions
        if _issue_item_process(session)
        and _issue_item_process(session) not in process_ids
        and not session.get("detached_from_process")
        and not session.get("detached_at")
    ]
    orphan_evaluations = [
        evaluation for evaluation in evaluations
        if _issue_item_process(evaluation)
        and _issue_item_process(evaluation) not in process_ids
        and not evaluation.get("detached_from_process")
        and not evaluation.get("detached_at")
    ]
    orphan_gma_preferences = [
        pref for pref in gma_preferences
        if _issue_item_process(pref)
        and _issue_item_process(pref) not in process_ids
        and not pref.get("detached_from_process")
        and not pref.get("detached_at")
    ]

    missing_icc = []
    referenced_icc: set[str] = set()
    for doc in process_docs:
        icc_file = str(doc.get("icc_file", "") or "")
        if icc_file:
            referenced_icc.add(icc_file)
        path = profile_dir / icc_file if icc_file else None
        if not path or not path.exists():
            missing_icc.append({
                "process_id": doc.get("id", ""),
                "name": doc.get("name", ""),
                "icc_file": icc_file,
                "archived": bool(doc.get("archived_at")),
            })

    unreferenced_icc = []
    if profile_dir.exists():
        for path in sorted(profile_dir.iterdir(), key=lambda p: p.name.lower()):
            if not path.is_file() or path.suffix.lower() not in (".icc", ".icm"):
                continue
            if path.name in referenced_icc:
                continue
            unreferenced_icc.append({
                "filename": path.name,
                "size": path.stat().st_size,
                "quarantine_target": str(
                    orphaned_dir / path.name
                ).replace("\\", "/"),
            })

    details = {
        "processes": {
            "active": [
                {"id": doc.get("id", ""), "name": doc.get("name", "")}
                for doc in active
            ],
            "archived": [
                {
                    "id": doc.get("id", ""),
                    "name": doc.get("name", ""),
                    "archived_at": doc.get("archived_at", ""),
                    "archive_reason": doc.get("archive_reason", ""),
                }
                for doc in archived
            ],
        },
        "orphan_recipes": [
            {
                "id": doc.get("id", ""),
                "process_id": doc.get("process_id", ""),
                "process_name": doc.get("process_name", ""),
                "label": doc.get("label", ""),
                "created_at": doc.get("created_at", ""),
            }
            for doc in orphan_recipes
        ],
        "orphan_compensations": [
            {
                "process_id": doc.get("process_id", ""),
                "icc_sha256": doc.get("icc_sha256", ""),
                "n": int(doc.get("n", 0) or 0),
                "updated_at": doc.get("updated_at", ""),
            }
            for doc in orphan_compensations
        ],
        "orphan_flywheels": [
            {
                "process_id": doc.get("process_id", ""),
                "icc_sha256": doc.get("icc_sha256", ""),
                "version": int(doc.get("version", 0) or 0),
                "n_unique": int(doc.get("n_unique", 0) or 0),
                "fitted_at": doc.get("fitted_at", ""),
            }
            for doc in orphan_flywheels
        ],
        "orphan_calibrations": [
            {
                "id": doc.get("id", ""),
                "process_id": doc.get("process_id", ""),
                "session_id": doc.get("session_id", ""),
                "created_at": doc.get("created_at", ""),
            }
            for doc in orphan_calibrations
        ],
        "orphan_measurement_sessions": [
            {
                "id": session.get("id", ""),
                "process_id": session.get("process_id", ""),
                "instrument": session.get("instrument", ""),
                "records": len(session.get("records") or {}),
                "created_at": session.get("created_at", ""),
            }
            for session in orphan_sessions
        ],
        "orphan_evaluations": [
            {
                "id": evaluation.get("id", ""),
                "process_id": evaluation.get("process_id", ""),
                "title": evaluation.get("title", ""),
                "created_at": evaluation.get("created_at", ""),
            }
            for evaluation in orphan_evaluations
        ],
        "orphan_gma_preferences": [
            {
                "id": pref.get("id", ""),
                "process_id": pref.get("process_id", ""),
                "scene_type": pref.get("scene_type", ""),
                "created_at": pref.get("created_at", ""),
            }
            for pref in orphan_gma_preferences
        ],
        "missing_icc": missing_icc,
        "unreferenced_icc": unreferenced_icc,
    }

    summary = {
        "processes_active": len(active),
        "processes_archived": len(archived),
        "processes_total": len(process_docs),
        "recipes_total": len(recipe_docs),
        "compensations_total": len(compensation_docs),
        "flywheels_total": len(flywheel_docs),
        "calibrations_total": len(calibration_docs),
        "measurement_sessions_total": len(sessions),
        "evaluations_total": len(evaluations),
        "gma_preferences_total": len(gma_preferences),
        "orphan_recipes": len(orphan_recipes),
        "orphan_compensations": len(orphan_compensations),
        "orphan_flywheels": len(orphan_flywheels),
        "orphan_calibrations": len(orphan_calibrations),
        "orphan_measurement_sessions": len(orphan_sessions),
        "orphan_evaluations": len(orphan_evaluations),
        "orphan_gma_preferences": len(orphan_gma_preferences),
        "missing_icc": len(missing_icc),
        "unreferenced_icc": len(unreferenced_icc),
    }
    summary["issues_total"] = sum(
        summary[key]
        for key in (
            "orphan_recipes",
            "orphan_compensations",
            "orphan_flywheels",
            "orphan_calibrations",
            "orphan_measurement_sessions",
            "orphan_evaluations",
            "orphan_gma_preferences",
            "missing_icc",
            "unreferenced_icc",
        )
    )

    actions = []
    for spec in ACTION_SPECS:
        items = details[spec["detail"]]
        if not items:
            continue
        if spec["detail"] == "unreferenced_icc":
            ids = [item.get("filename", "") for item in items]
        elif spec["category"] in ("compensations", "flywheels"):
            ids = [item.get("process_id", "") for item in items]
        else:
            ids = [item.get("id", "") for item in items]
        actions.append({
            "action": spec["action"],
            "category": spec["category"],
            "description": spec["description"],
            "count": len(items),
            "ids": ids,
        })

    return {
        "generated_at": _now(),
        "summary": summary,
        "details": details,
        "actions": actions,
    }


def _normalize_filters(actions) -> list[str]:
    filters: list[str] = []
    for row in actions or []:
        if isinstance(row, str):
            value = row.strip().lower().replace("-", "_")
            if value:
                filters.append(value)
            continue
        if isinstance(row, dict):
            found = False
            for key in ("action", "category", "target_type", "type", "name"):
                value = row.get(key)
                if isinstance(value, str) and value.strip():
                    filters.append(value.strip().lower().replace("-", "_"))
                    found = True
                    break
            if not found:
                raise ValueError("actions 对象需包含 action/category 等动作标识")
            continue
        raise ValueError("actions 仅支持字符串或对象")
    return filters


def _selected_specs(filters: list[str]) -> list[dict]:
    if not filters or any(value in ("all", "*") for value in filters):
        return list(ACTION_SPECS)
    selected = []
    unknown = []
    for value in filters:
        matched = []
        for spec in ACTION_SPECS:
            aliases = {
                spec["action"].lower(),
                spec["category"].lower(),
                spec["detail"].lower(),
                *(str(alias).lower() for alias in spec["aliases"]),
            }
            if value in aliases:
                matched.append(spec)
        if not matched:
            unknown.append(value)
            continue
        for spec in matched:
            if spec not in selected:
                selected.append(spec)
    if unknown:
        valid = sorted({spec["action"] for spec in ACTION_SPECS})
        raise ValueError(
            f"未知修复动作: {', '.join(unknown)}；可用动作: {', '.join(valid)}"
        )
    return selected


def _quarantine_target(filename: str, orphaned_dir: Path) -> Path:
    target = orphaned_dir / filename
    if not target.exists():
        return target
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    index = 1
    while True:
        candidate = orphaned_dir / f"{stem}.{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def repair(dry_run: bool = True, actions=None, data_dir: Path | None = None) -> dict:
    """审计并按策略修复；``dry_run=True`` 只生成计划，不写盘。"""
    root = get_data_dir(data_dir)
    filters = _normalize_filters(actions)
    specs = _selected_specs(filters)
    if dry_run:
        return _repair_impl(dry_run=True, specs=specs, root=root)
    with MAINTENANCE_LOCK:
        return _repair_impl(dry_run=False, specs=specs, root=root)


def _repair_impl(dry_run: bool, specs: list[dict], root: Path) -> dict:
    report = build_report(data_dir=root)
    details = report["details"]
    summary = report["summary"]

    planned = {
        "deleted": {
            "recipes": summary["orphan_recipes"] if _has(specs, "delete_orphan_recipes") else 0,
            "compensations": summary["orphan_compensations"] if _has(specs, "delete_orphan_compensations") else 0,
            "flywheels": summary["orphan_flywheels"] if _has(specs, "delete_orphan_flywheels") else 0,
            "calibrations": summary["orphan_calibrations"] if _has(specs, "delete_orphan_calibrations") else 0,
        },
        "detached": {
            "measurement_sessions": (
                summary["orphan_measurement_sessions"]
                if _has(specs, "detach_orphan_measurement_sessions") else 0
            ),
            "evaluations": (
                summary["orphan_evaluations"]
                if _has(specs, "detach_orphan_evaluations") else 0
            ),
            "gma_preferences": (
                summary["orphan_gma_preferences"]
                if _has(specs, "detach_orphan_gma_preferences") else 0
            ),
        },
        "quarantined": {
            "icc_files": (
                summary["unreferenced_icc"]
                if _has(specs, "quarantine_unreferenced_icc") else 0
            ),
        },
    }

    executed = {
        "deleted": {"recipes": 0, "compensations": 0, "flywheels": 0, "calibrations": 0},
        "detached": {"measurement_sessions": 0, "evaluations": 0, "gma_preferences": 0},
        "quarantined": {"icc_files": 0},
        "skipped": {"items": 0},
    }

    action_results = []
    for spec in ACTION_SPECS:
        selected = spec in specs
        items = details[spec["detail"]]
        if not selected or not items:
            continue
        action_results.append({
            "action": spec["action"],
            "category": spec["category"],
            "description": spec["description"],
            "count": len(items),
            "selected": selected,
            "status": "planned" if dry_run else "executed",
        })

    if not dry_run:
        _apply(details, specs, executed, root)

    result = {
        "generated_at": _now(),
        "dry_run": bool(dry_run),
        "applied": not dry_run,
        "summary": summary,
        "details": details,
        "actions": action_results,
        "planned": planned,
        "counts": executed if not dry_run else {
            "deleted": {"recipes": 0, "compensations": 0, "flywheels": 0, "calibrations": 0},
            "detached": {"measurement_sessions": 0, "evaluations": 0, "gma_preferences": 0},
            "quarantined": {"icc_files": 0},
            "skipped": {"items": 0},
        },
    }
    if not dry_run:
        after = build_report(data_dir=root)
        result["after"] = {
            "summary": after["summary"],
            "actions": [
                action for action in after["actions"] if action["count"] > 0
            ],
        }
    return result


def _has(specs: list[dict], action: str) -> bool:
    return any(spec["action"] == action for spec in specs)


def _apply(details: dict, specs: list[dict], executed: dict, root: Path) -> None:
    selected = {spec["action"] for spec in specs}
    now = _now()
    profile_dir = get_profile_dir(root)
    orphaned_dir = _orphaned_icc_dir(root)

    if "detach_orphan_measurement_sessions" in selected and details["orphan_measurement_sessions"]:
        store = _store("measurements.json", root)

        def _detach_ms(data: dict) -> None:
            for item in details["orphan_measurement_sessions"]:
                sid = item.get("id", "")
                doc = data.get(sid)
                if not isinstance(doc, dict) or doc.get("process_id") != item.get("process_id"):
                    executed["skipped"]["items"] += 1
                    continue
                doc["process_id"] = ""
                doc["detached_from_process"] = item.get("process_id", "")
                doc["detached_at"] = now
                executed["detached"]["measurement_sessions"] += 1

        store.update(_detach_ms)

    if "detach_orphan_evaluations" in selected and details["orphan_evaluations"]:
        store = _store("evaluations.json", root)

        def _detach_ev(data: dict) -> None:
            for item in details["orphan_evaluations"]:
                eid = item.get("id", "")
                doc = data.get(eid)
                if not isinstance(doc, dict) or doc.get("process_id") != item.get("process_id"):
                    executed["skipped"]["items"] += 1
                    continue
                doc["process_id"] = ""
                doc["detached_from_process"] = item.get("process_id", "")
                doc["detached_at"] = now
                executed["detached"]["evaluations"] += 1

        store.update(_detach_ev)

    if "detach_orphan_gma_preferences" in selected and details["orphan_gma_preferences"]:
        store = _store("gma_preferences.json", root)

        def _detach_pref(data: dict) -> None:
            for item in details["orphan_gma_preferences"]:
                tid = item.get("id", "")
                doc = data.get(tid)
                if not isinstance(doc, dict) or doc.get("process_id") != item.get("process_id"):
                    executed["skipped"]["items"] += 1
                    continue
                doc["process_id"] = ""
                doc["detached_from_process"] = item.get("process_id", "")
                doc["detached_at"] = now
                executed["detached"]["gma_preferences"] += 1

        store.update(_detach_pref)

    if "delete_orphan_recipes" in selected and details["orphan_recipes"]:
        store = _store("recipes.json", root)
        keys = [item.get("id", "") for item in details["orphan_recipes"]]
        removed = store.delete_many(keys)
        executed["deleted"]["recipes"] += removed
        executed["skipped"]["items"] += max(0, len(keys) - removed)

    if "delete_orphan_compensations" in selected and details["orphan_compensations"]:
        store = _store("compensations.json", root)
        keys = [item.get("process_id", "") for item in details["orphan_compensations"]]
        removed = store.delete_many(keys)
        executed["deleted"]["compensations"] += removed
        executed["skipped"]["items"] += max(0, len(keys) - removed)

    if "delete_orphan_flywheels" in selected and details["orphan_flywheels"]:
        from .flywheel import evict_flywheel_cache

        store = _store("flywheels.json", root)
        keys = [item.get("process_id", "") for item in details["orphan_flywheels"]]
        removed = store.delete_many(keys)
        for pid in keys:
            evict_flywheel_cache(pid)
        executed["deleted"]["flywheels"] += removed
        executed["skipped"]["items"] += max(0, len(keys) - removed)

    if "delete_orphan_calibrations" in selected and details["orphan_calibrations"]:
        store = _store("calibrations.json", root)
        keys = [item.get("id", "") for item in details["orphan_calibrations"]]
        removed = store.delete_many(keys)
        executed["deleted"]["calibrations"] += removed
        executed["skipped"]["items"] += max(0, len(keys) - removed)

    if "quarantine_unreferenced_icc" in selected:
        for item in details["unreferenced_icc"]:
            filename = Path(str(item.get("filename", ""))).name
            if not filename:
                executed["skipped"]["items"] += 1
                continue
            source = profile_dir / filename
            if not source.exists():
                executed["skipped"]["items"] += 1
                continue
            orphaned_dir.mkdir(parents=True, exist_ok=True)
            target = _quarantine_target(filename, orphaned_dir)
            shutil.move(str(source), str(target))
            executed["quarantined"]["icc_files"] += 1
