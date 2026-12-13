/* ICC 二进制深度体检与 HDR OETF 对比曲线渲染组件（零外部图表库） */

import { apiGet } from "./api.js";
import { icon } from "./icons.js";
import { esc, openModal, observeRedraw } from "./components.js";

const CURVE_COLORS = {
  pq: "#ff3b30",
  hlg: "#007aff",
  srgb: "#34c759",
  gamma22: "#8e8e93",
};

const INTENT_LABELS = {
  perceptual: "感性",
  colorimetric: "比色",
  saturation: "饱和度",
};

const DIR_LABELS = {
  device_to_pcs: "设备 → PCS",
  pcs_to_device: "PCS → 设备",
};

/** 绘制 PQ / HLG / sRGB / Gamma 2.2 OETF log-x 对比曲线。 */
export function drawHdrCurves(canvas, payload, { highlightTransfer = null } = {}) {
  if (!canvas || !payload || !Array.isArray(payload.curves)) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cssW = Math.max(300, Math.floor(canvas.clientWidth || 560));
  const cssH = Math.max(200, Math.floor(canvas.clientHeight || 240));
  canvas.width = Math.round(cssW * dpr);
  canvas.height = Math.round(cssH * dpr);

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const cs = getComputedStyle(document.documentElement);
  const colText = cs.getPropertyValue("--label").trim() || "#1d1d1f";
  const colSub = cs.getPropertyValue("--label-2").trim() || "#6e6e73";
  const colGrid = cs.getPropertyValue("--separator").trim() || "rgba(128,128,128,0.22)";
  const colAxis = cs.getPropertyValue("--separator-strong").trim() || "rgba(128,128,128,0.45)";
  const colBg = cs.getPropertyValue("--bg-elev").trim() || "transparent";

  ctx.clearRect(0, 0, cssW, cssH);
  if (colBg && colBg !== "transparent") {
    ctx.fillStyle = colBg;
    ctx.fillRect(0, 0, cssW, cssH);
  }

  const pad = { l: 54, r: 20, t: 18, b: 46 };
  const plotW = Math.max(40, cssW - pad.l - pad.r);
  const plotH = Math.max(40, cssH - pad.t - pad.b);

  const xMinLog = -4;
  const xMaxLog = 0;
  const toX = (xVal) => {
    const lg = Math.log10(Math.max(1e-4, Math.min(1, xVal)));
    return pad.l + ((lg - xMinLog) / (xMaxLog - xMinLog)) * plotW;
  };
  const toY = (yVal) => pad.t + (1 - Math.max(0, Math.min(1, yVal))) * plotH;

  // 对数次刻度辅助线（每十倍频 2..9 细线，直观呈现 log10 轴尺度）
  ctx.save();
  ctx.strokeStyle = colGrid;
  ctx.globalAlpha = 0.42;
  ctx.lineWidth = 0.8;
  for (let dec = -4; dec < 0; dec++) {
    for (let m = 2; m <= 9; m++) {
      const mx = toX(m * 10 ** dec);
      ctx.beginPath();
      ctx.moveTo(mx, pad.t);
      ctx.lineTo(mx, pad.t + plotH);
      ctx.stroke();
    }
  }
  ctx.restore();

  // 主网格（log10 x 轴：10^-4 .. 1；线性 y 轴：0 .. 1）
  ctx.strokeStyle = colGrid;
  ctx.lineWidth = 1;
  ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.fillStyle = colSub;

  const SUP = { "-4": "⁻⁴", "-3": "⁻³", "-2": "⁻²", "-1": "⁻¹" };
  for (let dec = -4; dec <= 0; dec++) {
    const gx = toX(10 ** dec);
    ctx.beginPath();
    ctx.moveTo(gx, pad.t);
    ctx.lineTo(gx, pad.t + plotH);
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const lbl = dec === 0 ? "1" : `10${SUP[String(dec)] || `^${dec}`}`;
    ctx.fillText(lbl, gx, pad.t + plotH + 6);
  }

  for (let step = 0; step <= 4; step++) {
    const yv = step * 0.25;
    const gy = toY(yv);
    ctx.beginPath();
    ctx.moveTo(pad.l, gy);
    ctx.lineTo(pad.l + plotW, gy);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(yv.toFixed(2), pad.l - 7, gy);
  }

  // 坐标轴实线外框
  ctx.strokeStyle = colAxis;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(pad.l, pad.t);
  ctx.lineTo(pad.l, pad.t + plotH);
  ctx.lineTo(pad.l + plotW, pad.t + plotH);
  ctx.stroke();

  // 坐标轴标题（留足底边距，杜绝与对数刻度重叠）
  ctx.fillStyle = colSub;
  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("归一化线性输入（log₁₀ 轴：PQ = L / 10000 nits；HLG / SDR = 相对线性）", pad.l + plotW / 2, cssH - 3);
  ctx.save();
  ctx.translate(14, pad.t + plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("编码信号 [0, 1]", 0, 0);
  ctx.restore();

  // 曲线绘制
  for (const curve of payload.curves) {
    const pts = curve.points || [];
    if (pts.length < 2) continue;
    const isHi = highlightTransfer && curve.id === highlightTransfer;
    const color = CURVE_COLORS[curve.id] || colText;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = isHi ? 3.2 : highlightTransfer ? 1.5 : 2.1;
    ctx.globalAlpha = isHi ? 1 : highlightTransfer ? 0.55 : 0.92;
    if (curve.id === "gamma22") ctx.setLineDash([5, 4]);
    ctx.beginPath();
    pts.forEach(([xv, yv], idx) => {
      const px = toX(xv);
      const py = toY(yv);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
    ctx.restore();
  }

  // 参考标注点（PQ 50% ↔ 92.25 nits；HLG 50% ↔ 1/12）
  for (const ref of payload.reference_points || []) {
    const rx = toX(ref.input);
    const ry = toY(ref.signal);
    const color = CURVE_COLORS[ref.transfer] || colText;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.45;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(rx, pad.t + plotH);
    ctx.lineTo(rx, ry);
    ctx.lineTo(pad.l, ry);
    ctx.stroke();
    ctx.restore();

    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(rx, ry, 4, 0, Math.PI * 2);
    ctx.fill();

    ctx.font = "11px system-ui, -apple-system, sans-serif";
    const lblText = `${ref.transfer.toUpperCase()} ${ref.label}`;
    const tw = ctx.measureText(lblText).width;
    const alignRight = rx > pad.l + plotW * 0.62;
    let tx = rx + (alignRight ? -8 : 8);
    if (alignRight && tx - tw < pad.l + 4) tx = pad.l + 4 + tw;
    if (!alignRight && tx + tw > pad.l + plotW - 4) tx = pad.l + plotW - 4 - tw;
    const ty = ry + (ref.transfer === "pq" ? -8 : 16);
    ctx.textAlign = alignRight ? "right" : "left";
    ctx.textBaseline = "bottom";
    if (colBg && colBg !== "transparent") {
      ctx.strokeStyle = colBg;
      ctx.lineWidth = 3.5;
      ctx.strokeText(lblText, tx, ty);
    }
    ctx.fillStyle = colText;
    ctx.fillText(lblText, tx, ty);
  }
}

export function hdrBadgeHtml(hdr) {
  if (!hdr) return `<span class="badge badge-gray">SDR</span>`;
  if (!hdr.is_hdr) {
    return hdr.primaries_label
      ? `<span class="badge badge-gray">SDR · ${esc(hdr.primaries_label)}</span>`
      : `<span class="badge badge-gray">SDR</span>`;
  }
  const parts = ["HDR"];
  if (hdr.transfer_label) parts.push(hdr.transfer_label);
  if (hdr.primaries_label) parts.push(hdr.primaries_label);
  if (hdr.has_adgc) parts.push("ADGC");
  if (hdr.has_hagc) parts.push("HAGC");
  return `<span class="badge badge-orange">${icon("sun")}${esc(parts.join(" · "))}</span>`;
}

export function validationBadgeHtml(val) {
  if (!val) return "";
  const counts = val.counts || val;
  const err = Number(counts.error || 0);
  const warn = Number(counts.warning || 0);
  if (err > 0) return `<span class="badge badge-red">${icon("xmark")}${err} 项错误${warn ? ` · ${warn} 警告` : ""}</span>`;
  if (warn > 0) return `<span class="badge badge-orange">${icon("warn")}通过（${warn} 项警告）</span>`;
  return `<span class="badge badge-green">${icon("check")}19 项校验通过</span>`;
}

/** 渲染完整 ICC 深度体检 + HDR 能力报告到指定容器。 */
export function renderIccInspectReport(container, report, { hdrPayload = null, showCurvesAlways = false } = {}) {
  const h = report.header || {};
  const val = report.validation || { valid: true, issues: [], counts: { error: 0, warning: 0, info: 0 } };
  const hdr = report.hdr || { is_hdr: false, cicp: null, notes: [] };
  const luts = report.luts || [];
  const tags = report.tag_table || [];
  const shouldShowCurve = Boolean(hdrPayload && (showCurvesAlways || hdr.is_hdr || hdr.cicp));

  const issuesHtml = val.issues.length
    ? `<div class="issue-list">${val.issues.map((it) => {
        const cls = it.severity === "ERROR" ? "issue-error" : it.severity === "WARNING" ? "issue-warn" : "issue-info";
        const ic = it.severity === "ERROR" ? "xmark" : it.severity === "WARNING" ? "warn" : "info";
        return `<div class="issue ${cls}">
          ${icon(ic)}
          <span><b>${esc(it.code)}</b>${it.location ? ` <span class="chip chip-mono">${esc(it.location)}</span>` : ""} — ${esc(it.message)}</span>
        </div>`;
      }).join("")}</div>`
    : `<div class="issue issue-info">${icon("check")}<span>全部 19 条二进制结构规则检查通过，未发现错误或警告。</span></div>`;

  const lutHtml = luts.length
    ? `<div style="overflow:auto; margin-top:8px">
        <table class="data-table" style="width:100%; border-collapse:collapse; font-size:12px">
          <thead>
            <tr style="text-align:left; border-bottom:1px solid var(--separator); color:var(--label-2)">
              <th style="padding:6px 8px">Tag</th>
              <th style="padding:6px 8px">方向</th>
              <th style="padding:6px 8px">意图</th>
              <th style="padding:6px 8px">类型</th>
              <th style="padding:6px 8px">精度与网格摘要</th>
            </tr>
          </thead>
          <tbody>
            ${luts.map((lut) => `<tr style="border-bottom:1px solid var(--separator)">
              <td style="padding:6px 8px" class="chip-mono"><b>${esc(lut.signature)}</b></td>
              <td style="padding:6px 8px">${esc(DIR_LABELS[lut.direction] || lut.direction)}</td>
              <td style="padding:6px 8px">${esc(INTENT_LABELS[lut.intent] || lut.intent || "-")}</td>
              <td style="padding:6px 8px" class="chip-mono">${esc(lut.type_sig || "-")}</td>
              <td style="padding:6px 8px">${esc(lut.label)}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>`
    : `<p class="swatch-meta" style="margin-top:6px">无 A2B/B2A 查找表（典型为矩阵 + TRC 曲线结构）。</p>`;

  const cicpHtml = hdr.cicp
    ? `<dl class="kv" style="margin-top:8px">
        <dt>colour_primaries</dt><dd>${esc(hdr.cicp.colour_primaries)}${hdr.primaries_label ? `（${esc(hdr.primaries_label)}）` : ""}</dd>
        <dt>transfer_characteristics</dt><dd>${esc(hdr.cicp.transfer_characteristics)}${hdr.transfer_label ? `（${esc(hdr.transfer_label)}）` : ""}</dd>
        <dt>matrix_coefficients</dt><dd>${esc(hdr.cicp.matrix_coefficients)}</dd>
        <dt>full_range_flag</dt><dd>${hdr.cicp.full_range_flag ? "1（Full）" : "0（Limited）"}</dd>
        <dt>ADGC / HAGC</dt><dd>ADGC=${hdr.has_adgc ? "有" : "无"} · HAGC=${hdr.has_hagc ? "有" : "无"}</dd>
      </dl>`
    : `<p class="swatch-meta" style="margin-top:6px">未检测到 CICP（ITU-T H.273）tag；ADGC=${hdr.has_adgc ? "有" : "无"} · HAGC=${hdr.has_hagc ? "有" : "无"}。</p>`;

  const hdrNotesHtml = (hdr.notes || []).length
    ? `<div class="issue-list" style="margin-top:8px">${hdr.notes.map((n) => `<div class="issue issue-info">${icon("info")}<span>${esc(n)}</span></div>`).join("")}</div>`
    : "";

  const legendHtml = shouldShowCurve
    ? `<div style="display:flex; gap:12px; flex-wrap:wrap; margin-top:8px; font-size:12px">
        ${(hdrPayload.curves || []).map((c) => {
          const isHi = report.highlight_transfer && c.id === report.highlight_transfer;
          return `<span style="display:inline-flex; align-items:center; gap:5px; font-weight:${isHi ? "700" : "400"}">
            <span style="width:12px; height:3px; border-radius:2px; background:${CURVE_COLORS[c.id] || "#888"}"></span>
            ${esc(c.label)}${isHi ? " ★" : ""}
          </span>`;
        }).join("")}
      </div>`
    : "";

  container.innerHTML = `
    <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:12px">
      <span class="badge badge-blue">${esc(report.version_family || "ICC")} · ${esc(h.version?.label || "-")}</span>
      <span class="badge badge-gray">${esc(h.device_class_label || h.device_class || "-")}</span>
      <span class="badge badge-gray">${esc(h.color_space_label || h.color_space || "-")} → ${esc(h.pcs_label || h.pcs || "-")}</span>
      ${validationBadgeHtml(val)}
      ${hdrBadgeHtml(hdr)}
    </div>

    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:12px">
      <div class="card" style="padding:12px 14px; margin:0">
        <div class="card-title" style="font-size:14px">${icon("doc")}Header 二进制头部</div>
        <dl class="kv" style="margin-top:8px">
          <dt>描述</dt><dd>${esc(report.description || "-")}</dd>
          <dt>文件长度</dt><dd>${report.file_size} B（声明 ${h.size ?? "-"} B）</dd>
          <dt>渲染意图</dt><dd>${esc(h.rendering_intent_label || "-")}</dd>
          <dt>照明体 XYZ</dt><dd>${Array.isArray(h.illuminant_xyz) ? h.illuminant_xyz.map((v) => Number(v).toFixed(4)).join(", ") : "-"}</dd>
          <dt>创建日期</dt><dd>${esc(h.date_time || "-")}</dd>
          <dt>平台 / 厂商</dt><dd>${esc(h.platform_label || "-")} · ${esc((h.manufacturer || "").trim() || "-")}</dd>
          <dt>Profile ID</dt><dd>${esc(h.profile_id || "-")}</dd>
          <dt>SHA-256</dt><dd>${esc((report.sha256 || "").slice(0, 16))}</dd>
        </dl>
      </div>

      <div class="card" style="padding:12px 14px; margin:0">
        <div class="card-title" style="font-size:14px">${icon("sun")}HDR 与 CICP 能力（ICC.1:2022）</div>
        ${cicpHtml}
        ${hdrNotesHtml}
      </div>
    </div>

    <div class="card" style="padding:12px 14px; margin-top:12px">
      <div class="card-title" style="font-size:14px">${icon("check")}19 条结构校验（错误 ${val.counts?.error ?? 0} · 警告 ${val.counts?.warning ?? 0} · 提示 ${val.counts?.info ?? 0}）</div>
      <div style="margin-top:8px">${issuesHtml}</div>
    </div>

    <div class="card" style="padding:12px 14px; margin-top:12px">
      <div class="card-title" style="font-size:14px">${icon("sliders")}变换 LUT 精度检测（${luts.length} 项）</div>
      ${lutHtml}
    </div>

    ${shouldShowCurve ? `
      <div class="card" style="padding:12px 14px; margin-top:12px">
        <div class="card-title" style="font-size:14px">${icon("chart")}HDR 传输特性对比曲线（PQ ST 2084 / HLG BT.2100 / sRGB / γ2.2）</div>
        <canvas class="hdr-curve-canvas" role="img" aria-label="PQ、HLG、sRGB 与 Gamma 2.2 OETF 对比曲线"
          style="width:100%; height:240px; display:block; margin-top:8px; border-radius:8px; border:1px solid var(--separator)"></canvas>
        ${legendHtml}
      </div>` : ""}

    <details class="card" style="padding:12px 14px; margin-top:12px">
      <summary class="card-title" style="font-size:14px; cursor:pointer">${icon("stack")}Tag 表完整明细（${tags.length} 个 Tag）</summary>
      <div style="overflow:auto; max-height:240px; margin-top:8px">
        <table class="data-table" style="width:100%; border-collapse:collapse; font-size:12px">
          <thead>
            <tr style="text-align:left; border-bottom:1px solid var(--separator); color:var(--label-2)">
              <th style="padding:5px 8px">签名</th>
              <th style="padding:5px 8px">解析类型</th>
              <th style="padding:5px 8px">偏移 (B)</th>
              <th style="padding:5px 8px">长度 (B)</th>
            </tr>
          </thead>
          <tbody>
            ${tags.map((t) => `<tr style="border-bottom:1px solid var(--separator)">
              <td style="padding:5px 8px" class="chip-mono"><b>${esc(t.signature)}</b></td>
              <td style="padding:5px 8px" class="chip-mono">${esc(t.type_label || "-")}</td>
              <td style="padding:5px 8px" class="chip-mono">${t.offset}</td>
              <td style="padding:5px 8px" class="chip-mono">${t.size}</td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </details>
  `;

  let cleanup = () => {};
  if (shouldShowCurve) {
    const canvas = container.querySelector(".hdr-curve-canvas");
    const redraw = () => drawHdrCurves(canvas, hdrPayload, { highlightTransfer: report.highlight_transfer });
    redraw();
    cleanup = observeRedraw(canvas, redraw);
  }
  return cleanup;
}

/** 工艺详情页弹窗：展示该工艺绑定 ICC 的完整二进制体检、LUT 与 HDR 曲线。 */
export async function openProcessIccInspectModal(processDoc) {
  let cleanupCurve = () => {};
  const m = openModal(`
    <div style="display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px">
      <h3 class="card-title" style="margin:0">${icon("search")}ICC 深度体检 · <span style="color:var(--label-2)">${esc(processDoc.name)}</span></h3>
      <button class="btn btn-secondary btn-sm" data-icc-close type="button">关闭</button>
    </div>
    <div id="icc-inspect-body"><div class="spinner"></div></div>
  `, { onClose: () => cleanupCurve() });
  m.modal.style.maxWidth = "860px";

  m.modal.querySelector("[data-icc-close]").addEventListener("click", () => m.close());
  const body = m.modal.querySelector("#icc-inspect-body");
  try {
    const [report, hdrPayload] = await Promise.all([
      apiGet(`/api/processes/${encodeURIComponent(processDoc.id)}/icc/inspect`),
      apiGet("/api/icc/hdr/curves").catch(() => null),
    ]);
    cleanupCurve = renderIccInspectReport(body, report, { hdrPayload, showCurvesAlways: Boolean(report.hdr?.is_hdr) });
  } catch (e) {
    body.innerHTML = `<div class="issue issue-error">${icon("xmark")}<span>${esc(e.message)}</span></div>`;
  }
}
