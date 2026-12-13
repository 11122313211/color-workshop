/* 零外部依赖高 DPI 色彩工程 Canvas 图表库（K-流形 / 飞轮收敛 / 1D TVI / CIE xy & u'v' / SPD） */

import { resolveToken, labToCss } from "./components.js";

function setupCanvas(canvas, minW = 300, minH = 220) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(minW, Math.floor(canvas.clientWidth || minW));
  const h = Math.max(minH, Math.floor(canvas.clientHeight || minH));
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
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
    grid: resolveToken("--separator") || "rgba(140,140,150,0.22)",
    bg: resolveToken("--surface-2") || "transparent",
  };
}

/** 1) 一维同色异谱 K-流形双轴交互折线图（左轴 C/M/Y/TAC%，右轴灵敏度 ‖∂Lab/∂x‖_F） */
export function drawKManifoldChart(canvas, data, { selectedIdx = -1, tacLimit = 300 } = {}) {
  if (!canvas || !data || !Array.isArray(data.points) || !data.points.length) return [];
  const { ctx, w, h, text, sub, grid } = setupCanvas(canvas, 340, 250);
  const pad = { l: 46, r: 48, t: 24, b: 32 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const pts = data.points;
  const kMax = Math.max(100, ...pts.map((p) => p.k_pct));
  const tacMax = Math.max(300, tacLimit, ...pts.map((p) => p.tac));
  const sensMax = Math.max(1.2, ...pts.map((p) => p.sensitivity_per_1pct || 0)) * 1.15;

  const toX = (k) => pad.l + (k / kMax) * pw;
  const toYInk = (pct) => pad.t + (1 - Math.min(pct, tacMax) / tacMax) * ph;
  const toYSens = (s) => pad.t + (1 - Math.min(s, sensMax) / sensMax) * ph;

  // 可行 K 区间绿底高亮
  const feas = pts.filter((p) => p.feasible);
  if (feas.length) {
    const x0 = toX(feas[0].k_pct);
    const x1 = toX(feas[feas.length - 1].k_pct);
    ctx.fillStyle = "rgba(48, 209, 88, 0.10)";
    ctx.fillRect(x0, pad.t, Math.max(4, x1 - x0), ph);
  }

  // 网格线
  ctx.strokeStyle = grid;
  ctx.lineWidth = 1;
  ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.fillStyle = sub;
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (ph * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();
    const inkTick = Math.round(tacMax * (1 - i / 4));
    ctx.textAlign = "right";
    ctx.fillText(`${inkTick}%`, pad.l - 6, y + 4);
    const sensTick = (sensMax * (1 - i / 4)).toFixed(2);
    ctx.textAlign = "left";
    ctx.fillText(sensTick, pad.l + pw + 6, y + 4);
  }

  // TAC 上限参考虚线
  const yTac = toYInk(tacLimit);
  ctx.save();
  ctx.strokeStyle = "rgba(255, 69, 58, 0.7)";
  ctx.setLineDash([5, 4]);
  ctx.beginPath();
  ctx.moveTo(pad.l, yTac);
  ctx.lineTo(pad.l + pw, yTac);
  ctx.stroke();
  ctx.restore();
  ctx.fillStyle = "rgba(255, 69, 58, 0.9)";
  ctx.textAlign = "left";
  ctx.fillText(`TAC ${tacLimit}%`, pad.l + 4, Math.max(pad.t + 11, yTac - 4));

  // X 轴 K% 刻度
  ctx.fillStyle = sub;
  ctx.textAlign = "center";
  for (let k = 0; k <= 100; k += 20) {
    const x = toX(k);
    ctx.fillText(`K${k}%`, x, h - 10);
  }

  // 绘制通道曲线（C / M / Y / TAC）
  const series = [
    { key: "C", color: "#00b4d8", fn: (p) => toYInk(p.recipe.C), width: 1.6 },
    { key: "M", color: "#e6397b", fn: (p) => toYInk(p.recipe.M), width: 1.6 },
    { key: "Y", color: "#d4a017", fn: (p) => toYInk(p.recipe.Y), width: 1.6 },
    { key: "TAC", color: text, fn: (p) => toYInk(p.tac), width: 2.2 },
    { key: "灵敏度", color: "#ff9f0a", fn: (p) => toYSens(p.sensitivity_per_1pct || 0), width: 2.0, dash: [4, 3] },
  ];

  for (const s of series) {
    ctx.save();
    ctx.strokeStyle = s.color;
    ctx.lineWidth = s.width;
    if (s.dash) ctx.setLineDash(s.dash);
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = toX(p.k_pct);
      const y = s.fn(p);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.restore();
  }

  // 节点散点与选中竖线
  const hitAreas = [];
  pts.forEach((p, i) => {
    const x = toX(p.k_pct);
    const y = toYInk(p.tac);
    hitAreas.push({ idx: i, x, y, point: p });
    ctx.beginPath();
    ctx.arc(x, y, i === selectedIdx ? 5.5 : p.feasible ? 3.2 : 2.2, 0, Math.PI * 2);
    ctx.fillStyle = i === selectedIdx ? "#30d158" : p.feasible ? text : sub;
    ctx.fill();
  });

  if (selectedIdx >= 0 && pts[selectedIdx]) {
    const sx = toX(pts[selectedIdx].k_pct);
    ctx.save();
    ctx.strokeStyle = "#30d158";
    ctx.lineWidth = 1.4;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(sx, pad.t);
    ctx.lineTo(sx, pad.t + ph);
    ctx.stroke();
    ctx.restore();
  }

  // 顶部图例
  let lx = pad.l;
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "left";
  for (const s of series) {
    ctx.fillStyle = s.color;
    ctx.fillRect(lx, 7, 10, 3);
    ctx.fillStyle = sub;
    ctx.fillText(s.key, lx + 13, 12);
    lx += ctx.measureText(s.key).width + 26;
  }
  return hitAreas;
}

/** 2) 飞轮三层误差收敛柱状阶梯图（Pure ICC → SCCA → 1D TVI → Flywheel） */
export function drawFlywheelStairChart(canvas, metrics) {
  if (!canvas || !metrics) return;
  const { ctx, w, h, text, sub, grid } = setupCanvas(canvas, 300, 210);
  const pad = { l: 44, r: 16, t: 22, b: 36 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const bars = [
    { label: "纯 ICC", val: Number(metrics.pure_icc_mean_de00 || 0), color: "#8e8e93" },
    { label: "+ SCCA", val: Number(metrics.after_scca_mean_de00 || 0), color: "#0a84ff" },
    { label: "+ 1D TVI", val: Number(metrics.after_1d_mean_de00 || 0), color: "#5e5ce6" },
    { label: "+ 4D 残差", val: Number(metrics.after_flywheel_mean_de00 || 0), color: "#30d158" },
  ];
  const yMax = Math.max(2.0, ...bars.map((b) => b.val)) * 1.18;

  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.font = "11px ui-monospace, Menlo, monospace";
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (ph * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText((yMax * (1 - i / 4)).toFixed(1), pad.l - 6, y + 4);
  }

  const slot = pw / bars.length;
  const bw = Math.min(54, slot * 0.52);
  bars.forEach((b, i) => {
    const cx = pad.l + slot * (i + 0.5);
    const bh = (b.val / yMax) * ph;
    const y = pad.t + ph - bh;
    ctx.fillStyle = b.color;
    ctx.beginPath();
    ctx.roundRect(cx - bw / 2, y, bw, Math.max(2, bh), [5, 5, 0, 0]);
    ctx.fill();

    ctx.fillStyle = text;
    ctx.textAlign = "center";
    ctx.font = "600 11px ui-monospace, Menlo, monospace";
    ctx.fillText(`ΔE ${b.val.toFixed(2)}`, cx, Math.max(14, y - 6));
    ctx.fillStyle = sub;
    ctx.font = "11px system-ui, sans-serif";
    ctx.fillText(b.label, cx, h - 12);
  });
}

/** 3) 4 通道 1D 有效网点 TVI 曲线图（相对 45° 线性基线） */
export function drawTviCurvesChart(canvas, curvesDoc) {
  if (!canvas) return;
  const { ctx, w, h, sub, grid } = setupCanvas(canvas, 300, 210);
  const pad = { l: 42, r: 16, t: 22, b: 30 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const toX = (p) => pad.l + (p / 100) * pw;
  const toY = (p) => pad.t + (1 - p / 100) * ph;

  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.font = "10px ui-monospace, Menlo, monospace";
  for (let t = 0; t <= 100; t += 25) {
    const x = toX(t);
    const y = toY(t);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(pad.l + pw, y);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText(`${t}%`, pad.l - 5, y + 3);
    ctx.textAlign = "center";
    ctx.fillText(`${t}%`, x, h - 10);
  }

  // 45° 理想无漂移基准线
  ctx.save();
  ctx.strokeStyle = sub;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(toX(0), toY(0));
  ctx.lineTo(toX(100), toY(100));
  ctx.stroke();
  ctx.restore();

  const colors = ["#00b4d8", "#e6397b", "#d4a017", "#a0a0ab"];
  const names = ["C", "M", "Y", "K"];
  const channels = (curvesDoc && curvesDoc.channels) || [];

  channels.forEach((c) => {
    if (!c.enabled || !Array.isArray(c.curve_21)) return;
    const ch = Number(c.channel) || 0;
    ctx.strokeStyle = colors[ch % colors.length];
    ctx.lineWidth = 2;
    ctx.beginPath();
    c.curve_21.forEach(([xPct, yPct], idx) => {
      const px = toX(xPct);
      const py = toY(yPct);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
  });

  // 图例
  let lx = pad.l;
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "left";
  channels.forEach((c) => {
    const ch = Number(c.channel) || 0;
    const label = c.enabled ? `${names[ch]}(Δ${c.max_shift_pct ?? 0}%)` : `${names[ch]}(线性)`;
    ctx.fillStyle = c.enabled ? colors[ch % colors.length] : sub;
    ctx.fillRect(lx, 7, 10, 3);
    ctx.fillStyle = sub;
    ctx.fillText(label, lx + 13, 12);
    lx += ctx.measureText(label).width + 22;
  });
}

/** 4) CIE 1931 xy / CIE 1976 u'v' 双模式色度图 */
export function drawChromaticityChart(canvas, gamutData, spectrum, { mode = "uv", refs = ["srgb", "dci-p3"] } = {}) {
  if (!canvas || !spectrum) return;
  const { ctx, w, h, text, sub, grid } = setupCanvas(canvas, 320, 290);
  const pad = { l: 40, r: 16, t: 16, b: 32 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const isUv = mode === "uv";
  const xMax = isUv ? 0.65 : 0.8;
  const yMax = isUv ? 0.62 : 0.9;
  const toX = (v) => pad.l + (v / xMax) * pw;
  const toY = (v) => pad.t + (1 - v / yMax) * ph;

  // 网格
  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.font = "10px ui-monospace, Menlo, monospace";
  const step = 0.1;
  for (let v = 0; v <= xMax + 1e-6; v += step) {
    const x = toX(v);
    ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + ph); ctx.stroke();
    ctx.textAlign = "center"; ctx.fillText(v.toFixed(1), x, h - 10);
  }
  for (let v = 0; v <= yMax + 1e-6; v += step) {
    const y = toY(v);
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + pw, y); ctx.stroke();
    ctx.textAlign = "right"; ctx.fillText(v.toFixed(1), pad.l - 5, y + 3);
  }

  // 光谱马蹄形轨迹
  const sx = isUv ? spectrum.u_prime : spectrum.x;
  const sy = isUv ? spectrum.v_prime : spectrum.y;
  if (Array.isArray(sx) && sx.length > 2) {
    ctx.save();
    ctx.beginPath();
    sx.forEach((xv, i) => {
      const px = toX(xv);
      const py = toY(sy[i]);
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.closePath();
    ctx.fillStyle = "rgba(128,128,140,0.08)";
    ctx.fill();
    ctx.strokeStyle = sub;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.restore();
  }

  // 标准参考三角形
  const REF_XY = {
    srgb: { label: "sRGB", color: "#0a84ff", pts: [[0.64, 0.33], [0.30, 0.60], [0.15, 0.06]] },
    "dci-p3": { label: "P3", color: "#30d158", pts: [[0.68, 0.32], [0.265, 0.69], [0.15, 0.06]] },
    "adobe-rgb": { label: "Adobe", color: "#ffd60a", pts: [[0.64, 0.33], [0.21, 0.71], [0.15, 0.06]] },
    rec2020: { label: "BT.2020", color: "#ff9f0a", pts: [[0.708, 0.292], [0.17, 0.797], [0.131, 0.046]] },
  };
  const xyToUv = ([x, y]) => {
    const d = -2 * x + 12 * y + 3;
    return d > 1e-9 ? [(4 * x) / d, (9 * y) / d] : [0, 0];
  };

  for (const rKey of refs) {
    const r = REF_XY[rKey];
    if (!r) continue;
    const pts = isUv ? r.pts.map(xyToUv) : r.pts;
    ctx.save();
    ctx.strokeStyle = r.color;
    ctx.setLineDash([4, 3]);
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(toX(x), toY(y)) : ctx.lineTo(toX(x), toY(y))));
    ctx.closePath();
    ctx.stroke();
    ctx.restore();
  }

  // 工艺采样点云与外包络
  if (gamutData) {
    const pts = isUv ? gamutData.uv_points : gamutData.xy_points;
    const hull = isUv ? gamutData.uv_hull : gamutData.hull;
    const labs = gamutData.lab_points || [];
    if (Array.isArray(pts) && pts.length) {
      const stride = Math.max(1, Math.floor(pts.length / 900));
      for (let i = 0; i < pts.length; i += stride) {
        const [px, py] = pts[i];
        ctx.fillStyle = labs[i] ? labToCss(labs[i]) : text;
        ctx.fillRect(toX(px) - 1.2, toY(py) - 1.2, 2.4, 2.4);
      }
    }
    if (Array.isArray(hull) && hull.length >= 3 && Array.isArray(pts)) {
      ctx.save();
      ctx.strokeStyle = text;
      ctx.lineWidth = 2;
      ctx.beginPath();
      hull.forEach((idx, i) => {
        const pt = pts[idx];
        if (!pt) return;
        if (i === 0) ctx.moveTo(toX(pt[0]), toY(pt[1]));
        else ctx.lineTo(toX(pt[0]), toY(pt[1]));
      });
      ctx.closePath();
      ctx.stroke();
      ctx.restore();
    }
  }

  // 轴标题
  ctx.fillStyle = sub;
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText(isUv ? "CIE 1976 u'v'（均匀色度）" : "CIE 1931 xy", pad.l + pw, pad.t + 12);
}

/** 5) 光谱功率分布（SPD）对比图（支持 CIE 15:2018 传统光源与 LED 系列） */
export function drawSpdChart(canvas, seriesList) {
  if (!canvas || !Array.isArray(seriesList) || !seriesList.length) return;
  const { ctx, w, h, sub, grid } = setupCanvas(canvas, 320, 230);
  const pad = { l: 42, r: 16, t: 22, b: 30 };
  const pw = Math.max(60, w - pad.l - pad.r);
  const ph = Math.max(60, h - pad.t - pad.b);

  const wlMin = 380;
  const wlMax = 730;
  const yMax = Math.max(
    1.1,
    ...seriesList.flatMap((s) => (s.values || []).map((v) => Number(v) || 0))
  ) * 1.08;

  const toX = (wl) => pad.l + ((wl - wlMin) / (wlMax - wlMin)) * pw;
  const toY = (v) => pad.t + (1 - Math.max(0, v) / yMax) * ph;

  ctx.strokeStyle = grid;
  ctx.fillStyle = sub;
  ctx.font = "10px ui-monospace, Menlo, monospace";
  for (let wl = 400; wl <= 700; wl += 50) {
    const x = toX(wl);
    ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + ph); ctx.stroke();
    ctx.textAlign = "center"; ctx.fillText(`${wl}nm`, x, h - 10);
  }

  const palette = ["#0a84ff", "#30d158", "#ff9f0a", "#ff453a", "#bf5af2", "#64d2ff"];
  let lx = pad.l;
  seriesList.forEach((s, si) => {
    const color = s.color || palette[si % palette.length];
    const wls = s.wavelengths || [];
    const vals = s.values || [];
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    wls.forEach((wl, i) => {
      if (wl < wlMin || wl > wlMax) return;
      const x = toX(wl);
      const y = toY(vals[i] || 0);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    ctx.fillStyle = color;
    ctx.fillRect(lx, 7, 10, 3);
    ctx.fillStyle = sub;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textAlign = "left";
    ctx.fillText(s.label || s.id, lx + 13, 12);
    lx += ctx.measureText(s.label || s.id).width + 24;
  });
}
