"""专色色域与光谱核验引擎（纯色彩工程核心，保留自 CxF3 / CSV 专色核验链路）。

对印刷专色清单（支持 CxF3 光谱、显式 Lab / CMYK / RGB / Hex 或工程参考名称），
自动识别刀模/印后技术专色与金属专色，对其余油墨专色调用工艺 ICC 高精度反查引擎
计算最优四色分色模拟值、真实 CIEDE2000（ΔE00）与多光源色偏预览。
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..algorithms.core import convert_color
from .compensation import CompensationStore
from .flywheel import FlywheelStore
from .recipe import forward_query, predict_recipe

#: 技术/印后非四色模拟专色（刀模、压痕、烫金、局部光油等，不按四色色域误报）
_TECHNICAL_SPOT_RE = re.compile(
    r"(cut\s*_?contour|dieline|die\b|crease|fold|score|perf|kiss\s*cut|"
    r"varnish|spot\s*uv|uv\b|foil|emboss|deboss|white\s*ink|glue|knockout|"
    r"刀线|刀模|裁切|压痕|折线|折痕|烫金|烫银|光油|击凸|压凹|白墨|粘口)",
    re.IGNORECASE,
)

#: 金属专色（无法由四色油墨物理模拟金属光泽，单独提醒）
_METALLIC_SPOT_RE = re.compile(
    r"(pantone\s*(87[1-7]|80[1-9]|8[1-6]\d)\s*c?|metallic|gold|silver|铜金|青金|专金|专银)",
    re.IGNORECASE,
)

#: 常用 Pantone Coated 工程参考近似 Lab（D50/2°，仅供色域初筛参考，非官方授权色库）
_REFERENCE_SPOT_LABS: dict[str, tuple[float, float, float]] = {
    "PANTONE 485 C": (48.0, 68.0, 56.0),
    "PANTONE 186 C": (44.0, 66.0, 38.0),
    "PANTONE 185 C": (47.0, 69.0, 44.0),
    "PANTONE 032 C": (52.0, 68.0, 41.0),
    "PANTONE 021 C": (60.0, 64.0, 74.0),
    "PANTONE 151 C": (64.0, 54.0, 76.0),
    "PANTONE 165 C": (59.0, 61.0, 66.0),
    "PANTONE 109 C": (84.0, 5.0, 94.0),
    "PANTONE 116 C": (82.0, 12.0, 92.0),
    "PANTONE 123 C": (79.0, 18.0, 82.0),
    "PANTONE 348 C": (46.0, -56.0, 29.0),
    "PANTONE 355 C": (51.0, -64.0, 36.0),
    "PANTONE 375 C": (74.0, -45.0, 66.0),
    "PANTONE 3272 C": (58.0, -48.0, -4.0),
    "PANTONE 300 C": (42.0, -10.0, -54.0),
    "PANTONE 286 C": (33.0, 12.0, -60.0),
    "PANTONE 293 C": (35.0, 4.0, -58.0),
    "PANTONE 2597 C": (28.0, 45.0, -48.0),
    "PANTONE 2685 C": (21.0, 34.0, -46.0),
    "PANTONE 219 C": (49.0, 72.0, -6.0),
    "PANTONE REFLEX BLUE C": (19.0, 26.0, -66.0),
    "PANTONE PROCESS BLUE C": (50.0, -24.0, -48.0),
    "PANTONE RHODAMINE RED C": (50.0, 76.0, -14.0),
    "PANTONE WARM RED C": (54.0, 66.0, 48.0),
    "PANTONE BLACK C": (18.0, 0.5, 1.0),
    "PANTONE COOL GRAY 11 C": (37.0, -0.5, -2.5),
    "PANTONE COOL GRAY 7 C": (62.0, -0.5, -2.0),
}


def _normalize_spot_key(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(name or "").strip().upper())
    cleaned = re.sub(r"^PMS\s+", "PANTONE ", cleaned)
    cleaned = re.sub(r"(\d)C$", r"\1 C", cleaned)
    return cleaned


def _hex_to_rgb(hex_str: str) -> list[float] | None:
    s = str(hex_str or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return None
    return [float(int(s[0:2], 16)), float(int(s[2:4], 16)), float(int(s[4:6], 16))]


def check_spot_colors(
    process_doc: dict,
    icc_bytes: bytes,
    spots: list[str | dict[str, Any]],
    *,
    tolerance: float = 2.0,
    max_rounds: int = 4,
    device_bias: list[float] | None = None,
) -> dict:
    """检查专色清单是否在目标工艺色域内，计算真实 CIEDE2000（ΔE00）与最优四色分色值。"""
    device_space = str((process_doc.get("icc_meta") or {}).get("device_space", "CMYK")).upper()
    pid = str(process_doc.get("id", ""))
    flywheel_model = None
    if device_bias is None and pid and process_doc.get("icc_sha256"):
        flywheel_model = FlywheelStore().load_model(pid, icc_bytes, device_space, process_doc["icc_sha256"])
        if flywheel_model is None:
            device_bias = CompensationStore().bias_for_predict(pid, process_doc["icc_sha256"])

    items: list[dict] = []
    in_gamut_count = 0
    out_of_gamut_count = 0
    borderline_count = 0
    technical_count = 0
    unknown_count = 0
    max_delta_e: float | None = None

    for raw in spots or []:
        if isinstance(raw, str):
            name = raw.strip()
            spec: dict[str, Any] = {"name": name}
        elif isinstance(raw, dict):
            name = str(raw.get("name") or raw.get("label") or "").strip()
            spec = raw
        else:
            continue
        if not name:
            continue

        if _TECHNICAL_SPOT_RE.search(name):
            technical_count += 1
            items.append({
                "name": name,
                "category": "technical",
                "source": "name_rule",
                "target_lab": None,
                "predicted_lab": None,
                "recommended_recipe": None,
                "delta_e": None,
                "tolerance": float(tolerance),
                "in_gamut": None,
                "risk": "technical",
                "verdict": "verified",
                "message": "刀模/印后工艺专色（非四色模拟油墨），需保持独立专色图层与叠印属性",
            })
            continue

        is_metallic = bool(_METALLIC_SPOT_RE.search(name))
        target_lab: list[float] | None = None
        source = "unknown"
        spectral_preview: dict[str, Any] | None = None

        raw_spectral = spec.get("spectral")
        if isinstance(raw_spectral, dict) and len(raw_spectral) >= 4:
            try:
                from ..algorithms.core import delta_e as _calc_de
                from .cgats import integrate_lab
                from .spectral import DEFAULT_CONDITIONS, normalize_spectral

                norm_sp = normalize_spectral(raw_spectral)
                cond_labs = {
                    cond: [round(float(v), 2) for v in integrate_lab(norm_sp, cond, "2")]
                    for cond in DEFAULT_CONDITIONS
                }
                d50_lab = cond_labs["D50"]
                shifts = {
                    cond: round(float(_calc_de(d50_lab, lab_val, "cie2000")), 2)
                    for cond, lab_val in cond_labs.items()
                    if cond != "D50"
                }
                worst_cond = max(shifts, key=shifts.get) if shifts else "D50"
                spectral_preview = {
                    "wavelengths": len(norm_sp),
                    "range_nm": [min(norm_sp), max(norm_sp)],
                    "labs": cond_labs,
                    "illuminant_shift_vs_d50": shifts,
                    "max_shift_de": shifts.get(worst_cond, 0.0),
                    "worst_illuminant": worst_cond,
                }
                if spec.get("lab_from_spectral") or spec.get("lab") is None:
                    target_lab = list(d50_lab)
                    source = "spectral_d50"
            except Exception:  # noqa: BLE001
                spectral_preview = None

        raw_lab = spec.get("lab")
        if target_lab is None and isinstance(raw_lab, (list, tuple)) and len(raw_lab) == 3:
            try:
                vals = [float(v) for v in raw_lab]
                if all(math.isfinite(v) for v in vals):
                    target_lab = vals
                    source = "cxf_lab" if spec.get("cxf_id") else "explicit_lab"
            except (TypeError, ValueError):
                target_lab = None

        if target_lab is None:
            norm = _normalize_spot_key(name)
            if norm in _REFERENCE_SPOT_LABS:
                target_lab = list(_REFERENCE_SPOT_LABS[norm])
                source = "reference_table"

        if target_lab is None and isinstance(spec.get("cmyk"), (list, tuple)) and len(spec["cmyk"]) == 4:
            if device_space == "CMYK":
                try:
                    cmyk_vals = [float(v) for v in spec["cmyk"]]
                    if all(math.isfinite(v) for v in cmyk_vals):
                        fwd = forward_query(icc_bytes, device_space, cmyk_vals, flywheel_model=flywheel_model)
                        target_lab = [float(v) for v in fwd["lab"]]
                        source = "device_cmyk"
                except Exception:  # noqa: BLE001
                    target_lab = None

        if target_lab is None:
            rgb_vals: list[float] | None = None
            if isinstance(spec.get("rgb"), (list, tuple)) and len(spec["rgb"]) == 3:
                try:
                    cand = [float(v) for v in spec["rgb"]]
                    if all(math.isfinite(v) for v in cand):
                        rgb_vals = cand
                except (TypeError, ValueError):
                    rgb_vals = None
            elif spec.get("hex"):
                rgb_vals = _hex_to_rgb(str(spec["hex"]))
            if rgb_vals is not None:
                lab = convert_color(tuple(rgb_vals), "srgb", "lab")
                target_lab = [round(float(lab[0]), 2), round(float(lab[1]), 2), round(float(lab[2]), 2)]
                source = "converted_srgb"

        if is_metallic and target_lab is None:
            out_of_gamut_count += 1
            items.append({
                "name": name,
                "category": "metallic",
                "source": "name_rule",
                "target_lab": None,
                "predicted_lab": None,
                "recommended_recipe": None,
                "delta_e": None,
                "tolerance": float(tolerance),
                "in_gamut": False,
                "risk": "out_of_gamut",
                "verdict": "warning",
                "message": "金属专色无法由 CMYK 四色模拟金属光泽，必须配置独立金属专色墨路或烫印工艺",
            })
            continue

        if target_lab is None:
            unknown_count += 1
            items.append({
                "name": name,
                "category": "ink",
                "source": "unknown",
                "target_lab": None,
                "predicted_lab": None,
                "recommended_recipe": None,
                "delta_e": None,
                "tolerance": float(tolerance),
                "in_gamut": None,
                "risk": "unknown",
                "verdict": "warning",
                "message": "未提供专色 Lab/RGB/CMYK 色值且不在内置参考表中，请导入 CxF3 光谱或实测 Lab",
            })
            continue

        pred = predict_recipe(
            icc_bytes,
            device_space,
            tuple(target_lab),
            tolerance=tolerance,
            method="cie2000",
            max_rounds=max_rounds,
            device_bias=device_bias,
            flywheel_model=flywheel_model,
        )
        de = round(float(pred["delta_e"]), 2)
        if max_delta_e is None or de > max_delta_e:
            max_delta_e = de

        in_gamut = de <= tolerance
        if in_gamut:
            in_gamut_count += 1
            risk = "in_gamut"
            verdict = "verified"
            msg = f"在当前工艺色域内（ΔE00 = {de:.2f} ≤ {tolerance:.1f}），可用四色分色模拟"
        elif de <= max(tolerance + 1.5, 3.5):
            borderline_count += 1
            risk = "borderline"
            verdict = "warning"
            msg = f"色域边缘临界（ΔE00 = {de:.2f} > {tolerance:.1f}），建议打样确认"
        else:
            out_of_gamut_count += 1
            risk = "out_of_gamut"
            verdict = "rejected"
            msg = f"超出当前工艺色域（最优四色模拟 ΔE00 = {de:.2f} > {tolerance:.1f}），建议保留独立专色墨路"

        if source == "reference_table":
            msg += "（目标 Lab 来自工程近似参考，合同色请以实测 Lab / CxF3 光谱为准）"

        items.append({
            "name": name,
            "category": "metallic" if is_metallic else "ink",
            "source": source,
            "target_lab": [round(float(v), 2) for v in target_lab],
            "predicted_lab": [round(float(v), 2) for v in pred["predicted_lab"]],
            "recommended_recipe": pred["recipe"],
            "delta_e": de,
            "tolerance": float(tolerance),
            "in_gamut": in_gamut,
            "risk": risk,
            "verdict": verdict,
            "message": msg,
            **({"spectral_preview": spectral_preview} if spectral_preview else {}),
        })

    if out_of_gamut_count > 0:
        overall_verdict = "rejected"
    elif borderline_count > 0 or unknown_count > 0:
        overall_verdict = "warning"
    else:
        overall_verdict = "verified"

    return {
        "process_id": pid,
        "process_name": process_doc.get("name", ""),
        "device_space": device_space,
        "icc_sha256": process_doc.get("icc_sha256", ""),
        "flywheel_applied": flywheel_model is not None,
        "tolerance": float(tolerance),
        "verdict": overall_verdict,
        "summary": {
            "total": len(items),
            "in_gamut": in_gamut_count,
            "borderline": borderline_count,
            "out_of_gamut": out_of_gamut_count,
            "technical": technical_count,
            "unknown": unknown_count,
            "max_delta_e": max_delta_e,
        },
        "items": items,
        "note": "内置参考表仅为工程初筛近似 Lab（非授权色库），精确合同专色请以 CxF3 光谱或分光实测 Lab 为准。",
    }
