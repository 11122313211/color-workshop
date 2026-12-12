"""ISO 17972-1（CxF3 / CxF/X-4）与 CSV/TSV 专色色库解析引擎（V0.13 · P1-2）。

设计原则：
- 零第三方 XML 依赖（纯标准库 ``xml.etree.ElementTree`` + XXE/DTD 实体扩展防护）；
- 兼容带命名空间（``cc:`` / ``cxf:``）与无命名空间的 CxF3 文档，支持 ``ColorCIELab``、
  ``ReflectanceSpectrum``、``ColorCMYK`` / ``ColorRGB`` / ``ColorSRGB`` 与 ``ColorSpecification``；
- 同步支持标准 CSV / TSV 专色表（``name,L,a,b`` 及可选 ``C,M,Y,K`` / ``R,G,B`` / ``hex`` / 光谱列）；
- 不内置任何受版权保护的商业色库，全部走用户自有 CxF3 / CSV 专色资产导入。
"""

from __future__ import annotations

import csv
import io
import math
import re
import xml.etree.ElementTree as ET
from typing import Any

from .cgats import WL_GRID, integrate_lab

MAX_CXF_BYTES = 10 * 1024 * 1024
MAX_SPOTS_PER_FILE = 256

_DTD_OR_ENTITY_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_WL_COL_RE = re.compile(r"^(?:nm|r|wl|spec(?:tral)?_?)?(\d{3})(?:nm)?$", re.IGNORECASE)
_SPECTRAL_MIN_WL = int(WL_GRID[0])
_SPECTRAL_MAX_WL = int(WL_GRID[-1])


class CxfParseError(ValueError):
    """CxF3 / CSV 专色文件解析失败。"""


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _find_child(elem: ET.Element, *names: str) -> ET.Element | None:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_name(child.tag).lower() in wanted:
            return child
    return None


def _iter_descendants(elem: ET.Element, *names: str):
    wanted = {n.lower() for n in names}
    for node in elem.iter():
        if _local_name(node.tag).lower() in wanted:
            yield node


def _parse_float(text: str | None) -> float | None:
    if text is None:
        return None
    cleaned = text.strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _decode_text(raw: bytes | str) -> str:
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise CxfParseError("无法识别文件文本编码")


def _extract_specs(root: ET.Element) -> dict[str, dict[str, Any]]:
    specs: dict[str, dict[str, Any]] = {}
    for node in _iter_descendants(root, "ColorSpecification"):
        spec_id = (node.attrib.get("Id") or node.attrib.get("id") or "").strip()
        if not spec_id:
            continue
        info: dict[str, Any] = {"id": spec_id}
        tristim = _find_child(node, "TristimulusSpec")
        if tristim is not None:
            ill = _find_child(tristim, "Illuminant")
            obs = _find_child(tristim, "Observer")
            if ill is not None and (ill.text or "").strip():
                info["illuminant"] = (ill.text or "").strip()
            if obs is not None and (obs.text or "").strip():
                info["observer"] = (obs.text or "").strip()
        mspec = _find_child(node, "MeasurementSpec")
        if mspec is not None:
            mtype = _find_child(mspec, "MeasurementType")
            if mtype is not None and (mtype.text or "").strip():
                info["measurement_type"] = (mtype.text or "").strip()
            wl_range = _find_child(mspec, "WavelengthRange")
            if wl_range is not None:
                start = _parse_float(wl_range.attrib.get("StartWL"))
                inc = _parse_float(wl_range.attrib.get("Increment"))
                if start is not None:
                    info["start_wl"] = int(round(start))
                if inc is not None and inc > 0:
                    info["increment"] = int(round(inc))
            for uv_tag in _iter_descendants(mspec, "UVFilter", "MeasurementCondition"):
                val = (uv_tag.text or "").strip()
                if val:
                    info["uv_filter"] = val
        specs[spec_id] = info
    return specs


def _parse_cxf3_xml(raw_bytes: bytes, filename: str = "") -> dict[str, Any]:
    if len(raw_bytes) > MAX_CXF_BYTES:
        raise CxfParseError(f"CxF 文件过大（>{MAX_CXF_BYTES // 1024 // 1024}MB）")
    if _DTD_OR_ENTITY_RE.search(raw_bytes):
        raise CxfParseError("出于安全防护，拒绝包含 DOCTYPE 或 ENTITY 声明的 XML 文件")

    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise CxfParseError(f"CxF XML 语法无效：{exc}") from exc

    if _local_name(root.tag).lower() not in ("cxf", "colorcollection", "objectcollection"):
        raise CxfParseError(f"不是有效的 CxF3 文档（根元素为 <{_local_name(root.tag)}>）")

    specs = _extract_specs(root)
    warnings: list[str] = []
    spots: list[dict[str, Any]] = []

    objects = list(_iter_descendants(root, "Object"))
    if not objects:
        raise CxfParseError("CxF 文档中未找到任何 Object 专色条目")

    for idx, obj in enumerate(objects):
        if len(spots) >= MAX_SPOTS_PER_FILE:
            warnings.append(f"专色数量超过单次上限 {MAX_SPOTS_PER_FILE}，已截断剩余条目")
            break

        name = (obj.attrib.get("Name") or obj.attrib.get("Id") or f"Spot_{idx + 1}").strip()
        obj_id = (obj.attrib.get("Id") or "").strip()
        obj_type = (obj.attrib.get("ObjectType") or "").strip()

        spot: dict[str, Any] = {"name": name}
        if obj_id:
            spot["cxf_id"] = obj_id
        if obj_type:
            spot["object_type"] = obj_type

        # 1. ColorCIELab
        for lab_node in _iter_descendants(obj, "ColorCIELab"):
            l_el = _find_child(lab_node, "L")
            a_el = _find_child(lab_node, "A")
            b_el = _find_child(lab_node, "B")
            lv = _parse_float(l_el.text if l_el is not None else None)
            av = _parse_float(a_el.text if a_el is not None else None)
            bv = _parse_float(b_el.text if b_el is not None else None)
            if lv is not None and av is not None and bv is not None:
                spot["lab"] = [round(lv, 4), round(av, 4), round(bv, 4)]
                cs_ref = (lab_node.attrib.get("ColorSpecification") or "").strip()
                if cs_ref and cs_ref in specs:
                    spot["color_spec"] = specs[cs_ref]
                break

        # 2. ReflectanceSpectrum
        for sp_node in _iter_descendants(obj, "ReflectanceSpectrum"):
            cs_ref = (sp_node.attrib.get("ColorSpecification") or "").strip()
            spec_info = specs.get(cs_ref, {})
            start_wl = _parse_float(sp_node.attrib.get("StartWL"))
            if start_wl is None:
                start_wl = float(spec_info.get("start_wl", 380))
            inc = _parse_float(
                sp_node.attrib.get("Increment")
                or sp_node.attrib.get("WavelengthIncrement")
            )
            if inc is None or inc <= 0:
                inc = float(spec_info.get("increment", 10))

            tokens = (sp_node.text or "").split()
            vals = [_parse_float(t) for t in tokens]
            valid_vals = [v for v in vals if v is not None]
            if len(valid_vals) >= 4:
                spectral: dict[int, float] = {}
                for k, v in enumerate(valid_vals):
                    wl = int(round(start_wl + k * inc))
                    if _SPECTRAL_MIN_WL <= wl <= _SPECTRAL_MAX_WL:
                        spectral[wl] = round(v, 6)
                if len(spectral) >= 4:
                    spot["spectral"] = spectral
                    if cs_ref and cs_ref in specs:
                        spot.setdefault("color_spec", specs[cs_ref])
                    # 无显式 Lab 时从光谱在 D50/2° 下真实积分
                    if "lab" not in spot:
                        d50 = integrate_lab(spectral, "D50", "2")
                        spot["lab"] = [round(float(x), 4) for x in d50]
                        spot["lab_from_spectral"] = True
                    break

        # 3. ColorCMYK（兼容 Cyan/Magenta/Yellow/Black，0–100%）
        for cmyk_node in _iter_descendants(obj, "ColorCMYK"):
            vals = []
            for tag in ("Cyan", "Magenta", "Yellow", "Black"):
                child = _find_child(cmyk_node, tag)
                vals.append(_parse_float(child.text if child is not None else None))
            if all(v is not None for v in vals):
                cmyk = [float(v) for v in vals if v is not None]
                if max(cmyk) <= 1.0 and any(v > 0 for v in cmyk):
                    cmyk = [round(v * 100.0, 2) for v in cmyk]
                spot["cmyk"] = cmyk
                break

        # 4. ColorRGB / ColorSRGB（0–255）
        for rgb_node in _iter_descendants(obj, "ColorSRGB", "ColorRGB"):
            vals = []
            for tag in ("R", "G", "B"):
                child = _find_child(rgb_node, tag)
                vals.append(_parse_float(child.text if child is not None else None))
            if all(v is not None for v in vals):
                rgb = [float(v) for v in vals if v is not None]
                if max(rgb) <= 1.0 and any(v > 0 for v in rgb):
                    rgb = [round(v * 255.0, 2) for v in rgb]
                spot["rgb"] = rgb
                break

        spots.append(spot)

    return {
        "format": "cxf3",
        "filename": filename,
        "count": len(spots),
        "spots": spots,
        "specifications": specs,
        "warnings": warnings,
    }


def _parse_spot_csv(text: str, filename: str = "") -> dict[str, Any]:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise CxfParseError("CSV 专色表为空")

    sample = "\n".join(lines[:5])
    delimiter = "\t" if "\t" in lines[0] and "," not in lines[0] else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
        delimiter = dialect.delimiter
    except csv.Error:
        pass

    reader = csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    if not reader.fieldnames:
        raise CxfParseError("CSV 缺少表头")

    norm_map: dict[str, str] = {}
    spectral_cols: list[tuple[int, str]] = []
    for raw_col in reader.fieldnames:
        col = (raw_col or "").strip()
        key = col.lower().replace("*", "").replace(" ", "_")
        norm_map[key] = col
        m = _WL_COL_RE.match(col)
        if m:
            wl = int(m.group(1))
            if _SPECTRAL_MIN_WL <= wl <= _SPECTRAL_MAX_WL:
                spectral_cols.append((wl, col))

    def _pick(*candidates: str) -> str | None:
        for cand in candidates:
            if cand in norm_map:
                return norm_map[cand]
        return None

    name_col = _pick("name", "spot", "spot_name", "label", "id", "sample_name", "名称", "专色名")
    l_col = _pick("l", "lab_l", "cie_l", "l_star")
    a_col = _pick("a", "lab_a", "cie_a", "a_star")
    b_col = _pick("b", "lab_b", "cie_b", "b_star")
    c_col = _pick("c", "cyan", "cmyk_c")
    m_col = _pick("m", "magenta", "cmyk_m")
    y_col = _pick("y", "yellow", "cmyk_y")
    k_col = _pick("k", "black", "cmyk_k")
    r_col = _pick("r", "red", "rgb_r")
    g_col = _pick("g", "green", "rgb_g")
    bl_col = _pick("blue", "rgb_b")
    hex_col = _pick("hex", "color_hex")

    if not any((l_col and a_col and b_col, c_col and m_col and y_col and k_col, hex_col, spectral_cols)):
        raise CxfParseError("CSV 未检测到有效色值列（需含 L/a/b、C/M/Y/K、hex 或 380–730nm 光谱列）")

    spots: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, row in enumerate(reader, start=1):
        if len(spots) >= MAX_SPOTS_PER_FILE:
            warnings.append(f"专色数量超过单次上限 {MAX_SPOTS_PER_FILE}，已截断剩余条目")
            break
        name = str(row.get(name_col) or f"Spot_{idx}").strip() if name_col else f"Spot_{idx}"
        if not name:
            name = f"Spot_{idx}"
        spot: dict[str, Any] = {"name": name}

        if l_col and a_col and b_col:
            lv = _parse_float(row.get(l_col))
            av = _parse_float(row.get(a_col))
            bv = _parse_float(row.get(b_col))
            if lv is not None and av is not None and bv is not None:
                spot["lab"] = [round(lv, 4), round(av, 4), round(bv, 4)]

        if spectral_cols:
            spec_dict: dict[int, float] = {}
            for wl, col in spectral_cols:
                val = _parse_float(row.get(col))
                if val is not None:
                    spec_dict[wl] = round(val, 6)
            if len(spec_dict) >= 4:
                spot["spectral"] = dict(sorted(spec_dict.items()))
                if "lab" not in spot:
                    d50 = integrate_lab(spot["spectral"], "D50", "2")
                    spot["lab"] = [round(float(x), 4) for x in d50]
                    spot["lab_from_spectral"] = True

        if c_col and m_col and y_col and k_col:
            vals = [_parse_float(row.get(col)) for col in (c_col, m_col, y_col, k_col)]
            if all(v is not None for v in vals):
                spot["cmyk"] = [float(v) for v in vals if v is not None]

        if r_col and g_col and bl_col:
            vals = [_parse_float(row.get(col)) for col in (r_col, g_col, bl_col)]
            if all(v is not None for v in vals):
                spot["rgb"] = [float(v) for v in vals if v is not None]

        if hex_col and row.get(hex_col):
            spot["hex"] = str(row.get(hex_col)).strip()

        spots.append(spot)

    if not spots:
        raise CxfParseError("CSV 未解析到有效专色记录")

    return {
        "format": "csv",
        "filename": filename,
        "count": len(spots),
        "spots": spots,
        "specifications": {},
        "warnings": warnings,
    }


def parse_spot_palette(raw: bytes | str, filename: str = "") -> dict[str, Any]:
    """自动识别并解析 CxF3（ISO 17972-1 XML）或 CSV/TSV 专色表。"""
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    if not raw_bytes.strip():
        raise CxfParseError("专色文件内容为空")
    if len(raw_bytes) > MAX_CXF_BYTES:
        raise CxfParseError(f"专色文件过大（>{MAX_CXF_BYTES // 1024 // 1024}MB）")

    stripped = raw_bytes.lstrip()
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if stripped.startswith(b"<") or ext in ("cxf", "xml"):
        return _parse_cxf3_xml(raw_bytes, filename=filename)
    return _parse_spot_csv(_decode_text(raw_bytes), filename=filename)
