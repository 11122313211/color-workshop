"""标准化制版/印刷交付包与离线验真（V0.13 · P2-1）。

严格受签样放行门禁（``SignoffStore.release_manifest``）约束：
- 未经 ``approved`` / ``locked`` 签样、工艺已归档、ICC 指纹变更、护照失效/漂移、
  或渲染验证 ``rejected`` 一律抛出 ``PermissionError``（路由层返回 409）阻止导出；
- 放行后打包为自包含 ZIP，内含：
  - ``manifest.json``（XJDF 语义对齐的工艺/色域意图 + 全量文件 SHA-256 + ``package_content_sha256``）
  - ``CHECKSUMS.sha256``（标准 ``sha256sum -c`` 校验清单）
  - ``process/profile.icc``（目标工艺绑定 ICC 原文件）
  - ``signoff/release_manifest.json``（完整放行门禁与签样审计链）
  - ``passport/passport.{json,md,html}``（对应版本不可变工艺护照与离线可打印报告）
  - ``recipes/recipes.csv``（工艺分色值清单，保持兼容列序）
  - ``calibration/rounds.json`` 与可选 CGATS/曲线 CSV（若有校准记录）
  - ``qc/testform_preview.png``（可选 A4 双点测控样张）
- 提供 ``verify_release_package`` 离线防篡改校验（Zip Slip 防护 + 全量文件 SHA-256 +
  ``CHECKSUMS.sha256`` 交叉核对 + ``package_content_sha256`` 重算 + ICC 指纹核对）。
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..version import __version__
from .backup import _is_safe_zip_member
from .calibration_history import CalibrationStore
from .passport import PassportStore
from .processes import PROFILE_DIR, ProcessStore
from .recipe import RecipeStore
from .signoffs import SignoffStore

DELIVERY_SCHEMA = "color-workshop.delivery/1"
MAX_DELIVERY_VERIFY_BYTES = 120 * 1024 * 1024


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _recipes_csv_bytes(process_id: str) -> bytes:
    rows = RecipeStore().list(process_id)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id",
        "created_at",
        "label",
        "target_L",
        "target_a",
        "target_b",
        "predicted_L",
        "predicted_a",
        "predicted_b",
        "delta_e",
        "converged",
        "recipe_json",
        "recipe_kind",
    ])
    for r in rows:
        tlab = r.get("target_lab") or [None, None, None]
        plab = r.get("predicted_lab") or [None, None, None]
        writer.writerow([
            r.get("id", ""),
            r.get("created_at", ""),
            r.get("label", ""),
            tlab[0] if len(tlab) > 0 else "",
            tlab[1] if len(tlab) > 1 else "",
            tlab[2] if len(tlab) > 2 else "",
            plab[0] if len(plab) > 0 else "",
            plab[1] if len(plab) > 1 else "",
            plab[2] if len(plab) > 2 else "",
            r.get("delta_e", ""),
            r.get("converged", ""),
            json.dumps(r.get("recipe") or {}, ensure_ascii=False, sort_keys=True),
            r.get("recipe_kind", "device_values"),
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _package_content_digest(
    file_records: list[dict[str, Any]],
    *,
    process_id: str,
    icc_sha256: str,
    signoff_id: str,
    release_token: str | None,
) -> str:
    canonical = {
        "schema": DELIVERY_SCHEMA,
        "process_id": process_id,
        "icc_sha256": icc_sha256,
        "signoff_id": signoff_id,
        "release_token": release_token or "",
        "files": [
            {"path": f["path"], "size": int(f["size"]), "sha256": f["sha256"]}
            for f in sorted(file_records, key=lambda item: item["path"])
        ],
    }
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _sha256_hex(raw)


def build_release_package(
    process_doc: dict,
    *,
    include_testform: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """按签样放行门禁打包标准化印前交付 ZIP（未放行抛出 PermissionError）。"""
    signoffs = SignoffStore()
    release_manifest = signoffs.release_manifest(process_doc)

    pid = str(process_doc.get("id", ""))
    icc_name = Path(str(process_doc.get("icc_file") or "")).name
    icc_path = PROFILE_DIR / icc_name
    if not icc_name or not icc_path.is_file():
        raise FileNotFoundError("工艺绑定的 ICC 文件缺失或不可读，无法打包交付")
    icc_bytes = icc_path.read_bytes()
    icc_full_sha = _sha256_hex(icc_bytes)
    declared_sha = str(process_doc.get("icc_sha256", "") or "")
    if declared_sha and not icc_full_sha.startswith(declared_sha):
        raise PermissionError("磁盘 ICC 文件指纹与工艺注册表不一致，已拦截打包")

    files_to_pack: list[tuple[str, str, bytes]] = []

    # 1. 绑定 ICC 原件
    files_to_pack.append(("process/profile.icc", "icc_profile", icc_bytes))

    # 2. 签样交接清单
    rm_bytes = json.dumps(release_manifest, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    files_to_pack.append(("signoff/release_manifest.json", "signoff_manifest", rm_bytes))

    # 3. 工艺护照（JSON / Markdown / 离线可打印 HTML）
    passport_store = PassportStore()
    pp_meta = release_manifest.get("passport") or {}
    pp_snap = None
    if pp_meta.get("version") is not None:
        pp_snap = passport_store.get_version(pid, int(pp_meta["version"]))
    if pp_snap is None:
        pp_snap = passport_store.latest_snapshot(pid)
    if pp_snap is not None:
        exposed_pp = passport_store.expose(pp_snap, process_doc)
        files_to_pack.append((
            "passport/passport.json",
            "passport_json",
            passport_store.to_json(exposed_pp).encode("utf-8"),
        ))
        files_to_pack.append((
            "passport/passport.md",
            "passport_markdown",
            passport_store.to_markdown(exposed_pp).encode("utf-8"),
        ))
        files_to_pack.append((
            "passport/passport.html",
            "passport_html",
            passport_store.to_html(exposed_pp).encode("utf-8"),
        ))

    # 4. 工艺分色值清单 CSV
    files_to_pack.append(("recipes/recipes.csv", "recipes_csv", _recipes_csv_bytes(pid)))

    # 5. 校准轮次历史（及最新有效校准会话的 CGATS/曲线导出）
    cal_rounds = CalibrationStore().list_for_process(pid, declared_sha or None)
    if cal_rounds:
        cal_bytes = json.dumps(cal_rounds, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        files_to_pack.append(("calibration/rounds.json", "calibration_rounds", cal_bytes))
        latest_sid = str(cal_rounds[0].get("session_id") or "")
        if latest_sid:
            try:
                from .calibration import calibration_report
                from .measurements import MeasurementStore

                sess = MeasurementStore().get_session(latest_sid)
                if sess is not None:
                    cal_rep = calibration_report(process_doc, sess)
                    exp = cal_rep.get("exports") or {}
                    if exp.get("curves_csv"):
                        files_to_pack.append((
                            "calibration/curves.csv",
                            "calibration_curves",
                            str(exp["curves_csv"]).encode("utf-8"),
                        ))
                    if exp.get("characterization_cgats"):
                        files_to_pack.append((
                            "calibration/characterization.cgats",
                            "calibration_cgats",
                            str(exp["characterization_cgats"]).encode("utf-8"),
                        ))
            except Exception:  # noqa: BLE001 —— 校准会话已解绑时仅保留轮次历史
                pass

    # 6. 可选 A4 测控样张
    if include_testform:
        try:
            from .testform import generate_testform

            tf = generate_testform(
                process_name=str(process_doc.get("name", "")),
                dpi=150,
            )
            preview = str(tf.get("preview_b64") or "")
            if "," in preview:
                png_bytes = base64.b64decode(preview.split(",", 1)[1])
                files_to_pack.append(("qc/testform_preview.png", "testform_preview", png_bytes))
        except Exception:  # noqa: BLE001
            pass

    files_to_pack.sort(key=lambda item: item[0])

    file_records: list[dict[str, Any]] = []
    checksum_lines: list[str] = []
    for arcname, role, payload in files_to_pack:
        digest = _sha256_hex(payload)
        size = len(payload)
        file_records.append({
            "path": arcname,
            "role": role,
            "size": size,
            "sha256": digest,
        })
        checksum_lines.append(f"{digest}  {arcname}")

    signoff_doc = release_manifest.get("signoff") or {}
    gate_doc = release_manifest.get("gate") or {}
    release_token = gate_doc.get("release_token") or signoff_doc.get("release_token")
    content_digest = _package_content_digest(
        file_records,
        process_id=pid,
        icc_sha256=icc_full_sha,
        signoff_id=str(signoff_doc.get("id", "")),
        release_token=release_token,
    )

    generated_at = datetime.now().isoformat(timespec="seconds")
    icc_meta = process_doc.get("icc_meta") or {}
    manifest: dict[str, Any] = {
        "schema": DELIVERY_SCHEMA,
        "generator": "color-workshop",
        "generator_version": __version__,
        "generated_at": generated_at,
        "process": {
            "id": pid,
            "name": process_doc.get("name", ""),
            "paper": process_doc.get("paper", ""),
            "ink": process_doc.get("ink", ""),
            "measurement_condition": process_doc.get("measurement_condition", ""),
            "device_space": icc_meta.get("device_space", ""),
            "icc_sha256": icc_full_sha,
            "icc_sha256_short": declared_sha or icc_full_sha[:16],
            "icc_description": icc_meta.get("description", ""),
        },
        "signoff": {
            "id": signoff_doc.get("id", ""),
            "title": signoff_doc.get("title", ""),
            "job_no": signoff_doc.get("job_no", ""),
            "state": signoff_doc.get("state", ""),
            "release_token": release_token,
            "approved_by": (signoff_doc.get("decision") or {}).get("by", ""),
            "approved_at": (signoff_doc.get("decision") or {}).get("at", ""),
        },
        "passport": release_manifest.get("passport"),
        # 对齐 ISO 21812（XJDF）基础意图结构，便于下游 PrintOps / MIS 消费
        "xjdf_intent": {
            "Standard": "ISO 21812 (XJDF-aligned subset)",
            "JobID": signoff_doc.get("job_no") or signoff_doc.get("id") or pid,
            "ProductID": pid,
            "ColorIntent": {
                "ColorSpace": icc_meta.get("device_space", ""),
                "OutputProfileFile": "process/profile.icc",
                "OutputProfileSHA256": icc_full_sha,
                "MeasurementCondition": process_doc.get("measurement_condition") or "Unspecified",
            },
            "MediaIntent": {
                "Substrate": process_doc.get("paper", ""),
                "InkSet": process_doc.get("ink", ""),
            },
            "Audit": {
                "SignoffID": signoff_doc.get("id", ""),
                "ReleaseToken": release_token or "",
                "PassportHash": (release_manifest.get("passport") or {}).get("passport_hash", ""),
            },
        },
        "file_count": len(file_records),
        "files": file_records,
        "package_content_sha256": content_digest,
        "disclaimer": (
            "本交付包由色彩工坊按签样放行门禁组装，用于印前数据交接与防篡改校验；"
            "不包含 CTP 硬件制版指令，亦不等同商业 PDF/X RIP 认证。"
        ),
    }

    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    checksum_bytes = ("\n".join(checksum_lines) + ("\n" if checksum_lines else "")).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("CHECKSUMS.sha256", checksum_bytes)
        for arcname, _role, payload in files_to_pack:
            zf.writestr(arcname, payload)

    zip_bytes = buf.getvalue()
    return zip_bytes, manifest


def verify_release_package(zip_bytes: bytes) -> dict[str, Any]:
    """离线校验标准化交付包（ZIP）：路径安全、全量 SHA-256、CHECKSUMS 与内容摘要。"""
    errors: list[str] = []
    warnings: list[str] = []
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

        if "manifest.json" not in members:
            errors.append("缺少交付清单 manifest.json")
            return {
                "valid": False,
                "checked_files": 0,
                "manifest": None,
                "errors": errors,
                "warnings": warnings,
            }

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"manifest.json 解析失败：{exc}")
            return {
                "valid": False,
                "checked_files": 0,
                "manifest": None,
                "errors": errors,
                "warnings": warnings,
            }

        if not isinstance(manifest, dict) or manifest.get("schema") != DELIVERY_SCHEMA:
            errors.append("manifest.json schema 不匹配（期望 color-workshop.delivery/1）")

        listed = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(listed, list) or not listed:
            errors.append("manifest.json 缺少有效的 files 清单")
            listed = []

        # 解析 CHECKSUMS.sha256 用于交叉校验
        checksum_map: dict[str, str] = {}
        if "CHECKSUMS.sha256" not in members:
            errors.append("缺少 CHECKSUMS.sha256 校验文件")
        else:
            raw_cs = zf.read("CHECKSUMS.sha256").decode("utf-8", errors="replace")
            for line in raw_cs.splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                parts = stripped.split(None, 1)
                if len(parts) == 2:
                    checksum_map[parts[1].strip()] = parts[0].strip().lower()

        member_set = set(members)
        expected_members = {"manifest.json", "CHECKSUMS.sha256"}
        verified_records: list[dict[str, Any]] = []

        for item in listed:
            if not isinstance(item, dict):
                errors.append("files 清单含非法非对象项")
                continue
            path = str(item.get("path") or "")
            exp_sha = str(item.get("sha256") or "").lower()
            exp_size = item.get("size")
            expected_members.add(path)
            if path not in member_set:
                errors.append(f"缺失交付文件：{path}")
                continue
            payload = zf.read(path)
            checked_files += 1
            actual_sha = _sha256_hex(payload)
            if exp_size is not None and len(payload) != int(exp_size):
                errors.append(f"文件体积被篡改：{path}（清单 {exp_size}B，实际 {len(payload)}B）")
            if actual_sha != exp_sha:
                errors.append(f"文件 SHA-256 校验失败：{path}")
            if checksum_map and checksum_map.get(path) != actual_sha:
                errors.append(f"CHECKSUMS.sha256 与实际文件不一致：{path}")
            verified_records.append({"path": path, "size": len(payload), "sha256": actual_sha})

        # 核对包内 ICC 指纹与 manifest 声明一致
        proc_sec = manifest.get("process") if isinstance(manifest, dict) else {}
        declared_icc_sha = str((proc_sec or {}).get("icc_sha256") or "").lower()
        if "process/profile.icc" in member_set and declared_icc_sha:
            icc_actual = _sha256_hex(zf.read("process/profile.icc"))
            if icc_actual != declared_icc_sha:
                errors.append("process/profile.icc 指纹与 manifest.process.icc_sha256 不一致")

        # 核对 package_content_sha256 防清单篡改
        if isinstance(manifest, dict):
            signoff_sec = manifest.get("signoff") or {}
            expected_digest = str(manifest.get("package_content_sha256") or "").lower()
            recomputed = _package_content_digest(
                verified_records,
                process_id=str((proc_sec or {}).get("id") or ""),
                icc_sha256=declared_icc_sha,
                signoff_id=str(signoff_sec.get("id") or ""),
                release_token=signoff_sec.get("release_token"),
            )
            if not expected_digest or recomputed != expected_digest:
                errors.append("package_content_sha256 校验失败（交付清单或关键元数据可能被篡改）")

        extra = sorted(
            m for m in member_set
            if m not in expected_members and not m.endswith("/")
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
