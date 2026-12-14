/* 零外部依赖高 DPI 色彩工程出版级 Canvas 图表库
 * 涵盖：1D K-流形双轴图 / 飞轮三层收敛图 / 1D TVI（传递曲线 & ΔTVI 扩大模式）/ CIE xy & u'v' 等比色度图 / CIE 15 SPD 光谱图
 */

import { resolveToken, labToCss, withAlpha } from "./components.js";

function setupCanvas(canvas, minW = 300, minH = 220) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(minW, Math.floor(canvas.clientWidth || minW));
  const h = Math.max(minH, Math.floor(canvas.clientHeight || minH));
  const bw = Math.round(w * dpr);
  const bh = Math.round(h * dpr);
  if (canvas.width !== bw || canvas.height !== bh) {
    canvas.width = bw;
    canvas.height = bh;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return {
    ctx,
    w,
    h,
    text: resolveToken("--label") || "#e8e8ec",
    sub: resolveToken("--label-2") || "#9898a3",
    muted: resolveToken("--label-3") || "#6c6c75",
    grid: resolveToken("--separator") || "rgba(140,140,150,0.22)",
    axis: resolveToken("--separator-strong") || "rgba(140,140,150,0.42)",
    elev: resolveToken("--bg-elev") || resolveToken("--surface") || "#1c1c1f",
    accent: resolveToken("--accent") || "#0071e3",
  };
}

/** 计算整洁科学坐标轴步长（1 / 2 / 2.5 / 5 × 10^k），杜绝 4.7 / 3.5 / 1.38 等毛刺刻度 */
function niceAxis(maxVal, targetTicks = 5, minMax = 1) {
  const rawMax = Math.max(minMax, Number(maxVal) || minMax);
  const roughStep = rawMax / Math.max(2, targetTicks);
  const mag = 10 ** Math.floor(Math.log10(roughStep));
  const norm = roughStep / mag;
  let niceNorm = 1;
  if (norm <= 1) niceNorm = 1;
  else if (norm <= 2) niceNorm = 2;
  else if (norm <= 2.5) niceNorm = 2.5;
  else if (norm <= 5) niceNorm = 5;
  else niceNorm = 10;
  const step = niceNorm * mag;
  const max = Math.ceil(rawMax / step) * step;
  const ticks = [];
  const count = Math.round(max / step);
  for (let i = 0; i <= count; i++) {
    ticks.push(Number((i * step).toPrecision(10)));
  }
  return { step, max, ticks };
}

/** 由步长精确推导刻度小数位（杜绝 0.25 步长被 toFixed(1) 四舍五入为 0.3/0.8/1.3） */
function axisDecimals(step) {
  if (!Number.isFinite(step) || step <= 0) return 0;
  const s = Number(step.toPrecision(6)).toString();
  const dot = s.indexOf(".");
  return dot >= 0 ? Math.min(3, s.length - dot - 1) : 0;
}

function rectsOverlap(a, b) {
  return !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
}

/** 自动换行图例绘制，返回实际占用高度（像素），杜绝多系列水平溢出裁切 */
function drawWrappedLegend(ctx, items, x0, y0, maxW, subColor) {
  if (!items || !items.length) return 0;
  ctx.save();
  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  let x = x0;
  let y = y0 + 7;
  const rowH = 16;
  const rightLimit = x0 + Math.max(80, maxW);
  let rows = 1;

  for (const it of items) {
    const label = String(it.label || "");
    const swatchW = it.marker === "dot" || it.marker === "diamond" ? 10 : 14;
    const itemW = swatchW + 5 + ctx.measureText(label).width + 14;
    if (x > x0 && x + itemW > rightLimit) {
      x = x0;
      y += rowH;
      rows += 1;
    }
    ctx.save();
    if (it.marker === "dot") {
      ctx.fillStyle = it.color;
      ctx.beginPath();
      ctx.arc(x + 4, y, 3.2, 0, Math.PI * 2);
      ctx.fill();
    } else if (it.marker === "diamond") {
      ctx.fillStyle = it.color;
      ctx.beginPath();
      ctx.moveTo(x + 5, y - 4);
      ctx.lineTo(x + 9, y);
      ctx.lineTo(x + 5, y + 4);
      ctx.lineTo(x + 1, y);
      ctx.closePath();
      ctx.fill();
    } else if (it.marker === "box") {
      ctx.fillStyle = it.color;
      ctx.fillRect(x, y - 4, 10, 8);
    } else {
      ctx.strokeStyle = it.color;
      ctx.lineWidth = it.width || 2;
      if (it.dash) ctx.setLineDash(it.dash);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + swatchW, y);
      ctx.stroke();
    }
    ctx.restore();
    ctx.fillStyle = subColor;
    ctx.fillText(label, x + swatchW + 5, y);
    x += itemW;
  }
  ctx.restore();
  return rows * rowH + 4;
}

function drawRotatedYLabel(ctx, label, x, centerY, color, side = "left") {
  ctx.save();
  ctx.translate(x, centerY);
  ctx.rotate(side === "right" ? Math.PI / 2 : -Math.PI / 2);
  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.fillStyle = color;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, 0, 0);
  ctx.restore();
}

/** 可见光波长 (380–730 nm) 近似显示色，供 SPD 底部光谱参考色带 */
function wavelengthToRgbCss(wl) {
  let r = 0, g = 0, b = 0;
  if (wl >= 380 && wl < 440) { r = -(wl - 440) / 60; b = 1; }
  else if (wl < 490) { g = (wl - 440) / 50; b = 1; }
  else if (wl < 510) { g = 1; b = -(wl - 510) / 20; }
  else if (wl < 580) { r = (wl - 510) / 70; g = 1; }
  else if (wl < 645) { r = 1; g = -(wl - 645) / 65; }
  else if (wl <= 730) { r = 1; }
  let factor = 1;
  if (wl < 420) factor = 0.3 + 0.7 * ((wl - 380) / 40);
  else if (wl > 680) factor = 0.35 + 0.65 * ((730 - wl) / 50);
  const c = (v) => Math.round(255 * Math.pow(Math.max(0, Math.min(1, v * factor)), 0.8));
  return `rgb(${c(r)},${c(g)},${c(b)})`;
}

/** 1) 一维同色异谱 K-流形双轴交互折线图（左轴 C/M/Y/K/TAC %，右轴灵敏度 ‖∂Lab/∂x‖_F） */
export function drawKManifoldChart(
  canvas,
  data,
  { selectedIdx = -1, hoverIdx = -1, tacLimit = 300 } = {}
) {
  if (!canvas || !data || !Array.isArray(data.points) || !data.points.length) return [];
  const { ctx, w, h, text, sub, grid, axis } = setupCanvas(canvas, 340, 260);
  const pts = data.points;

  const series = [
    { key: "C", label: "C", color: "#00a6d6", fn: (p) => p.recipe.C, width: 1.6 },
    { key: "M", label: "M", color: "#e12573", fn: (p) => p.recipe.M, width: 1.6 },
    { key: "Y", label: "Y", color: "#d4a017", fn: (p) => p.recipe.Y, width: 1.6 },
    { key: "K", label: "K 黑版", color: sub, fn: (p) => p.k_pct, width: 1.1, dash: [2, 3] },
    { key: "TAC", label: "总墨量 TAC", color: text, fn: (p) => p.tac, width: 2.2 },
    {
      key: "sens",
      label: "漂移灵敏度 (右轴)",
      color: "#ff9f0a",
      fn: (p) => p.sensitivity_per_1pct || 0,
      width: 2.0,
      dash: [5, 3],
      rightAxis: true,
    },
  ];

  const legendH = drawWrappedLegend(
    ctx,
    [
      ...series.map((s) => ({ label: s.label, color: s.color, width: s.width, dash: s.dash })),
      { label: "可行 K 区间", color: "rgba(48, 209, 88, 0.35)", marker: "box" },
    ],
    56,
    6,
    w - 112,
    sub
  );

  const pad = { l: 58, r: 62, t: Math.max(26, legendH + 10), b: 42 };
  const pw = Math.max(80, w - pad.l - pad.r);
  const ph = Math.max(80, h - pad.t - pad.b);

  const kMax = Math.max(100, ...pts.map((p) => Number(p.k_pct) || 0));
  const inkAxis = niceAxis(Math.max(300, tacLimit, ...pts.map((p) => Number(p.tac) || 0)), 5, 100);
  const sensAxis = niceAxis(
    Math.max(0.8, ...pts.map((p) => Number(p.sensitivity_per_1pct) || 0)) * 1.12,
    5,
    0.5
  );

  const toX = (k) => pad.l + (k / kMax) * pw;
  const toYInk = (pct) => pad.t + (1 - Math.min(Math.max(0, pct), inkAxis.max) / inkAxis.max) * ph;
  const toYSens = (s) => pad.t + (1 - Math.min(Math.max(0, s), sensAxis.max) / sensAxis.max) * ph;

  // 逐段绘制连续可行 K 区间（严格裁剪在绘图区内，若中间存在不可行断点不误涂）
  ctx.fillStyle = "rgba(48, 209, 88, 0.11)";
  let runStart = -1;
  for (let i = 0; i <= pts.length; i++) {
    const ok = i < pts.length && Boolean(pts[i].feasible);
    if (ok && runStart < 0) runStart = i;
    if (!ok && runStart >= 0) {
      const raw0 = toX(pts[runStart].k_pct);
      const raw1 = toX(pts[i - 1].k_pct);
      const x0 = Math.max(pad.l, raw0 - (raw0 === raw1 ? 3 : 0));
      const x1 = Math.min(pad.l + pw, raw1 + (raw0 === raw1 ? 3 : 0));
      ctx.fillRect(x0, pad.t, Math.max(2, x1 - x0), ph);
      runStart = -1;
    }
  }

  // 网格线与整洁双 Y 轴刻度
  ctx.strokeStyle = grid;
  ctx.lineWidth = 1;
  ctx.font = "10.5px ui-monospace, SFMono-Regular, Menlo, monospace";
  const nRows = inkAxis.ticks.length - 1;
  for (let i = 0; i <= nRows; i++) {
    const t = i / Math.max(1, nRows);
    const y = pad.t + (1 - t) * ph;
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();

    const inkVal = inkAxis.ticks[i];
    ctx.fillStyle = sub;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(`${Math.round(inkVal)}%`, pad.l - 7, y);
  }
  const sStepDecimals = axisDecimals(sensAxis.step);
  for (const sv of sensAxis.ticks) {
    const y = toYSens(sv);
    ctx.strokeStyle = "rgba(255, 159, 10, 0.65)";
    ctx.beginPath();
    ctx.moveTo(pad.l + pw, y);
    ctx.lineTo(pad.l + pw + 4, y);
    ctx.stroke();
    ctx.fillStyle = "rgba(255, 159, 10, 0.92)";
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(sv.toFixed(sStepDecimals), pad.l + pw + 7, y);
  }

  // X 轴刻度与竖向辅助线
  ctx.fillStyle = sub;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  for (let k = 0; k <= 100; k += 20) {
    const x = toX(k);
    ctx.strokeStyle = grid;
    ctx.beginPath();
    ctx.moveTo(x, pad.t);
    ctx.lineTo(x, pad.t + ph);
    ctx.stroke();
    ctx.fillText(`${k}%`, x, pad.t + ph + 6);
  }

  // 坐标轴外框与轴标题（带单位）
  ctx.strokeStyle = axis;
  ctx.beginPath();
  ctx.moveTo(pad.l, pad.t);
  ctx.lineTo(pad.l, pad.t + ph);
  ctx.lineTo(pad.l + pw, pad.t + ph);
  ctx.lineTo(pad.l + pw, pad.t);
  ctx.stroke();

  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.fillStyle = sub;
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("黑版网点面积率 K (%)", pad.l + pw / 2, h - 3);
  drawRotatedYLabel(ctx, "单通道墨量 / TAC (%)", 14, pad.t + ph / 2, sub, "left");
  drawRotatedYLabel(ctx, "灵敏度 ‖∂Lab/∂x‖_F (ΔE₇₆/1%)", w - 12, pad.t + ph / 2, "rgba(255, 159, 10, 0.92)", "right");

  // 100% 单通道参考细线 & TAC 上限虚线
  if (inkAxis.max >= 120) {
    const y100 = toYInk(100);
    ctx.save();
    ctx.strokeStyle = withAlpha(sub, 0.35);
    ctx.setLineDash([2, 4]);
    ctx.beginPath();
    ctx.moveTo(pad.l, y100);
    ctx.lineTo(pad.l + pw, y100);
    ctx.stroke();
    ctx.restore();
  }
  const yTac = toYInk(tacLimit);
  ctx.save();
  ctx.strokeStyle = "rgba(255, 69, 58, 0.78)";
  ctx.lineWidth = 1.25;
  ctx.setLineDash([5, 4]);
  ctx.beginPath();
  ctx.moveTo(pad.l, yTac);
  ctx.lineTo(pad.l + pw, yTac);
  ctx.stroke();
  ctx.restore();
  ctx.fillStyle = "rgba(255, 69, 58, 0.95)";
  ctx.font = "600 10.5px ui-monospace, Menlo, monospace";
  ctx.textAlign = "left";
  ctx.textBaseline = "bottom";
  ctx.fillText(`TAC 上限 ${tacLimit}%`, pad.l + 5, Math.max(pad.t + 13, yTac - 3));

  // 绘制曲线
  for (const s of series) {
    ctx.save();
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width;
    if (s.dash) ctx.setLineDash(s.dash);
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = toX(p.k_pct);
      const y = s.rightAxis ? toYSens(s.fn(p)) : toYInk(s.fn(p));
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.restore();
  }

  // 节点与选中/悬停参考线
  const hitAreas = [];
  pts.forEach((p, i) => {
    const x = toX(p.k_pct);
    const y = toYInk(p.tac);
    hitAreas.push({ idx: i, x, y, point: p });
    ctx.beginPath();
    ctx.arc(x, y, i === selectedIdx ? 5.2 : i === hoverIdx ? 4.4 : p.feasible ? 3.0 : 2.1, 0, Math.PI * 2);
    ctx.fillStyle = i === selectedIdx ? "#30d158" : i === hoverIdx ? "#0a84ff" : p.feasible ? text : sub;
    ctx.fill();
  });

  if (hoverIdx >= 0 && hoverIdx !== selectedIdx && pts[hoverIdx]) {
    const hx = toX(pts[hoverIdx].k_pct);
    ctx.save();
    ctx.strokeStyle = withAlpha(sub, 0.55);
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(hx, pad.t);
    ctx.lineTo(hx, pad.t + ph);
    ctx.stroke();
    ctx.restore();
  }
  if (selectedIdx >= 0 && pts[selectedIdx]) {
    const sx = toX(pts[selectedIdx].k_pct);
    ctx.save();
    ctx.strokeStyle = "#30d158";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(sx, pad.t);
    ctx.lineTo(sx, pad.t + ph);
    ctx.stroke();
    ctx.restore();
  }
  return hitAreas;
}

/** 2) 飞轮三层误差收敛阶梯图（同量纲 CIEDE2000：均值柱、P95 菱形、精确 LOOCV ΔE₀₀ 与行业公差基准线） */
export function drawFlywheelStairChart(canvas, metrics) {
  if (!canvas || !metrics) return;
  const { ctx, w, h, text, sub, grid, axis, elev } = setupCanvas(canvas, 300, 230);

  const pureMean = Number(metrics.pure_icc_mean_de00 || 0);
  const toOptNum = (v) => (v != null && Number.isFinite(Number(v)) ? Number(v) : null);
  const bars = [
    {
      label: "纯 ICC",
      val: pureMean,
      p95: toOptNum(metrics.pure_icc_p95_de00),
      color: "#8e8e93",
    },
    {
      label: "+ L1 SCCA",
      val: Number(metrics.after_scca_mean_de00 || 0),
      p95: toOptNum(metrics.after_scca_p95_de00),
      color: "#0a84ff",
    },
    {
      label: "+ L2 TVI",
      val: Number(metrics.after_1d_mean_de00 || 0),
      p95: toOptNum(metrics.after_1d_p95_de00),
      color: "#5e5ce6",
    },
    {
      label: "+ L3 残差",
      val: Number(metrics.after_flywheel_mean_de00 || 0),
      p95: toOptNum(metrics.after_flywheel_p95_de00),
      color: "#30d158",
    },
  ];
  // 严守量纲一致：仅将同为 CIEDE2000 的 LOOCV 均值绘于 ΔE₀₀ 纵轴；旧版 Lab 分量 RMSE 不混绘于 ΔE₀₀ 坐标轴
  const loocvDe00 = toOptNum(metrics.residual_loocv_mean_de00);
  const loocvLabRmse = toOptNum(metrics.residual_loocv_rmse);

  const legendItems = [
    { label: "均值 ΔE₀₀", color: "#0a84ff", marker: "box" },
    { label: "P95 ΔE₀₀", color: "#ff9f0a", marker: "diamond" },
    { label: "商业门禁 2.0", color: "rgba(255, 159, 10, 0.8)", dash: [4, 3], width: 1.3 },
    { label: "精密参考 1.0", color: "rgba(48, 209, 88, 0.8)", dash: [3, 3], width: 1.3 },
  ];
  if (loocvDe00 != null) {
    legendItems.push({ label: `LOOCV ΔE₀₀ (${loocvDe00.toFixed(2)})`, color: "#bf5af2", marker: "dot" });
  } else if (loocvLabRmse != null) {
    legendItems.push({ label: `Lab 分量 LOOCV RMSE ${loocvLabRmse.toFixed(2)}`, color: "#bf5af2", marker: "dot" });
  }
  const legendH = drawWrappedLegend(ctx, legendItems, 52, 6, w - 68, sub);

  const pad = { l: 54, r: 18, t: Math.max(28, legendH + 12), b: 36 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const dataPeak = Math.max(
    2.2,
    ...bars.map((b) => Math.max(b.val, b.p95 || 0)),
    loocvDe00 || 0
  );
  const yAxis = niceAxis(dataPeak * 1.18, 5, 2.0);
  const toY = (v) => pad.t + (1 - Math.min(Math.max(0, v), yAxis.max) / yAxis.max) * ph;

  // 网格线与整洁刻度（小数位与步长严格匹配）
  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.lineWidth = 1;
  ctx.font = "10.5px ui-monospace, Menlo, monospace";
  const dec = axisDecimals(yAxis.step);
  for (const tv of yAxis.ticks) {
    const y = toY(tv);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(tv.toFixed(dec), pad.l - 7, y);
  }
  ctx.strokeStyle = axis;
  ctx.beginPath();
  ctx.moveTo(pad.l, pad.t);
  ctx.lineTo(pad.l, pad.t + ph);
  ctx.lineTo(pad.l + pw, pad.t + ph);
  ctx.stroke();
  drawRotatedYLabel(ctx, "色差 ΔE₀₀ (CIEDE2000)", 14, pad.t + ph / 2, sub, "left");

  // 行业公差参考线（ΔE00 = 2.0 / 1.0）
  for (const ref of [
    { v: 2.0, col: "rgba(255, 159, 10, 0.72)", dash: [5, 4] },
    { v: 1.0, col: "rgba(48, 209, 88, 0.65)", dash: [3, 3] },
  ]) {
    if (ref.v > yAxis.max) continue;
    const ry = toY(ref.v);
    ctx.save();
    ctx.strokeStyle = ref.col;
    ctx.lineWidth = 1.2;
    ctx.setLineDash(ref.dash);
    ctx.beginPath();
    ctx.moveTo(pad.l, ry);
    ctx.lineTo(pad.l + pw, ry);
    ctx.stroke();
    ctx.restore();
  }

  const slot = pw / bars.length;
  const bw = Math.min(54, slot * 0.5);
  const halo = withAlpha(elev, 0.92);
  bars.forEach((b, i) => {
    const cx = pad.l + slot * (i + 0.5);
    const y = toY(b.val);
    const bh = Math.max(2, pad.t + ph - y);
    ctx.fillStyle = b.color;
    ctx.beginPath();
    ctx.roundRect(cx - bw / 2, y, bw, bh, [4, 4, 0, 0]);
    ctx.fill();

    // P95 菱形独立标注其真实 P95 数值，杜绝均值标签误挂在 P95 菱形上方
    let p95Y = null;
    if (b.p95 != null) {
      p95Y = toY(b.p95);
      ctx.save();
      ctx.strokeStyle = "rgba(255, 159, 10, 0.72)";
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(cx, y);
      ctx.lineTo(cx, p95Y);
      ctx.stroke();
      ctx.fillStyle = "#ff9f0a";
      ctx.beginPath();
      ctx.moveTo(cx, p95Y - 4.5);
      ctx.lineTo(cx + 4.5, p95Y);
      ctx.lineTo(cx, p95Y + 4.5);
      ctx.lineTo(cx - 4.5, p95Y);
      ctx.closePath();
      ctx.fill();
      ctx.font = "600 9.5px ui-monospace, Menlo, monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.strokeStyle = halo;
      ctx.lineWidth = 3;
      const p95Txt = `P95 ${b.p95.toFixed(2)}`;
      const p95LabelY = Math.max(pad.t + 11, p95Y - 7);
      ctx.strokeText(p95Txt, cx, p95LabelY);
      ctx.fillText(p95Txt, cx, p95LabelY);
      ctx.restore();
    }

    // 末柱叠标同量纲精确 LOOCV ΔE₀₀ 圆点
    if (i === bars.length - 1 && loocvDe00 != null) {
      const ly = toY(loocvDe00);
      const lx = cx + bw / 2 + 7;
      ctx.save();
      ctx.fillStyle = "#bf5af2";
      ctx.strokeStyle = halo;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(Math.min(pad.l + pw - 5, lx), ly, 4.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }

    // 均值数值贴近柱顶（有 P95 悬线且柱高足够时绘于柱内，短柱时带 μ 前缀叠于 P95 之上杜绝歧义）
    const dropPct = i > 0 && pureMean > 0.05 ? Math.round(((b.val - pureMean) / pureMean) * 100) : null;
    const dropStr = dropPct != null && dropPct < 0 ? ` (${dropPct}%)` : "";
    ctx.save();
    ctx.font = "600 10px ui-monospace, Menlo, monospace";
    ctx.textAlign = "center";
    if (p95Y != null && bh >= 22 && p95Y < y - 4) {
      ctx.fillStyle = "#ffffff";
      ctx.textBaseline = "top";
      ctx.fillText(b.val.toFixed(2), cx, y + 5);
      if (dropStr && bh >= 36) {
        ctx.font = "500 9px ui-monospace, Menlo, monospace";
        ctx.fillStyle = "rgba(255,255,255,0.88)";
        ctx.fillText(dropStr.trim(), cx, y + 18);
      }
    } else {
      const labelTxt = p95Y != null ? `μ ${b.val.toFixed(2)}${dropStr}` : `${b.val.toFixed(2)}${dropStr}`;
      const my = p95Y != null ? Math.min(y - 5, p95Y - 21) : y - 5;
      ctx.textBaseline = "bottom";
      ctx.strokeStyle = halo;
      ctx.lineWidth = 3;
      ctx.strokeText(labelTxt, cx, Math.max(pad.t + 11, my));
      ctx.fillStyle = text;
      ctx.fillText(labelTxt, cx, Math.max(pad.t + 11, my));
    }
    ctx.restore();

    ctx.fillStyle = sub;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.font = "11px system-ui, -apple-system, sans-serif";
    ctx.fillText(b.label, cx, pad.t + ph + 8);
  });
}

/** 3) 1D 通道阶调特性图（有效 ICC 输入传递曲线 φ(x) 1:1 真 45° / 相对 ICC 阶调偏移 Δφ = φ(x) − x + ISO 12647-2 ±4% 公差带） */
export function drawTviCurvesChart(canvas, curvesDoc, { mode = "transfer", showIsoRef = true } = {}) {
  if (!canvas) return;
  const { ctx, w, h, sub, muted, grid, axis } = setupCanvas(canvas, 300, 230);
  const channels = (curvesDoc && curvesDoc.channels) || [];
  const chCount = channels.length;
  const isRgb = chCount === 3;
  const isGray = chCount === 1;
  const colors = isRgb
    ? ["#ff3b30", "#30d158", "#0a84ff"]
    : isGray
    ? ["#8e8e98"]
    : ["#00a6d6", "#e12573", "#d4a017", "#8e8e98"];
  const names = isRgb ? ["R", "G", "B"] : isGray ? ["K"] : ["C", "M", "Y", "K"];
  const isDelta = mode === "delta";

  const legendItems = channels.map((c) => {
    const ch = Number(c.channel) || 0;
    const nm = names[ch] || `Ch${ch}`;
    return {
      label: c.enabled ? `${nm}(|Δ|≤${c.max_shift_pct ?? 0}%)` : `${nm}(匹配基线)`,
      color: c.enabled ? colors[ch % colors.length] : muted,
      width: c.enabled ? 2 : 1.2,
      dash: c.enabled ? null : [3, 3],
    };
  });
  if (isDelta && showIsoRef) {
    legendItems.push({ label: "ISO 12647-2 ±4% 容差带", color: "rgba(48, 209, 88, 0.35)", marker: "box" });
  }
  const legendH = drawWrappedLegend(ctx, legendItems, 52, 6, w - 68, sub);

  const pad = { l: 56, r: 18, t: Math.max(24, legendH + 8), b: 40 };
  const availW = Math.max(80, w - pad.l - pad.r);
  const availH = Math.max(80, h - pad.t - pad.b);

  // 传递模式严格保持 1:1 正方形绘图区，使 φ(x) = x 基线成为真正的 45° 线
  const plotW = isDelta ? availW : Math.min(availW, availH);
  const plotH = isDelta ? availH : plotW;
  const x0 = pad.l + (availW - plotW) / 2;
  const y0 = pad.t + (availH - plotH) / 2;
  const toX = (p) => x0 + (p / 100) * plotW;

  let yMin = 0;
  let yMax = 100;
  let yTicks = [0, 25, 50, 75, 100];
  if (isDelta) {
    let maxAbs = showIsoRef ? 5.5 : 4;
    channels.forEach((c) => {
      if (!c.enabled || !Array.isArray(c.curve_21)) return;
      c.curve_21.forEach(([xp, yp]) => {
        const d = Math.abs(yp - xp);
        if (d > maxAbs) maxAbs = d;
      });
    });
    const halfSpan = maxAbs <= 6 ? 6 : maxAbs <= 10 ? 10 : Math.ceil((maxAbs + 1.5) / 5) * 5;
    const yStep = halfSpan <= 6 ? 2 : halfSpan <= 12 ? 5 : 5;
    const alignedSpan = Math.ceil(halfSpan / yStep) * yStep;
    yMin = -alignedSpan;
    yMax = alignedSpan;
    yTicks = [];
    for (let v = yMin; v <= yMax; v += yStep) yTicks.push(v);
  }
  const toY = (v) => y0 + (1 - (v - yMin) / Math.max(1e-6, yMax - yMin)) * plotH;

  // Δφ 模式下先铺 ISO 12647-2:2013 中间调阶调偏离公差带（±4% 生产公差，±2% 精密打样参考）
  if (isDelta && showIsoRef) {
    const yP4 = toY(4);
    const yM4 = toY(-4);
    ctx.fillStyle = "rgba(48, 209, 88, 0.08)";
    ctx.fillRect(x0, yP4, plotW, yM4 - yP4);
    for (const [val, alpha, dash] of [
      [4, 0.55, [4, 4]],
      [-4, 0.55, [4, 4]],
      [2, 0.3, [2, 4]],
      [-2, 0.3, [2, 4]],
    ]) {
      const ry = toY(val);
      ctx.save();
      ctx.strokeStyle = `rgba(48, 209, 88, ${alpha})`;
      ctx.lineWidth = 1;
      ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.moveTo(x0, ry);
      ctx.lineTo(x0 + plotW, ry);
      ctx.stroke();
      ctx.restore();
    }
    ctx.fillStyle = "rgba(48, 209, 88, 0.85)";
    ctx.font = "600 9.5px ui-monospace, Menlo, monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "bottom";
    ctx.fillText("ISO ±4%", x0 + plotW - 4, yP4 - 2);
  }

  // 纵横双网格 + 刻度
  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.lineWidth = 1;
  ctx.font = "10px ui-monospace, Menlo, monospace";
  for (let t = 0; t <= 100; t += 25) {
    const gx = toX(t);
    ctx.beginPath();
    ctx.moveTo(gx, y0);
    ctx.lineTo(gx, y0 + plotH);
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(`${t}%`, gx, y0 + plotH + 5);
  }
  for (const tv of yTicks) {
    const gy = toY(tv);
    ctx.beginPath();
    ctx.moveTo(x0, gy);
    ctx.lineTo(x0 + plotW, gy);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(`${tv > 0 && isDelta ? "+" : ""}${tv}%`, x0 - 6, gy);
  }

  // 外框轴线与轴标题
  ctx.strokeStyle = axis;
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x0, y0 + plotH);
  ctx.lineTo(x0 + plotW, y0 + plotH);
  ctx.stroke();

  ctx.fillStyle = sub;
  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("设定网点面积率 x (%)", x0 + plotW / 2, h - 3);
  drawRotatedYLabel(
    ctx,
    isDelta ? "相对 ICC 阶调偏移 Δφ (%)" : "等效 ICC 输入网点 φ(x) (%)",
    Math.max(13, x0 - 42),
    y0 + plotH / 2,
    sub,
    "left"
  );

  // 参考基线（φ(x) = x / Δφ = 0%）
  ctx.save();
  ctx.strokeStyle = withAlpha(sub, 0.72);
  ctx.lineWidth = 1.2;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  if (isDelta) {
    ctx.moveTo(toX(0), toY(0));
    ctx.lineTo(toX(100), toY(0));
  } else {
    ctx.moveTo(toX(0), toY(0));
    ctx.lineTo(toX(100), toY(100));
  }
  ctx.stroke();
  ctx.restore();

  let anyDrawn = false;
  channels.forEach((c) => {
    if (!c.enabled || !Array.isArray(c.curve_21) || c.curve_21.length < 2) return;
    anyDrawn = true;
    const ch = Number(c.channel) || 0;
    ctx.strokeStyle = colors[ch % colors.length];
    ctx.lineWidth = 2.1;
    ctx.beginPath();
    c.curve_21.forEach(([xPct, yPct], idx) => {
      const px = toX(xPct);
      const py = toY(isDelta ? yPct - xPct : yPct);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
  });

  if (!anyDrawn) {
    ctx.fillStyle = withAlpha(sub, 0.85);
    ctx.font = "11.5px system-ui, -apple-system, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("实测单色梯尺与基准 ICC 一致，1D 阶调保持恒等基线", x0 + plotW / 2, y0 + plotH / 2);
  }
}

/* ---------- 离屏缓存真实 CIE 1931 xy / CIE 1976 u'v' 马蹄色度彩虹底图 ---------- */
const _cieBgCache = new Map();

function _srgbEncode(c) {
  const v = Math.min(1, Math.max(0, c));
  return v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055;
}

/** 生成与绘图区严丝合缝的高清 CIE 马蹄形色度彩虹底图（按 mode 固定高清离屏缓存，缩放/调高零卡顿） */
function getCieHorseshoeCanvas(mode, plotW, plotH, xMax, yMax, locusPts) {
  const isUv = mode === "uv";
  // 按模式固定高清标准比例离屏缓存（xy: 800×900 严格 8:9；u'v': 700×700 严格 1:1），避免拖拽调高/缩放时反复重算像素
  const pw = isUv ? 700 : 800;
  const ph = isUv ? 700 : 900;
  const key = `${mode}:${pw}x${ph}:${xMax}:${yMax}`;
  if (_cieBgCache.has(key)) return _cieBgCache.get(key);

  const off = document.createElement("canvas");
  off.width = pw;
  off.height = ph;
  const g = off.getContext("2d");
  const img = g.createImageData(pw, ph);
  const data = img.data;

  for (let py = 0; py < ph; py++) {
    const cy = (1 - (py + 0.5) / ph) * yMax;
    for (let px = 0; px < pw; px++) {
      const cx = ((px + 0.5) / pw) * xMax;
      let x, y;
      if (isUv) {
        // CIE 1976 (u', v') → CIE 1931 (x, y) 精确逆变换
        const denom = 6 * cx - 16 * cy + 12;
        if (denom <= 1e-6) continue;
        x = (9 * cx) / denom;
        y = (4 * cy) / denom;
      } else {
        x = cx;
        y = cy;
      }
      if (y <= 1e-4) continue;
      const z = 1 - x - y;
      const X = x / y;
      const Y = 1.0;
      const Z = z / y;
      // CIE XYZ (D65) → linear sRGB
      let r = 3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z;
      let gr = -0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z;
      let b = 0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z;
      // 标准 CIE 色度图呈现：负值截零后按最大分量归一化至满亮度，再经 sRGB OETF 编码
      r = Math.max(0, r);
      gr = Math.max(0, gr);
      b = Math.max(0, b);
      const m = Math.max(r, gr, b);
      if (m <= 1e-9) continue;
      const idx = (py * pw + px) * 4;
      data[idx] = Math.round(_srgbEncode(r / m) * 255);
      data[idx + 1] = Math.round(_srgbEncode(gr / m) * 255);
      data[idx + 2] = Math.round(_srgbEncode(b / m) * 255);
      data[idx + 3] = 255;
    }
  }
  g.putImageData(img, 0, 0);

  // 严格按 CIE 1931 2° 1nm 光谱轨迹 + 紫线裁切马蹄形内部，剔除物理不可见区域
  const masked = document.createElement("canvas");
  masked.width = pw;
  masked.height = ph;
  const mg = masked.getContext("2d");
  mg.save();
  mg.beginPath();
  locusPts.forEach((p, i) => {
    const sx = (p.cx / xMax) * pw;
    const sy = (1 - p.cy / yMax) * ph;
    if (i === 0) mg.moveTo(sx, sy);
    else mg.lineTo(sx, sy);
  });
  mg.closePath();
  mg.clip();
  mg.drawImage(off, 0, 0);
  mg.restore();

  if (_cieBgCache.size > 6) _cieBgCache.clear();
  _cieBgCache.set(key, masked);
  return masked;
}

/** 4) CIE 1931 xy ([0,0.8]×[0,0.9]) / CIE 1976 u'v' ([0,0.7]×[0,0.7]) 严格 1:1 等比标准马蹄色度图（支持聚焦缩放与外置交互图例） */
export function drawChromaticityChart(
  canvas,
  gamutData,
  spectrum,
  {
    mode = "xy",
    refs = ["srgb", "dci-p3", "adobe-rgb", "rec2020"],
    showLegend = "auto",
    view = null,
    showWhitePoints = true,
  } = {}
) {
  if (!canvas) return null;
  const { ctx, w, h, text, sub, grid, axis, elev } = setupCanvas(canvas, 300, 280);

  const isUv = mode === "uv";
  // 严格标准坐标系边界：CIE 1931 xy 为 [0, 0.8]×[0, 0.9]；CIE 1976 u'v' 为 [0, 0.7]×[0, 0.7]，完整包络马蹄与全部刻度
  const fullXMax = isUv ? 0.7 : 0.8;
  const fullYMax = isUv ? 0.7 : 0.9;
  const covMap = isUv ? gamutData?.coverages_uv : gamutData?.coverages;

  // 解析视窗边界（默认全图；聚焦/缩放态保持严格 1:1 等比并裁切于合法色度域内）
  let xMin = 0;
  let xMax = fullXMax;
  let yMin = 0;
  let yMax = fullYMax;
  if (view && Number.isFinite(view.xMin) && Number.isFinite(view.xMax) && Number.isFinite(view.yMin) && Number.isFinite(view.yMax)) {
    const sx = Math.max(0.08, Math.min(fullXMax, view.xMax - view.xMin));
    const sy = Math.max(0.08, Math.min(fullYMax, view.yMax - view.yMin));
    xMin = Math.max(0, Math.min(fullXMax - sx, view.xMin));
    xMax = xMin + sx;
    yMin = Math.max(0, Math.min(fullYMax - sy, view.yMin));
    yMax = yMin + sy;
  }
  const spanX = Math.max(0.05, xMax - xMin);
  const spanY = Math.max(0.05, yMax - yMin);

  const REF_XY = {
    srgb: { label: "sRGB", color: "#0055d4", pts: [[0.64, 0.33], [0.30, 0.60], [0.15, 0.06]] },
    "dci-p3": { label: "Display P3", color: "#15803d", pts: [[0.68, 0.32], [0.265, 0.69], [0.15, 0.06]] },
    "adobe-rgb": { label: "Adobe RGB", color: "#a16207", pts: [[0.64, 0.33], [0.21, 0.71], [0.15, 0.06]] },
    rec2020: { label: "Rec.2020", color: "#c2410c", pts: [[0.708, 0.292], [0.17, 0.797], [0.131, 0.046]] },
  };
  const xyToUv = ([x, y]) => {
    const d = -2 * x + 12 * y + 3;
    return d > 1e-9 ? [(4 * x) / d, (9 * y) / d] : [0, 0];
  };

  const legendItems = [
    ...refs
      .filter((k) => REF_XY[k])
      .map((k) => {
        const cov = covMap?.[k];
        const suffix = cov != null ? ` ${(cov * 100).toFixed(1)}%` : "";
        return { label: `${REF_XY[k].label}${suffix}`, color: REF_XY[k].color, dash: [4, 3], width: 1.7 };
      }),
    { label: "工艺色域外包络", color: text, width: 2.2 },
  ];

  // 支持外置交互图例（showLegend: "none"）时彻底释放画布面积，把每一像素都留给 1:1 等比色度图
  const wantLegend = showLegend !== "none";
  const sideLegend = wantLegend && (showLegend === "side" || w >= 520);
  const legendColW = sideLegend ? 148 : 0;
  const topLegendH = wantLegend && !sideLegend ? drawWrappedLegend(ctx, legendItems, 44, 6, w - 56, sub) : 0;

  const pad = {
    l: 46,
    r: sideLegend ? legendColW + 14 : 14,
    t: topLegendH > 0 ? Math.max(14, topLegendH + 8) : 12,
    b: 40,
  };
  const availW = Math.max(100, w - pad.l - pad.r);
  const availH = Math.max(100, h - pad.t - pad.b);
  const scale = Math.min(availW / spanX, availH / spanY);
  const plotW = spanX * scale;
  const plotH = spanY * scale;
  const originX = pad.l + (availW - plotW) / 2;
  const originY = pad.t + (availH - plotH) / 2 + plotH;

  const toX = (v) => originX + (v - xMin) * scale;
  const toY = (v) => originY - (v - yMin) * scale;

  // 1) 解析 1nm 光谱轨迹
  let locusPts = [];
  if (spectrum && Array.isArray(spectrum.locus) && spectrum.locus.length > 2) {
    locusPts = spectrum.locus.map((p) => ({
      wl: p.wavelength,
      cx: isUv ? p.u_prime : p.x,
      cy: isUv ? p.v_prime : p.y,
      hex: p.hex || sub,
    }));
  } else if (spectrum) {
    const sx = isUv ? spectrum.u_prime : spectrum.x;
    const sy = isUv ? spectrum.v_prime : spectrum.y;
    if (Array.isArray(sx) && Array.isArray(sy)) {
      locusPts = sx.map((cx, i) => ({ wl: 380 + i, cx, cy: sy[i], hex: sub }));
    }
  }

  // 2) 先绘真实 CIE 色度彩虹马蹄底图（按视窗精准裁切缩放，60fps 无像素重算）
  const isDark = document.documentElement.dataset.theme === "dark";
  if (locusPts.length > 2) {
    const bgCanvas = getCieHorseshoeCanvas(isUv ? "uv" : "xy", plotW, plotH, fullXMax, fullYMax, locusPts);
    ctx.save();
    ctx.beginPath();
    ctx.rect(originX, originY - plotH, plotW, plotH);
    ctx.clip();
    ctx.globalAlpha = isDark ? 0.8 : 0.76;
    ctx.drawImage(bgCanvas, toX(0), toY(fullYMax), fullXMax * scale, fullYMax * scale);
    ctx.restore();
  }

  // 3) 1:1 严格等比封闭网格 + 自适应整洁刻度步长（0.1 / 0.05 / 0.02）
  const maxSpan = Math.max(spanX, spanY);
  const tickStep = maxSpan <= 0.16 ? 0.02 : maxSpan <= 0.38 ? 0.05 : 0.1;
  const tickDec = axisDecimals(tickStep);
  const tickFont = plotW >= 340 ? "10.5px ui-monospace, Menlo, monospace" : "10px ui-monospace, Menlo, monospace";

  ctx.lineWidth = 1;
  ctx.font = tickFont;
  const xStartIdx = Math.ceil((xMin - 1e-9) / tickStep);
  const xEndIdx = Math.floor((xMax + 1e-9) / tickStep);
  for (let i = xStartIdx; i <= xEndIdx; i++) {
    const v = Number((i * tickStep).toFixed(4));
    const x = toX(v);
    if (x < originX - 0.5 || x > originX + plotW + 0.5) continue;
    ctx.strokeStyle = grid;
    ctx.beginPath();
    ctx.moveTo(x, originY);
    ctx.lineTo(x, originY - plotH);
    ctx.stroke();
    ctx.strokeStyle = axis;
    ctx.beginPath();
    ctx.moveTo(x, originY);
    ctx.lineTo(x, originY + 4);
    ctx.stroke();
    ctx.fillStyle = sub;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(v.toFixed(tickDec), x, originY + 6);
  }
  const yStartIdx = Math.ceil((yMin - 1e-9) / tickStep);
  const yEndIdx = Math.floor((yMax + 1e-9) / tickStep);
  for (let i = yStartIdx; i <= yEndIdx; i++) {
    const v = Number((i * tickStep).toFixed(4));
    const y = toY(v);
    if (y > originY + 0.5 || y < originY - plotH - 0.5) continue;
    ctx.strokeStyle = grid;
    ctx.beginPath();
    ctx.moveTo(originX, y);
    ctx.lineTo(originX + plotW, y);
    ctx.stroke();
    ctx.strokeStyle = axis;
    ctx.beginPath();
    ctx.moveTo(originX - 4, y);
    ctx.lineTo(originX, y);
    ctx.stroke();
    ctx.fillStyle = sub;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(v.toFixed(tickDec), originX - 7, y);
  }
  // 完整四边封闭坐标框
  ctx.strokeStyle = axis;
  ctx.lineWidth = 1.1;
  ctx.strokeRect(originX, originY - plotH, plotW, plotH);

  // 轴标题与空间白点口径说明
  ctx.fillStyle = sub;
  ctx.font = plotW >= 340 ? "11px system-ui, -apple-system, sans-serif" : "10.5px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText(
    isUv ? "CIE 1976 u'（2° · D50 PCS → Bradford D65）" : "CIE 1931 x（2° · D50 PCS → Bradford D65）",
    originX + plotW / 2,
    h - 3
  );
  drawRotatedYLabel(ctx, isUv ? "CIE 1976 v'" : "CIE 1931 y", Math.max(12, originX - 36), originY - plotH / 2, sub, "left");

  // 4) 以下几何图层全部严格裁切在坐标框内，支持任意倍率放大平移不溢出
  const halo = withAlpha(elev, 0.94);
  const d65Coord = isUv ? [0.1978, 0.4683] : [0.3127, 0.3290];
  const d50Coord = isUv ? [0.2092, 0.4881] : [0.3457, 0.3585];
  const spectrumHits = [];
  const sampleHits = [];

  ctx.save();
  ctx.beginPath();
  ctx.rect(originX, originY - plotH, plotW, plotH);
  ctx.clip();

  if (locusPts.length > 2) {
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // 光谱轨迹清晰边界线
    ctx.beginPath();
    locusPts.forEach((p, i) => (i === 0 ? ctx.moveTo(toX(p.cx), toY(p.cy)) : ctx.lineTo(toX(p.cx), toY(p.cy))));
    ctx.strokeStyle = withAlpha(text, 0.86);
    ctx.lineWidth = 1.75;
    ctx.stroke();

    // 紫线闭合（380nm ↔ 700nm）
    const pLine = isUv ? spectrum?.purple_line_uv : spectrum?.purple_line;
    const pA = pLine ? pLine[0] : [locusPts[0].cx, locusPts[0].cy];
    const pB = pLine ? pLine[1] : [locusPts[locusPts.length - 1].cx, locusPts[locusPts.length - 1].cy];
    ctx.beginPath();
    ctx.setLineDash([4, 3]);
    ctx.strokeStyle = withAlpha(text, 0.65);
    ctx.lineWidth = 1.4;
    ctx.moveTo(toX(pA[0]), toY(pA[1]));
    ctx.lineTo(toX(pB[0]), toY(pB[1]));
    ctx.stroke();
    ctx.setLineDash([]);

    // 全部 380–700nm 光谱轨迹点注册至悬停命中表
    for (let i = 0; i < locusPts.length; i += 2) {
      const p = locusPts[i];
      const sx = toX(p.cx);
      const sy = toY(p.cy);
      if (sx >= originX - 8 && sx <= originX + plotW + 8 && sy >= originY - plotH - 8 && sy <= originY + 8) {
        spectrumHits.push({ kind: "spectrum", sx, sy, cx: p.cx, cy: p.cy, wl: p.wl });
      }
    }

    // 波长短刻度线与外侧标注（严格位于马蹄外侧且全部留在封闭坐标框内，随画布尺寸自适应疏密）
    const cx0 = toX(d65Coord[0]);
    const cy0 = toY(d65Coord[1]);
    const denseLabels = plotW >= 320;
    const labelWls = isUv
      ? denseLabels
        ? [460, 480, 500, 520, 540, 560, 580, 600, 620, 700]
        : [460, 480, 520, 560, 600, 700]
      : denseLabels
      ? [460, 480, 500, 520, 540, 560, 580, 600, 620, 700]
      : [460, 480, 520, 540, 560, 580, 600, 620, 700];
    const boxLeft = originX + 5;
    const boxRight = originX + plotW - 6;
    const boxTop = originY - plotH + 8;
    const boxBottom = originY - 8;
    const placed = [];
    ctx.font = plotW >= 360 ? "600 10px ui-monospace, Menlo, monospace" : "600 9.5px ui-monospace, Menlo, monospace";
    ctx.textBaseline = "middle";
    for (const wl of labelWls) {
      const p = locusPts.find((item) => item.wl === wl);
      if (!p) continue;
      const sx = toX(p.cx);
      const sy = toY(p.cy);
      if (sx < originX + 5 || sx > originX + plotW - 5 || sy < originY - plotH + 5 || sy > originY - 5) continue;
      let nx = sx - cx0;
      let ny = sy - cy0;
      const len = Math.hypot(nx, ny) || 1;
      nx /= len;
      ny /= len;
      if (wl === 520) { nx = isUv ? 0.15 : 0.0; ny = -1.0; }
      if (wl === 480) { nx = -0.95; ny = -0.15; }
      // 放大裁切态下若轨迹点紧贴右边框，将标注顺势偏上避开边框压字
      if (sx > originX + plotW - 22 && nx > 0.3) {
        nx = 0.25;
        ny = -0.96;
      }
      const nLen = Math.hypot(nx, ny) || 1;
      nx /= nLen;
      ny /= nLen;

      // 轨迹外伸短刻度线（5px）
      ctx.beginPath();
      ctx.strokeStyle = withAlpha(text, 0.72);
      ctx.lineWidth = 1;
      ctx.moveTo(sx, sy);
      ctx.lineTo(sx + nx * 5, sy + ny * 5);
      ctx.stroke();

      const labelTxt = String(wl);
      const tw = ctx.measureText(labelTxt).width;
      let picked = null;
      for (const dist of [11, 16, 21]) {
        const align = nx < -0.35 ? "right" : nx > 0.35 ? "left" : "center";
        let lx = sx + nx * dist;
        let ly = Math.min(Math.max(boxTop, sy + ny * dist), boxBottom);
        let left = align === "right" ? lx - tw : align === "left" ? lx : lx - tw / 2;
        if (left < boxLeft) {
          lx += boxLeft - left;
          left = boxLeft;
        } else if (left + tw > boxRight) {
          lx -= left + tw - boxRight;
          left = boxRight - tw;
        }
        const rect = { left: left - 2.5, right: left + tw + 2.5, top: ly - 5.5, bottom: ly + 5.5 };
        if (!placed.some((r) => rectsOverlap(rect, r))) {
          picked = { align, lx, ly, rect };
          break;
        }
      }
      if (!picked) continue;
      placed.push(picked.rect);
      ctx.textAlign = picked.align;
      ctx.strokeStyle = halo;
      ctx.lineWidth = 3.2;
      ctx.strokeText(labelTxt, picked.lx, picked.ly);
      ctx.fillStyle = text;
      ctx.fillText(labelTxt, picked.lx, picked.ly);
    }
    ctx.restore();
  }

  // 5) 标准参考色域三角形（D65，带细白光晕确保在彩虹底图上清晰可辨）
  for (const rKey of refs) {
    const r = REF_XY[rKey];
    if (!r) continue;
    const pts = isUv ? r.pts.map(xyToUv) : r.pts;
    ctx.save();
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(toX(x), toY(y)) : ctx.lineTo(toX(x), toY(y))));
    ctx.closePath();
    ctx.strokeStyle = "rgba(255, 255, 255, 0.78)";
    ctx.lineWidth = 3.0;
    ctx.stroke();
    ctx.strokeStyle = r.color;
    ctx.setLineDash([5, 3]);
    ctx.lineWidth = 1.75;
    ctx.stroke();
    ctx.restore();
  }

  // 6) 工艺色域 2D 外包络（高对比双层描边 + 轻透内区提示，仍保留完整悬停命中数据）
  if (gamutData) {
    const pts = isUv ? gamutData.uv_points : gamutData.xy_points;
    const hull = isUv ? gamutData.uv_hull : gamutData.hull;
    const labs = gamutData.lab_points || [];
    if (Array.isArray(pts) && pts.length) {
      const stride = Math.max(1, Math.floor(pts.length / 900));
      for (let i = 0; i < pts.length; i += stride) {
        const [cx, cy] = pts[i];
        const sx = toX(cx);
        const sy = toY(cy);
        if (sx >= originX - 8 && sx <= originX + plotW + 8 && sy >= originY - plotH - 8 && sy <= originY + 8) {
          sampleHits.push({ kind: "sample", sx, sy, cx, cy, lab: labs[i] || null });
        }
      }
    }
    if (Array.isArray(hull) && hull.length >= 3 && Array.isArray(pts)) {
      ctx.save();
      ctx.beginPath();
      hull.forEach((idx, i) => {
        const pt = pts[idx];
        if (!pt) return;
        if (i === 0) ctx.moveTo(toX(pt[0]), toY(pt[1]));
        else ctx.lineTo(toX(pt[0]), toY(pt[1]));
      });
      ctx.closePath();
      ctx.fillStyle = "rgba(17, 17, 20, 0.08)";
      ctx.fill();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.94)";
      ctx.lineWidth = 4.6;
      ctx.stroke();
      ctx.strokeStyle = "#111114";
      ctx.lineWidth = 2.3;
      ctx.stroke();
      ctx.restore();
    }
  }

  // 7) D65 / D50 白点标记
  if (showWhitePoints) {
    const drawWhitePoint = (coord, label, style) => {
      const wx = toX(coord[0]);
      const wy = toY(coord[1]);
      if (wx < originX - 2 || wx > originX + plotW + 2 || wy < originY - plotH - 2 || wy > originY + 2) return;
      ctx.save();
      if (style === "d65") {
        ctx.fillStyle = "rgba(255, 255, 255, 0.96)";
        ctx.beginPath(); ctx.arc(wx, wy, 4.8, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "#111114";
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(wx, wy, 3.0, 0, Math.PI * 2); ctx.stroke();
      } else {
        ctx.strokeStyle = "rgba(255, 255, 255, 0.94)";
        ctx.lineWidth = 3.4;
        ctx.beginPath();
        ctx.moveTo(wx - 4.0, wy); ctx.lineTo(wx + 4.0, wy);
        ctx.moveTo(wx, wy - 4.0); ctx.lineTo(wx, wy + 4.0);
        ctx.stroke();
        ctx.strokeStyle = "#d97706";
        ctx.lineWidth = 1.7;
        ctx.stroke();
      }
      ctx.font = plotW >= 340 ? "700 9.5px ui-monospace, Menlo, monospace" : "700 9px ui-monospace, Menlo, monospace";
      ctx.textAlign = style === "d65" ? "right" : "left";
      ctx.textBaseline = "middle";
      ctx.strokeStyle = "rgba(255, 255, 255, 0.94)";
      ctx.lineWidth = 3.4;
      const dx = style === "d65" ? -7 : 7;
      const dy = style === "d65" ? -8 : 9;
      ctx.strokeText(label, wx + dx, wy + dy);
      ctx.fillStyle = style === "d65" ? "#111114" : "#b45309";
      ctx.fillText(label, wx + dx, wy + dy);
      ctx.restore();
    };
    drawWhitePoint(d65Coord, "D65", "d65");
    drawWhitePoint(d50Coord, "D50", "d50");
  }

  ctx.restore(); // 解除绘图区裁切

  // 8) 宽画布内置右侧竖排图例（仅在未启用外置交互图例时绘制）
  if (sideLegend) {
    const rx = originX + plotW + 16;
    let ry = pad.t + 10;
    ctx.save();
    ctx.font = "600 10.5px system-ui, -apple-system, sans-serif";
    ctx.fillStyle = sub;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText("图例与覆盖率", rx, ry);
    ry += 18;
    ctx.font = "11px ui-monospace, Menlo, monospace";
    for (const it of legendItems) {
      ctx.save();
      ctx.strokeStyle = it.color;
      ctx.lineWidth = it.width || 1.6;
      if (it.dash) ctx.setLineDash(it.dash);
      ctx.beginPath();
      ctx.moveTo(rx, ry);
      ctx.lineTo(rx + 14, ry);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = text;
      ctx.fillText(it.label, rx + 20, ry);
      ry += 18;
    }
    ry += 6;
    ctx.font = "10.5px ui-monospace, Menlo, monospace";
    ctx.fillStyle = sub;
    ctx.fillText("○ D65 适配白点", rx, ry);
    ry += 16;
    ctx.fillStyle = "#b45309";
    ctx.fillText("+ D50 PCS 基准", rx, ry);
    ctx.restore();
  }

  return {
    mode: isUv ? "uv" : "xy",
    scale,
    plotRect: {
      left: originX,
      top: originY - plotH,
      right: originX + plotW,
      bottom: originY,
      width: plotW,
      height: plotH,
    },
    view: { xMin, xMax, yMin, yMax },
    fullBounds: { xMin: 0, xMax: fullXMax, yMin: 0, yMax: fullYMax },
    toScreen: (cx, cy) => [toX(cx), toY(cy)],
    fromScreen(px, py) {
      if (px < originX || px > originX + plotW || py < originY - plotH || py > originY) return null;
      return [xMin + (px - originX) / scale, yMin + (originY - py) / scale];
    },
    hitTest(px, py, radius = 10) {
      const findBest = (arr, maxR) => {
        let best = null;
        let bestD2 = maxR * maxR;
        for (const p of arr) {
          const d2 = (p.sx - px) ** 2 + (p.sy - py) ** 2;
          if (d2 <= bestD2) {
            bestD2 = d2;
            best = p;
          }
        }
        return { best, bestD2 };
      };
      const samp = findBest(sampleHits, radius);
      const spec = findBest(spectrumHits, Math.min(radius, 8));
      if (spec.best && (!samp.best || spec.bestD2 <= samp.bestD2 + 6)) return spec.best;
      return samp.best;
    },
  };
}

/** 5) CIE 15:2018 光谱功率分布（SPD）对比图（完整 Y 轴网格刻度 + 峰值归一化口径 + 可见光色带 + 换行图例） */
export function drawSpdChart(canvas, seriesList) {
  if (!canvas || !Array.isArray(seriesList) || !seriesList.length) return null;
  const { ctx, w, h, sub, grid, axis } = setupCanvas(canvas, 340, 250);
  const palette = ["#0a84ff", "#30d158", "#ff9f0a", "#ff453a", "#bf5af2", "#00a6d6", "#e12573", "#d4a017"];

  const coloredSeries = seriesList.map((s, si) => ({
    ...s,
    _color: s.color || palette[si % palette.length],
  }));

  const legendH = drawWrappedLegend(
    ctx,
    coloredSeries.map((s) => ({ label: s.label || s.id, color: s._color, width: 2 })),
    54,
    6,
    w - 72,
    sub
  );

  const pad = { l: 54, r: 18, t: Math.max(26, legendH + 10), b: 48 };
  const pw = Math.max(80, w - pad.l - pad.r);
  const ph = Math.max(80, h - pad.t - pad.b);

  const wlMin = 380;
  const wlMax = 730;
  const peakVal = Math.max(
    1.0,
    ...coloredSeries.flatMap((s) => (s.values || []).map((v) => Number(v) || 0))
  );
  // 峰值归一化 SPD 严格锁定 [0.0, 1.0] 整洁刻度（0.2 步长），避免 1.05 触发 0.25 步长被误舍入为 1.3
  const yAxis =
    peakVal <= 1.001
      ? { step: 0.2, max: 1.0, ticks: [0, 0.2, 0.4, 0.6, 0.8, 1.0] }
      : niceAxis(peakVal * 1.05, 5, 1.0);

  const toX = (wl) => pad.l + ((wl - wlMin) / (wlMax - wlMin)) * pw;
  const toY = (v) => pad.t + (1 - Math.max(0, Math.min(v, yAxis.max)) / yAxis.max) * ph;

  // 1) Y 轴横向网格线与刻度数值
  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.lineWidth = 1;
  ctx.font = "10.5px ui-monospace, Menlo, monospace";
  const dec = axisDecimals(yAxis.step);
  for (const yv of yAxis.ticks) {
    const y = toY(yv);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(yv.toFixed(dec), pad.l - 7, y);
  }

  // 2) X 轴纵向网格线与波长刻度
  for (let wl = 400; wl <= 700; wl += 50) {
    const x = toX(wl);
    ctx.beginPath();
    ctx.moveTo(x, pad.t);
    ctx.lineTo(x, pad.t + ph);
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(`${wl}`, x, pad.t + ph + 10);
  }

  // 3) 底部 4px 可见光谱色带（380–730 nm）
  const stripY = pad.t + ph + 2;
  const steps = Math.min(140, Math.max(40, Math.floor(pw / 3)));
  const segW = pw / steps;
  for (let i = 0; i < steps; i++) {
    const wl = wlMin + ((i + 0.5) / steps) * (wlMax - wlMin);
    ctx.fillStyle = wavelengthToRgbCss(wl);
    ctx.fillRect(pad.l + i * segW, stripY, segW + 0.6, 4);
  }

  // 外框轴线与轴标题
  ctx.strokeStyle = axis;
  ctx.beginPath();
  ctx.moveTo(pad.l, pad.t);
  ctx.lineTo(pad.l, pad.t + ph);
  ctx.lineTo(pad.l + pw, pad.t + ph);
  ctx.stroke();

  ctx.fillStyle = sub;
  ctx.font = "11px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("波长 λ (nm)", pad.l + pw / 2, h - 3);
  drawRotatedYLabel(ctx, "相对光谱功率（峰值归一化）", 14, pad.t + ph / 2, sub, "left");

  // 4) 绘制各光源 SPD 曲线（安全处理起点，跳过区间外或 NaN 点）
  coloredSeries.forEach((s) => {
    const wls = s.wavelengths || [];
    const vals = s.values || [];
    ctx.strokeStyle = s._color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < wls.length; i++) {
      const wl = Number(wls[i]);
      const v = Number(vals[i]);
      if (!Number.isFinite(wl) || !Number.isFinite(v) || wl < wlMin || wl > wlMax) continue;
      const x = toX(wl);
      const y = toY(v);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  });

  return {
    wlFromX(px) {
      if (px < pad.l || px > pad.l + pw) return null;
      const wl = wlMin + ((px - pad.l) / pw) * (wlMax - wlMin);
      return Math.max(wlMin, Math.min(wlMax, Math.round(wl / 5) * 5));
    },
    series: coloredSeries,
  };
}
