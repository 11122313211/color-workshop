"""纯矢量 PDF N-up 拼版引擎（V0.13 · P1-1）。

面向印前大版输出：
- 基于 ``pypdf`` 表单/内容流坐标变换（``merge_transformed_page``），保持源页矢量文字与图像清晰度，不做栅格化；
- 支持 ``2 / 4 / 8`` 拼及自定义 ``cols × rows`` 网格，内置标准印前大纸规格（SRA3 / A3 / A4 / B3）与自定义尺寸；
- 支持单页多拼（``repeat_single=True``，适合名片/吊牌/标签 Step-and-Repeat）与多页顺序拼版；
- 按 CMYK 全通道套准黑（``1 1 1 1 K``）自动绘制四角裁切线（Crop Marks）、大版四边套准十字标（Registration Marks），
  并可选在大版底边绘制 CMYK 实地 + 50% 灰平衡控墨条；
- 输出后自动执行 ``verify_pdf_render`` 渲染验证防线，防止拼版坐标越界导致空白大版。
"""

from __future__ import annotations

import base64
import io
import math
from pathlib import Path
from typing import Any

from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.generic import ArrayObject, DecodedStreamObject, FloatObject, NameObject

from .pdfx import MAX_PDF_BYTES
from .render_check import DEFAULT_RENDER_DPI, verify_pdf_render

MM_TO_PT = 72.0 / 25.4
PT_TO_MM = 25.4 / 72.0

#: 标准大纸规格（短边×长边 mm）
SHEET_PRESETS_MM: dict[str, tuple[float, float]] = {
    "SRA3": (320.0, 450.0),
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "B3": (353.0, 500.0),
    "SRA4": (225.0, 320.0),
}

#: N-up 预设网格候选（cols, rows），自动择优以最大化单格面积利用率
_NUP_CANDIDATES: dict[int, tuple[tuple[int, int], ...]] = {
    2: ((2, 1), (1, 2)),
    4: ((2, 2), (4, 1), (1, 4)),
    6: ((3, 2), (2, 3)),
    8: ((4, 2), (2, 4)),
    9: ((3, 3),),
    12: ((4, 3), (3, 4)),
    16: ((4, 4),),
}


class ImpositionError(ValueError):
    """拼版参数或输入 PDF 无效。"""


def _resolve_sheet_mm(
    sheet: str,
    *,
    landscape: bool = True,
    sheet_width_mm: float | None = None,
    sheet_height_mm: float | None = None,
) -> tuple[float, float, str]:
    key = (sheet or "SRA3").strip().upper()
    if key == "CUSTOM":
        if sheet_width_mm is None or sheet_height_mm is None:
            raise ImpositionError("自定义纸张（custom）必须同时指定 sheet_width_mm 与 sheet_height_mm")
        w, h = float(sheet_width_mm), float(sheet_height_mm)
        if not (50.0 <= w <= 2000.0 and 50.0 <= h <= 2000.0):
            raise ImpositionError("自定义纸张尺寸必须在 50–2000 mm 范围内")
        return w, h, f"Custom({w:.0f}×{h:.0f}mm)"

    if key not in SHEET_PRESETS_MM:
        supported = ", ".join((*SHEET_PRESETS_MM.keys(), "CUSTOM"))
        raise ImpositionError(f"不支持的纸张规格：{sheet}（可选：{supported}）")

    short_mm, long_mm = SHEET_PRESETS_MM[key]
    w, h = (long_mm, short_mm) if landscape else (short_mm, long_mm)
    orient = "横版" if landscape else "竖版"
    return w, h, f"{key}（{orient} {w:.0f}×{h:.0f}mm）"


def _source_box_pt(page) -> tuple[float, float, float, float]:
    """优先使用 TrimBox 作为成品尺寸基准，缺失时回退 CropBox / MediaBox。"""
    for attr in ("trimbox", "cropbox", "mediabox"):
        box = getattr(page, attr, None)
        if box is not None:
            x0, y0 = float(box.left), float(box.bottom)
            x1, y1 = float(box.right), float(box.top)
            if x1 > x0 and y1 > y0:
                return (x0, y0, x1, y1)
    raise ImpositionError("无法读取源 PDF 页面尺寸盒")


def _choose_grid(
    n_up: int,
    cols: int | None,
    rows: int | None,
    avail_w: float,
    avail_h: float,
    gutter_pt: float,
    src_w: float,
    src_h: float,
) -> tuple[int, int]:
    if cols is not None and rows is not None:
        c, r = int(cols), int(rows)
        if not (1 <= c <= 12 and 1 <= r <= 12):
            raise ImpositionError("自定义拼版行列数必须在 1–12 之间")
        return c, r

    if n_up not in _NUP_CANDIDATES:
        supported = ", ".join(str(k) for k in sorted(_NUP_CANDIDATES))
        raise ImpositionError(f"n_up 仅支持 {supported}（或显式传入 cols 与 rows）")

    best = _NUP_CANDIDATES[n_up][0]
    best_scale = -1.0
    for c, r in _NUP_CANDIDATES[n_up]:
        cell_w = (avail_w - gutter_pt * (c - 1)) / c
        cell_h = (avail_h - gutter_pt * (r - 1)) / r
        if cell_w <= 0 or cell_h <= 0:
            continue
        sc = min(cell_w / src_w, cell_h / src_h)
        if sc > best_scale:
            best_scale = sc
            best = (c, r)
    return best


def _build_marks_stream(
    sheet_w: float,
    sheet_h: float,
    placements: list[tuple[float, float, float, float]],
    *,
    crop_marks: bool,
    registration_marks: bool,
    color_bar: bool,
) -> bytes:
    """构造印前标记矢量 PDF 内容流（全部使用 CMYK 100% 四色套准黑 1 1 1 1 K）。"""
    ops: list[str] = ["q"]

    if crop_marks and placements:
        mark_len = 4.5 * MM_TO_PT
        offset = 1.5 * MM_TO_PT
        ops.append("1 1 1 1 K 0.25 w 0 J")
        for x0, y0, w, h in placements:
            x1, y1 = x0 + w, y0 + h
            # 左下
            ops.append(f"{x0 - offset - mark_len:.2f} {y0:.2f} m {x0 - offset:.2f} {y0:.2f} l S")
            ops.append(f"{x0:.2f} {y0 - offset - mark_len:.2f} m {x0:.2f} {y0 - offset:.2f} l S")
            # 右下
            ops.append(f"{x1 + offset:.2f} {y0:.2f} m {x1 + offset + mark_len:.2f} {y0:.2f} l S")
            ops.append(f"{x1:.2f} {y0 - offset - mark_len:.2f} m {x1:.2f} {y0 - offset:.2f} l S")
            # 左上
            ops.append(f"{x0 - offset - mark_len:.2f} {y1:.2f} m {x0 - offset:.2f} {y1:.2f} l S")
            ops.append(f"{x0:.2f} {y1 + offset:.2f} m {x0:.2f} {y1 + offset + mark_len:.2f} l S")
            # 右上
            ops.append(f"{x1 + offset:.2f} {y1:.2f} m {x1 + offset + mark_len:.2f} {y1:.2f} l S")
            ops.append(f"{x1:.2f} {y1 + offset:.2f} m {x1:.2f} {y1 + offset + mark_len:.2f} l S")

    if registration_marks:
        r = 2.2 * MM_TO_PT
        arm = 3.8 * MM_TO_PT
        k = 0.55228475 * r  # 三次贝塞尔逼近圆
        edge_pad = 6.0 * MM_TO_PT
        centers = [
            (sheet_w / 2.0, sheet_h - edge_pad),
            (edge_pad, sheet_h / 2.0),
            (sheet_w - edge_pad, sheet_h / 2.0),
        ]
        if not color_bar:
            centers.append((sheet_w / 2.0, edge_pad))
        ops.append("1 1 1 1 K 0.3 w")
        for cx, cy in centers:
            # 十字线
            ops.append(f"{cx - arm:.2f} {cy:.2f} m {cx + arm:.2f} {cy:.2f} l S")
            ops.append(f"{cx:.2f} {cy - arm:.2f} m {cx:.2f} {cy + arm:.2f} l S")
            # 圆环
            ops.append(
                f"{cx + r:.2f} {cy:.2f} m "
                f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
                f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
                f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
                f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c S"
            )

    if color_bar:
        # 底边标准 CMYK 实地 + 50%/75% 梯级 + 灰平衡测控条
        patches = (
            (1.0, 0.0, 0.0, 0.0),    # C100
            (0.5, 0.0, 0.0, 0.0),    # C50
            (0.0, 1.0, 0.0, 0.0),    # M100
            (0.0, 0.5, 0.0, 0.0),    # M50
            (0.0, 0.0, 1.0, 0.0),    # Y100
            (0.0, 0.0, 0.5, 0.0),    # Y50
            (0.0, 0.0, 0.0, 1.0),    # K100
            (0.0, 0.0, 0.0, 0.5),    # K50
            (1.0, 1.0, 0.0, 0.0),    # B(CM)
            (0.0, 1.0, 1.0, 0.0),    # R(MY)
            (1.0, 0.0, 1.0, 0.0),    # G(CY)
            (0.5, 0.4, 0.4, 0.0),    # Gray Balance 50%
        )
        pw = 5.5 * MM_TO_PT
        ph = 3.8 * MM_TO_PT
        total_bar_w = pw * len(patches)
        if total_bar_w < sheet_w - 16.0 * MM_TO_PT:
            start_x = (sheet_w - total_bar_w) / 2.0
            bar_y = 3.2 * MM_TO_PT
            ops.append("0 0 0 0.6 K 0.2 w")
            for idx, (c, m, y, k_val) in enumerate(patches):
                px = start_x + idx * pw
                ops.append(f"{c:.2f} {m:.2f} {y:.2f} {k_val:.2f} k {px:.2f} {bar_y:.2f} {pw:.2f} {ph:.2f} re B")

    ops.append("Q")
    return ("\n".join(ops) + "\n").encode("ascii")


def _out_filename(filename: str, n_up: int, sheet_tag: str) -> str:
    stem = Path(filename or "job.pdf").stem or "job"
    clean_sheet = sheet_tag.split("（", 1)[0].split("(", 1)[0].strip() or "sheet"
    return f"{stem}-{n_up}up-{clean_sheet}.pdf"


def impose_pdf(
    pdf_bytes: bytes,
    *,
    n_up: int = 4,
    cols: int | None = None,
    rows: int | None = None,
    sheet: str = "SRA3",
    landscape: bool = True,
    sheet_width_mm: float | None = None,
    sheet_height_mm: float | None = None,
    gutter_mm: float = 4.0,
    margin_mm: float = 12.0,
    crop_marks: bool = True,
    registration_marks: bool = True,
    color_bar: bool = True,
    repeat_single: bool = False,
    allow_upscale: bool = False,
    filename: str = "",
    run_render_check: bool = True,
) -> dict[str, Any]:
    """对输入 PDF 执行纯矢量 N-up 拼版并绘制印前标记。"""
    if not pdf_bytes or pdf_bytes[:5] != b"%PDF-":
        raise ImpositionError("输入文件不是有效的 PDF（缺少 %PDF- 文件头）")
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise ImpositionError(f"PDF 过大（>{MAX_PDF_BYTES // 1024 // 1024}MB）")

    gutter_mm = float(gutter_mm)
    margin_mm = float(margin_mm)
    if not (0.0 <= gutter_mm <= 50.0):
        raise ImpositionError("gutter_mm 必须在 0–50 mm 范围内")
    if not (4.0 <= margin_mm <= 60.0):
        raise ImpositionError("margin_mm 必须在 4–60 mm 范围内")

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as exc:  # noqa: BLE001
        raise ImpositionError(f"PDF 解析失败：{exc}") from exc

    if reader.is_encrypted:
        raise ImpositionError("PDF 已加密，无法拼版，请先解密")
    if not reader.pages:
        raise ImpositionError("PDF 不包含任何页面")

    sheet_w_mm, sheet_h_mm, sheet_label = _resolve_sheet_mm(
        sheet,
        landscape=landscape,
        sheet_width_mm=sheet_width_mm,
        sheet_height_mm=sheet_height_mm,
    )
    sheet_w = sheet_w_mm * MM_TO_PT
    sheet_h = sheet_h_mm * MM_TO_PT
    margin_pt = margin_mm * MM_TO_PT
    gutter_pt = gutter_mm * MM_TO_PT
    bottom_extra = (4.0 * MM_TO_PT) if color_bar else 0.0

    avail_w = sheet_w - 2.0 * margin_pt
    avail_h = sheet_h - 2.0 * margin_pt - bottom_extra
    if avail_w <= 20.0 or avail_h <= 20.0:
        raise ImpositionError("大纸边距过大，有效拼版区域不足")

    first_box = _source_box_pt(reader.pages[0])
    src_w_ref = first_box[2] - first_box[0]
    src_h_ref = first_box[3] - first_box[1]

    grid_cols, grid_rows = _choose_grid(
        int(n_up), cols, rows, avail_w, avail_h, gutter_pt, src_w_ref, src_h_ref,
    )
    per_sheet = grid_cols * grid_rows
    cell_w = (avail_w - gutter_pt * (grid_cols - 1)) / grid_cols
    cell_h = (avail_h - gutter_pt * (grid_rows - 1)) / grid_rows
    if cell_w <= 10.0 or cell_h <= 10.0:
        raise ImpositionError("拼版行列过密或页间距过大，单格面积不足")

    source_pages = list(reader.pages)
    if repeat_single and len(source_pages) == 1:
        pages_to_place = source_pages * per_sheet
    else:
        pages_to_place = source_pages

    writer = PdfWriter()
    applied_scales: list[float] = []
    sheet_count = math.ceil(len(pages_to_place) / per_sheet)

    for s_idx in range(sheet_count):
        batch = pages_to_place[s_idx * per_sheet : (s_idx + 1) * per_sheet]
        sheet_page = PageObject.create_blank_page(width=sheet_w, height=sheet_h)
        sheet_page[NameObject("/TrimBox")] = ArrayObject([
            FloatObject(0.0), FloatObject(0.0), FloatObject(sheet_w), FloatObject(sheet_h),
        ])
        placements: list[tuple[float, float, float, float]] = []

        for slot_idx, src_page in enumerate(batch):
            col = slot_idx % grid_cols
            row = slot_idx // grid_cols
            bx0, by0, bx1, by1 = _source_box_pt(src_page)
            pw = bx1 - bx0
            ph = by1 - by0
            scale = min(cell_w / pw, cell_h / ph)
            if not allow_upscale:
                scale = min(1.0, scale)
            applied_scales.append(scale)

            draw_w = pw * scale
            draw_h = ph * scale
            # 从上到下、从左到右排列
            cell_x = margin_pt + col * (cell_w + gutter_pt)
            cell_y = sheet_h - margin_pt - (row + 1) * cell_h - row * gutter_pt
            tx = cell_x + (cell_w - draw_w) / 2.0
            ty = cell_y + (cell_h - draw_h) / 2.0

            transform = (
                Transformation()
                .translate(tx=-bx0, ty=-by0)
                .scale(sx=scale, sy=scale)
                .translate(tx=tx, ty=ty)
            )
            sheet_page.merge_transformed_page(src_page, transform)
            placements.append((tx, ty, draw_w, draw_h))

        # 叠加矢量印前标记页（裁切线/套准标/CMYK 测控条）
        if crop_marks or registration_marks or color_bar:
            marks_page = PageObject.create_blank_page(width=sheet_w, height=sheet_h)
            stream = DecodedStreamObject()
            stream.set_data(
                _build_marks_stream(
                    sheet_w,
                    sheet_h,
                    placements,
                    crop_marks=crop_marks,
                    registration_marks=registration_marks,
                    color_bar=color_bar,
                )
            )
            marks_page[NameObject("/Contents")] = stream
            sheet_page.merge_page(marks_page)

        writer.add_page(sheet_page)

    out_buf = io.BytesIO()
    writer.write(out_buf)
    out_bytes = out_buf.getvalue()

    render_verification = (
        verify_pdf_render(out_bytes, dpi=DEFAULT_RENDER_DPI)
        if run_render_check
        else None
    )

    out_name = _out_filename(filename, per_sheet, sheet_label)
    min_scale = round(min(applied_scales), 4) if applied_scales else 1.0
    return {
        "filename": out_name,
        "file_b64": "data:application/pdf;base64," + base64.b64encode(out_bytes).decode("ascii"),
        "source_pages": len(source_pages),
        "placed_slots": len(pages_to_place),
        "output_sheets": sheet_count,
        "layout": {
            "n_up": per_sheet,
            "cols": grid_cols,
            "rows": grid_rows,
            "repeat_single": bool(repeat_single and len(source_pages) == 1),
            "gutter_mm": round(gutter_mm, 2),
            "margin_mm": round(margin_mm, 2),
        },
        "sheet": {
            "preset": sheet_label,
            "size_mm": [round(sheet_w_mm, 1), round(sheet_h_mm, 1)],
            "landscape": bool(landscape),
        },
        "scale": min_scale,
        "marks": {
            "crop_marks": bool(crop_marks),
            "registration_marks": bool(registration_marks),
            "color_bar": bool(color_bar),
        },
        "render_verification": render_verification,
    }
