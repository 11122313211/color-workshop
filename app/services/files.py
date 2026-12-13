"""色彩图像处理：图像色彩预检与经工艺 ICC 的软打样/分色转换。"""

from __future__ import annotations

import base64
import hashlib
import io
import threading
from collections import OrderedDict

import numpy as np
from PIL import Image, ImageCms

from ..algorithms.core import delta_e_batch
from .processes import ProcessStore

_INTENT_MAP = {
    "perceptual": ImageCms.Intent.PERCEPTUAL,
    "saturation": ImageCms.Intent.SATURATION,
    "relative_colorimetric": ImageCms.Intent.RELATIVE_COLORIMETRIC,
    "absolute_colorimetric": ImageCms.Intent.ABSOLUTE_COLORIMETRIC,
}

_XFORM_CACHE_MAX = 32
_XFORM_TLS = threading.local()
DEFAULT_OOG_DE_THRESHOLD = 3.0


def preflight(data: bytes, filename: str = "") -> dict:
    """图像色彩预检：格式、模式、尺寸、DPI、嵌入 ICC 元数据与主导色。"""
    if data[:5] == b"%PDF-":
        raise ValueError("当前版本专注图像色彩工程转换，请将 PDF 导出为图像后再做色彩分析与转换")
    img = Image.open(io.BytesIO(data))
    icc_profile_bytes = img.info.get("icc_profile")

    issues: list[dict] = []

    if icc_profile_bytes:
        embedded_sha = hashlib.sha256(icc_profile_bytes).hexdigest()
        try:
            embedded = ProcessStore.parse_meta(icc_profile_bytes)
        except Exception:  # noqa: BLE001
            embedded = {}
            issues.append({
                "level": "warn",
                "message": "文件嵌入了 ICC profile 但无法解析，建议重新导出文件",
            })
        embedded = {**embedded, "sha256": embedded_sha}
        if embedded.get("description") or embedded.get("device_space"):
            issues.append({
                "level": "info",
                "message": f"已嵌入 ICC：{embedded.get('description', '未知')}",
            })
    else:
        embedded = {}
        issues.append({
            "level": "warn",
            "message": "文件未嵌入 ICC profile，转换时将按 sRGB 假设源色彩空间",
        })

    dpi = img.info.get("dpi")
    dpi_val = round(float(dpi[0]), 1) if dpi else None
    if dpi_val and dpi_val < 300:
        issues.append({
            "level": "warn",
            "message": f"图像分辨率 {dpi_val} DPI 低于印刷建议值 300 DPI",
        })

    if img.mode not in ("RGB", "RGBA"):
        issues.append({
            "level": "info",
            "message": f"图像模式为 {img.mode}，转换前将统一为 RGB",
        })

    small = img.convert("RGB")
    small.thumbnail((96, 96))
    try:
        quant = small.quantize(colors=5)
        palette = quant.getpalette() or []
        dominant = []
        counts = sorted(quant.colors.items(), key=lambda kv: -kv[1]) if hasattr(quant, "colors") else []
        for idx, _cnt in counts[:5]:
            r, g, b = palette[idx * 3 : idx * 3 + 3]
            dominant.append(f"#{r:02x}{g:02x}{b:02x}")
    except Exception:  # noqa: BLE001
        dominant = []

    status = "warn" if any(i["level"] == "warn" for i in issues) else "pass"
    return {
        "filename": filename,
        "format": img.format,
        "mode": img.mode,
        "size": list(img.size),
        "dpi": dpi_val,
        "has_embedded_icc": bool(icc_profile_bytes),
        "embedded_icc": embedded,
        "dominant_colors": dominant,
        "issues": issues,
        "status": status,
    }


def _get_cached_transform(
    cache_key: tuple,
    src_prof,
    dst_prof,
    in_mode: str,
    out_mode: str,
    intent_flag,
):
    """线程局部有界 LRU 变换缓存（隔离 lcms2 跨线程调用风险）。"""
    cache: OrderedDict | None = getattr(_XFORM_TLS, "cache", None)
    if cache is None:
        cache = OrderedDict()
        _XFORM_TLS.cache = cache
    hit = cache.get(cache_key)
    if hit is not None:
        cache.move_to_end(cache_key)
        return hit
    xform = ImageCms.buildTransform(
        src_prof, dst_prof, in_mode, out_mode, renderingIntent=intent_flag,
    )
    cache[cache_key] = xform
    while len(cache) > _XFORM_CACHE_MAX:
        cache.popitem(last=False)
    return xform


def _decode_pil_lab(img: Image.Image) -> np.ndarray:
    raw = np.asarray(img, dtype=np.uint8)
    lab = np.empty(raw.shape, dtype=np.float64)
    lab[..., 0] = raw[..., 0] / 2.55
    lab[..., 1:] = raw[..., 1:].astype(np.int8).astype(np.float64)
    return lab


def _compute_softproof_gamut_warning(
    rgb_img: Image.Image,
    converted: Image.Image,
    proof: Image.Image,
    *,
    src_prof,
    src_key: str,
    dst_prof,
    dst_key: str,
    out_mode: str,
    threshold_de: float = DEFAULT_OOG_DE_THRESHOLD,
) -> dict:
    """基于真实往返 CIEDE2000（ΔE00）的软打样色域越界诊断与高亮掩图。"""
    diag_src = rgb_img
    diag_conv = converted
    diag_proof = proof
    if max(rgb_img.size) > 512:
        ratio = 512.0 / float(max(rgb_img.size))
        nw = max(1, int(round(rgb_img.width * ratio)))
        nh = max(1, int(round(rgb_img.height * ratio)))
        diag_src = rgb_img.resize((nw, nh), Image.Resampling.BILINEAR)
        diag_conv = converted.resize((nw, nh), Image.Resampling.BILINEAR)
        diag_proof = proof.resize((nw, nh), Image.Resampling.BILINEAR)

    lab_prof = ImageCms.createProfile("LAB")
    rel = ImageCms.Intent.RELATIVE_COLORIMETRIC
    to_lab_src = _get_cached_transform(
        ("lab", src_key, "RGB", "LAB", int(rel)), src_prof, lab_prof, "RGB", "LAB", rel,
    )
    to_lab_dst = _get_cached_transform(
        ("lab", dst_key, out_mode, "LAB", int(rel)), dst_prof, lab_prof, out_mode, "LAB", rel,
    )
    lab_src = _decode_pil_lab(ImageCms.applyTransform(diag_src, to_lab_src))
    lab_dst = _decode_pil_lab(ImageCms.applyTransform(diag_conv, to_lab_dst))

    h, w, _ = lab_src.shape
    de_flat = delta_e_batch(lab_src.reshape(-1, 3), lab_dst.reshape(-1, 3), "cie2000")
    de_map = de_flat.reshape(h, w)
    oog = de_map > float(threshold_de)
    total = int(de_map.size)
    oog_pixels = int(oog.sum())
    oog_ratio = (oog_pixels / total) if total else 0.0

    proof_arr = np.asarray(diag_proof.convert("RGB"), dtype=np.float32)
    luma = (
        0.299 * proof_arr[..., 0]
        + 0.587 * proof_arr[..., 1]
        + 0.114 * proof_arr[..., 2]
    )[..., None]
    overlay = np.clip(proof_arr * 0.45 + luma * 0.45, 0, 255).astype(np.uint8)
    overlay[oog] = np.array([255, 45, 130], dtype=np.uint8)
    mbuf = io.BytesIO()
    Image.fromarray(overlay, mode="RGB").save(mbuf, format="PNG")
    mask_b64 = "data:image/png;base64," + base64.b64encode(mbuf.getvalue()).decode("ascii")

    return {
        "method": "roundtrip_lab_de00",
        "threshold_de": round(float(threshold_de), 2),
        "total_pixels": total,
        "out_of_gamut_pixels": oog_pixels,
        "out_of_gamut_ratio": round(float(oog_ratio), 4),
        "mean_de": round(float(np.mean(de_map)), 2) if total else 0.0,
        "p95_de": round(float(np.percentile(de_map, 95)), 2) if total else 0.0,
        "max_de": round(float(np.max(de_map)), 2) if total else 0.0,
        "mask_b64": mask_b64,
    }


def convert_image(
    image_bytes: bytes,
    process_icc_bytes: bytes,
    device_space: str,
    intent: str = "relative_colorimetric",
) -> dict:
    """经工艺 ICC 转换图像（源 sRGB 或嵌入 ICC → 工艺设备空间），附软打样与越界热图。"""
    if image_bytes[:5] == b"%PDF-":
        raise ValueError("PDF 暂不支持直接色彩转换，请导出页面图像后再试")
    img = Image.open(io.BytesIO(image_bytes))
    embedded = img.info.get("icc_profile")

    if embedded:
        src_prof = ImageCms.getOpenProfile(io.BytesIO(embedded))
        src_key = hashlib.sha256(embedded).hexdigest()[:16]
        src_name = "嵌入 ICC"
    else:
        src_prof = ImageCms.createProfile("sRGB")
        src_key = "builtin:sRGB"
        src_name = "sRGB（假设）"

    dst_prof = ImageCms.getOpenProfile(io.BytesIO(process_icc_bytes))
    dst_key = hashlib.sha256(process_icc_bytes).hexdigest()[:16]
    intent_flag = _INTENT_MAP.get(intent, ImageCms.Intent.RELATIVE_COLORIMETRIC)

    out_mode = "CMYK" if device_space == "CMYK" else "RGB"
    xform = _get_cached_transform(
        ("fwd", src_key, dst_key, "RGB", out_mode, int(intent_flag)),
        src_prof, dst_prof, "RGB", out_mode, intent_flag,
    )
    rgb_img = img.convert("RGB")
    converted = ImageCms.applyTransform(rgb_img, xform)

    out_format = "TIFF" if out_mode == "CMYK" else "PNG"
    buf = io.BytesIO()
    converted.save(buf, format=out_format)
    file_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    srgb_prof = ImageCms.createProfile("sRGB")
    rel = ImageCms.Intent.RELATIVE_COLORIMETRIC
    rev = _get_cached_transform(
        ("rev", dst_key, "builtin:sRGB", out_mode, "RGB", int(rel)),
        dst_prof, srgb_prof, out_mode, "RGB", rel,
    )
    proof = ImageCms.applyTransform(converted, rev)
    pbuf = io.BytesIO()
    proof.save(pbuf, format="PNG")
    preview_b64 = base64.b64encode(pbuf.getvalue()).decode("ascii")

    gamut_warning = _compute_softproof_gamut_warning(
        rgb_img,
        converted,
        proof,
        src_prof=src_prof,
        src_key=src_key,
        dst_prof=dst_prof,
        dst_key=dst_key,
        out_mode=out_mode,
    )

    return {
        "preview_b64": f"data:image/png;base64,{preview_b64}",
        "file_b64": f"data:image/tiff;base64,{file_b64}" if out_mode == "CMYK" else f"data:image/png;base64,{file_b64}",
        "file_format": out_format,
        "output_mode": out_mode,
        "source_profile": src_name,
        "gamut_warning": gamut_warning,
    }
