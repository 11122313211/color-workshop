/* 通用组件：toast / 空状态 / 徽标 / swatch / sparkline / 折叠披露 */

import { icon } from "./icons.js";
import { apiGet } from "./api.js";

/* ---------- toast ---------- */
export function toast(msg, type = "ok", { action } = {}) {
  let host = document.querySelector(".toast-host");
  if (!host) {
    host = document.createElement("div");
    host.className = "toast-host";
    host.setAttribute("role", "status");
    host.setAttribute("aria-live", "polite");
    document.body.appendChild(host);
  }
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  const ic = type === "ok" ? "check" : type === "warn" ? "warn" : "xmark";
  host.setAttribute("aria-live", type === "err" ? "assertive" : "polite");
  el.innerHTML = `${icon(ic)}<span></span>`;
  el.querySelector("span").textContent = msg;
  if (action && action.label) {
    const btn = document.createElement("button");
    btn.className = "toast-action";
    btn.textContent = action.label;
    btn.addEventListener("click", () => { dismiss(); action.onClick && action.onClick(); });
    el.appendChild(btn);
  }
  host.appendChild(el);
  const ttl = type === "err" ? 4000 : 2600;
  const timer = setTimeout(dismiss, ttl);
  function dismiss() {
    clearTimeout(timer);
    el.classList.add("out");
    setTimeout(() => el.remove(), 260);
  }
  return dismiss;
}

/* ---------- 空状态 / 错误态 / 骨架 ---------- */
export function emptyState({ iconName = "flask", title = "", desc = "", action = "" }) {
  return `<div class="empty">${icon(iconName)}
    <div class="empty-title">${esc(title)}</div>
    <div class="empty-desc">${esc(desc)}</div>${action}</div>`;
}

/** 错误态（可重试）：返回 HTML，调用方绑定 .btn-retry 点击 */
export function errorState(msg, { retry = true } = {}) {
  return `<div class="card"><div class="issue issue-error">${icon("xmark")}<span>${esc(msg)}</span>
    ${retry ? `<span style="flex:1"></span><button class="btn btn-secondary btn-sm btn-retry">重试</button>` : ""}</div></div>`;
}

/** 骨架屏卡片（列表首屏占位，reduced-motion 下为静态灰块） */
export function skeletonCards(n = 4) {
  return `<div class="card-grid">${Array.from(
    { length: n },
    () => `<div class="card skeleton-card" aria-hidden="true">
      <div class="skeleton sk-icon"></div>
      <div class="skeleton sk-line"></div>
      <div class="skeleton sk-line short"></div>
    </div>`
  ).join("")}</div>`;
}

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/** 校验安全 hex 颜色串（防止 style 属性注入） */
export function safeHex(color, fallback = "#8e8e93") {
  const s = String(color ?? "").trim();
  return /^#[0-9a-fA-F]{3,8}$/.test(s) ? s : fallback;
}

/** 校验安全图片 data URI（防止 src 属性注入） */
export function safeImageUri(uri) {
  const s = String(uri ?? "").trim();
  return /^data:image\/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$/.test(s) ? s : "";
}

/** 以 Blob 方式下载纯文本/CSV/CGATS，替代废弃的 unescape + btoa data URI */
export function downloadText(text, filename, mime = "text/plain;charset=utf-8") {
  const blob = new Blob([String(text ?? "")], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}

/* ---------- 徽标 ---------- */
export function statusBadge(deltaE, tolerance = 2.0) {
  if (deltaE <= tolerance) return `<span class="badge badge-green">${icon("check")}达标 ΔE ${deltaE}</span>`;
  if (deltaE <= 5) return `<span class="badge badge-orange">可用 ΔE ${deltaE}</span>`;
  return `<span class="badge badge-red">超差 ΔE ${deltaE}</span>`;
}

/* ---------- Lab → sRGB（D50 PCS，Bradford 色适应） ---------- */
// Bradford D50->D65 矩阵
const M_ADAPT = [
  [0.9555766, -0.0230393, 0.0631636],
  [-0.0282895, 1.0099416, 0.0210077],
  [0.0122982, -0.0204830, 1.3299098],
];
const XYZ_D50 = [0.96422, 1.0, 0.82521]; // CIE D50 2° 白点 XYZ (ICC PCS)
const M_XYZ2RGB = [
  [3.2404542, -1.5371385, -0.4985314],
  [-0.9692660, 1.8760108, 0.0415560],
  [0.0556434, -0.2040259, 1.0572252],
];

function mul3(m, v) {
  return [
    m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
    m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
    m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
  ];
}

// CIE 15:2018 精确反变换常数：ε = (6/29)³, κ = (29/3)³
const LAB_DELTA = 6 / 29;
const LAB_KAPPA = 24389 / 27;

function labToXyzD65(lab) {
  const [L, a, b] = lab;
  const fy = (L + 16) / 116;
  const fx = fy + a / 500;
  const fz = fy - b / 200;
  const fInv = (f) => (f > LAB_DELTA ? f ** 3 : (116 * f - 16) / LAB_KAPPA);
  const xyzD50 = [
    fInv(fx) * XYZ_D50[0],
    (L > 8 ? fy ** 3 : L / LAB_KAPPA) * XYZ_D50[1],
    fInv(fz) * XYZ_D50[2],
  ];
  // M_ADAPT 已完整包含 Bradford D50→D65 色适应（M_ADAPT · XYZ_D50 == XYZ_D65），严禁二次缩放
  return mul3(M_ADAPT, xyzD50);
}

function srgbOetf(c) {
  const clamped = Math.min(1, Math.max(0, c));
  return clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
}

/** CIELAB（D50 白点，ICC PCS）→ sRGB hex（用于前端色块显示） */
export function labToHex(lab) {
  const xyzD65 = labToXyzD65(lab);
  const rgb = mul3(M_XYZ2RGB, xyzD65).map((c) => Math.round(srgbOetf(c) * 255));
  return "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
}

/** CIELAB（D50 PCS）→ linear sRGB [0,1]^3（WebGL 顶点色用，不经过 gamma） */
export function labToLinearRgb(lab) {
  const xyzD65 = labToXyzD65(lab);
  return mul3(M_XYZ2RGB, xyzD65).map((c) => Math.min(1, Math.max(0, c)));
}

export function swatch(lab, { size = "", label = "" } = {}) {
  const hex = labToHex(lab);
  return `<div class="swatch ${esc(size)}" style="background:${labToCss(lab)}" title="Lab(${lab.map((v) => Math.round(v * 10) / 10).join(", ")})">
    </div>${label ? `<div class="swatch-label">${esc(label)}<br><span class="swatch-meta">${hex}</span></div>` : ""}`;
}

/* ---------- canvas 颜色工具（主题令牌 / L* 真彩 / display-p3） ---------- */

/** 读取 CSS 设计令牌的真实计算值（canvas 不认识 var()，必须解析成具体颜色） */
export function resolveToken(name) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || "#8e8e93";
}

let _p3Css = null;
/** 浏览器是否支持 color(display-p3 …) 颜色语法 */
export function p3Available() {
  if (_p3Css === null) {
    _p3Css = typeof CSS !== "undefined" && CSS.supports && CSS.supports("color", "color(display-p3 1 0 0)");
  }
  return _p3Css;
}

let _p3Ctx = null;
/** canvas 2d context 的最优色域选项（支持则用 display-p3，色域边缘色样不再被裁剪） */
export function bestCtxOptions() {
  if (_p3Ctx !== null) return _p3Ctx;
  _p3Ctx = { colorSpace: "srgb" };
  try {
    const c = document.createElement("canvas").getContext("2d", { colorSpace: "display-p3" });
    if (c && c.getContextAttributes && c.getContextAttributes().colorSpace === "display-p3") {
      _p3Ctx = { colorSpace: "display-p3" };
    }
  } catch (_) { /* 老浏览器回退 srgb */ }
  return _p3Ctx;
}

// XYZ(D65) → linear Display-P3（经 colour-science Display P3 colourspace 矩阵校准）
const M_XYZ2P3 = [
  [2.4934969, -0.9313836, -0.4027108],
  [-0.8294890, 1.7626641, 0.0236247],
  [0.0358458, -0.0761724, 0.9568845],
];

/** CIELAB（D50 PCS）→ CSS 颜色串。P3 可用时经 Display-P3 OETF 编码输出 color(display-p3 …)，否则 sRGB hex */
export function labToCss(lab) {
  if (!p3Available()) return labToHex(lab);
  const xyzD65 = labToXyzD65(lab);
  // CSS color(display-p3 r g b) 接收与 sRGB 相同的非线性伽马编码值（OETF）
  const rgb = mul3(M_XYZ2P3, xyzD65).map((c) => srgbOetf(c));
  return `color(display-p3 ${rgb.map((v) => v.toFixed(4)).join(" ")})`;
}

/** 把颜色串转为带 alpha 的 canvas 可用颜色（hex / var() / rgb / p3 均可） */
export function withAlpha(color, alpha) {
  let c = String(color);
  if (c.startsWith("var(")) c = resolveToken(c.slice(4, -1).trim());
  c = c.trim();
  if (c.startsWith("#")) {
    const h = c.length === 4
      ? "#" + [...c.slice(1)].map((ch) => ch + ch).join("")
      : c;
    const r = parseInt(h.slice(1, 3), 16), g = parseInt(h.slice(3, 5), 16), b = parseInt(h.slice(5, 7), 16);
    return `rgba(${r},${g},${b},${alpha})`;
  }
  if (c.startsWith("rgb(")) return c.replace("rgb(", "rgba(").replace(")", `,${alpha})`);
  if (c.startsWith("rgba(")) return c.replace(/[\d.]+\)$/, `${alpha})`);
  if (c.startsWith("color(")) return c.replace(/\)$/, ` / ${alpha})`);
  return c; // 其他语法原样返回
}

/* ---------- 配方芯片（C/M/Y/K 大数字 + 条） ---------- */
const CHANNEL_COLORS = { C: "#30b0c7", M: "#af52de", Y: "#ffcc00", K: "#48484a", R: "#ff3b30", G: "#34c759", B: "#007aff" };

export function recipeLine(recipe) {
  return `<div class="recipe-line">${Object.entries(recipe || {})
    .map(([ch, val]) => {
      const color = CHANNEL_COLORS[ch] || "var(--accent)";
      const num = Math.min(100, Math.max(0, Number(val) || 0));
      return `<div class="recipe-chip">
        <span class="val">${esc(val)}</span>
        <span class="ch" style="color:${color}">${esc(ch)}</span>
        <span class="bar"><i style="width:${num}%;background:${color}"></i></span>
      </div>`;
    })
    .join("")}</div>`;
}

/* ---------- 迭代轨迹 sparkline ---------- */
export function sparkline(values, { width = 120, height = 30, tolerance = 2.0 } = {}) {
  if (!Array.isArray(values) || !values.length) return "";
  const clean = values.map((v) => {
    const n = Number(v);
    return Number.isFinite(n) && n >= 0 ? n : 0;
  });
  const tol = Number.isFinite(Number(tolerance)) && Number(tolerance) > 0 ? Number(tolerance) : 2.0;
  const max = Math.max(1e-6, ...clean, tol * 1.4);
  const pts = clean.map((v, i) => {
    const x = (i / Math.max(clean.length - 1, 1)) * (width - 4) + 2;
    const y = height - 3 - (v / max) * (height - 6);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const tolY = height - 3 - (tol / max) * (height - 6);
  const color = clean[clean.length - 1] <= tol ? "var(--green)" : "var(--orange)";
  return `<svg width="${width}" height="${height}" class="spark" aria-hidden="true">
    <line x1="2" y1="${tolY.toFixed(1)}" x2="${width - 2}" y2="${tolY.toFixed(1)}" stroke="var(--label-3)" stroke-dasharray="3 3" stroke-width="1"/>
    <polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    ${pts.map((p) => `<circle cx="${p.split(",")[0]}" cy="${p.split(",")[1]}" r="2" fill="${color}"/>`).join("")}
  </svg>`;
}

/* ---------- 折叠披露（手风琴，支持 localStorage 记忆） ---------- */
export function disclosure(title, bodyHtml, open = false, key = "") {
  const storageKey = key ? (key.startsWith("cw.acc.") ? key : `cw.acc.${key}`) : "";
  let isOpen = Boolean(open);
  if (storageKey) {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved === "1") isOpen = true;
      else if (saved === "0") isOpen = false;
    } catch (_) { /* 忽略存储异常 */ }
  }
  return `<div class="disclosure ${isOpen ? "open" : ""}"${storageKey ? ` data-acc-key="${esc(storageKey)}"` : ""}>
    <button class="disclosure-head" type="button" aria-expanded="${isOpen ? "true" : "false"}"><span class="chevron">${icon("chevronR")}</span><span>${esc(title)}</span></button>
    <div class="disclosure-body">${bodyHtml}</div>
  </div>`;
}
export function bindDisclosures(root) {
  if (!root) return;
  root.querySelectorAll(".disclosure-head").forEach((btn) => {
    if (btn.dataset.accBound === "1") return;
    btn.dataset.accBound = "1";
    btn.addEventListener("click", () => {
      const wrap = btn.closest(".disclosure");
      if (!wrap) return;
      const isOpen = wrap.classList.toggle("open");
      btn.setAttribute("aria-expanded", isOpen ? "true" : "false");
      const key = wrap.dataset.accKey;
      if (key) {
        try { localStorage.setItem(key, isOpen ? "1" : "0"); } catch (_) {}
      }
    });
  });
}

/* ---------- CIE 1931 色度图（canvas，DPR 校准，等比坐标） ---------- */

// 光谱轨迹数据缓存（Promise 复用，多视图共享）
let _spectrumPromise = null;

/** 拉取 CIE 1931 光谱轨迹（后端 colour CMF 权威计算），模块级缓存 */
export function fetchSpectrum() {
  if (!_spectrumPromise) {
    _spectrumPromise = apiGet("/api/visualization/spectrum").catch((e) => {
      _spectrumPromise = null; // 失败允许重试
      throw e;
    });
  }
  return _spectrumPromise;
}

const LOCUS_LABEL_WAVELENGTHS = [460, 480, 520, 540, 560, 580, 600, 620, 700];

function rectsOverlap(a, b) {
  return !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
}

/**
 * 光谱轨迹置顶绘制：先铺背景描边，再叠加波长标注并做碰撞避让。
 * 返回所有轨迹点的屏幕坐标，供 gamut-view 的悬停命中使用。
 */
function drawSpectrumOverlay(ctx, spectrum, px, py, w, h, pad) {
  if (!spectrum || !spectrum.locus || spectrum.locus.length < 2) return [];
  const locus = spectrum.locus;
  const spectrumPoints = locus.map((point) => ({
    kind: "spectrum",
    wavelength: point.wavelength,
    x: point.x,
    y: point.y,
    sx: px(point.x),
    sy: py(point.y),
    hex: point.hex,
  }));
  const haloColor = withAlpha(resolveToken("--bg-elev"), 0.92);
  ctx.save();
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  const trace = () => {
    ctx.beginPath();
    locus.forEach((p, i) => {
      const x = px(p.x);
      const y = py(p.y);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
  };

  // 中性底描边把光谱轨迹从密集点云中“托”出来，再按波长着色。
  trace();
  ctx.strokeStyle = haloColor;
  ctx.lineWidth = 5;
  ctx.stroke();
  ctx.lineWidth = 2.2;
  for (let i = 1; i < locus.length; i++) {
    ctx.beginPath();
    ctx.strokeStyle = locus[i].hex;
    ctx.moveTo(px(locus[i - 1].x), py(locus[i - 1].y));
    ctx.lineTo(px(locus[i].x), py(locus[i].y));
    ctx.stroke();
  }

  if (spectrum.purple_line) {
    const [a, b] = spectrum.purple_line;
    ctx.beginPath();
    ctx.strokeStyle = haloColor;
    ctx.lineWidth = 4.5;
    ctx.setLineDash([5, 4]);
    ctx.moveTo(px(a[0]), py(a[1]));
    ctx.lineTo(px(b[0]), py(b[1]));
    ctx.stroke();
    ctx.strokeStyle = "#c95cd6";
    ctx.lineWidth = 1.6;
    ctx.stroke();
    ctx.setLineDash([]);
  }

  // 波长标注：沿“白点 → 轨迹点”的外法线放置，并用屏幕矩形避让。
  const centerX = px(0.3127);
  const centerY = py(0.329);
  const placed = [];
  ctx.font = "600 9px ui-monospace, monospace";
  ctx.textBaseline = "middle";
  for (const wavelength of LOCUS_LABEL_WAVELENGTHS) {
    const index = locus.findIndex((p) => p.wavelength === wavelength);
    if (index < 0) continue;
    const point = locus[index];
    const x = px(point.x);
    const y = py(point.y);
    let nx = x - centerX;
    let ny = y - centerY;
    const norm = Math.hypot(nx, ny) || 1;
    nx /= norm;
    ny /= norm;
    const text = String(wavelength);
    const textWidth = ctx.measureText(text).width;
    let selected = null;
    for (const distance of [10, 15, 21]) {
      const align = nx < -0.25 ? "right" : nx > 0.25 ? "left" : "center";
      let anchorX = x + nx * distance;
      const anchorY = y + ny * distance;
      let left =
        align === "right" ? anchorX - textWidth : align === "left" ? anchorX : anchorX - textWidth / 2;
      let top = anchorY - 5;
      if (left < pad.l + 2) {
        anchorX += pad.l + 2 - left;
        left = pad.l + 2;
      } else if (left + textWidth > w - pad.r - 2) {
        anchorX -= left + textWidth - (w - pad.r - 2);
        left = w - pad.r - 2 - textWidth;
      }
      if (top < 4) {
        top = 4;
      } else if (top + 10 > h - 4) {
        top = h - 14;
      }
      const rect = {
        left: left - 2,
        right: left + textWidth + 2,
        top,
        bottom: top + 10,
      };
      if (!placed.some((other) => rectsOverlap(rect, other))) {
        selected = { align, anchorX, anchorY, rect };
        break;
      }
    }
    if (!selected) continue;
    placed.push(selected.rect);
    ctx.beginPath();
    ctx.strokeStyle = withAlpha(resolveToken("--label-3"), 0.55);
    ctx.lineWidth = 1;
    ctx.moveTo(x + nx * 4, y + ny * 4);
    ctx.lineTo(selected.anchorX, selected.anchorY);
    ctx.stroke();
    ctx.textAlign = selected.align;
    ctx.strokeStyle = haloColor;
    ctx.lineWidth = 3.2;
    ctx.strokeText(text, selected.anchorX, selected.anchorY);
    ctx.fillStyle = withAlpha(resolveToken("--label-2"), 0.92);
    ctx.fillText(text, selected.anchorX, selected.anchorY);
  }

  // 白点标注：同时标出 D65（参考 RGB 白点）与 D50（ICC PCS 基准白点）
  const whitePoints = [
    { label: "D65", x: 0.3127, y: 0.329, dx: 7, dy: -8, kind: "circle" },
    { label: "D50", x: 0.3457, y: 0.3585, dx: 7, dy: 9, kind: "cross" },
  ];
  for (const wp of whitePoints) {
    const wx = px(wp.x);
    const wy = py(wp.y);
    if (wp.kind === "circle") {
      ctx.beginPath();
      ctx.fillStyle = haloColor;
      ctx.arc(wx, wy, 4.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.strokeStyle = withAlpha(resolveToken("--label"), 0.9);
      ctx.lineWidth = 1.4;
      ctx.arc(wx, wy, 2.8, 0, Math.PI * 2);
      ctx.stroke();
    } else {
      ctx.strokeStyle = withAlpha(resolveToken("--orange"), 0.9);
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(wx - 3.5, wy);
      ctx.lineTo(wx + 3.5, wy);
      ctx.moveTo(wx, wy - 3.5);
      ctx.lineTo(wx, wy + 3.5);
      ctx.stroke();
    }
    ctx.textAlign = "left";
    ctx.font = "600 9px ui-monospace, monospace";
    ctx.strokeStyle = haloColor;
    ctx.lineWidth = 3;
    ctx.strokeText(wp.label, wx + wp.dx, wy + wp.dy);
    ctx.fillStyle = wp.kind === "cross" ? withAlpha(resolveToken("--orange"), 0.95) : withAlpha(resolveToken("--label-2"), 0.92);
    ctx.fillText(wp.label, wx + wp.dx, wy + wp.dy);
  }
  ctx.restore();
  return spectrumPoints;
}

/**
 * 绘制 CIE 1931 xy 色度图（严格 1:1 等比居中，兼容矩形画布，杜绝拉伸变形）。
 * series: [{points: [[x,y]...], color, fill, hull, labPoints, alphaFn, pointSize}]
 */
export function drawCie(canvas, series, opts = {}) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(240, Math.floor(canvas.clientWidth || 400));
  const h = Math.max(220, Math.floor(canvas.clientHeight || w));
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d", bestCtxOptions());
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const pad = { l: 42, r: 16, t: 16, b: 36 };
  const X_MAX = 0.8;
  const Y_MAX = 0.9;
  // 统一比例尺：x ∈ [0, 0.8], y ∈ [0, 0.9] 严格共享同一像素/色度单位，在矩形容器中居中绘制
  const availW = Math.max(80, w - pad.l - pad.r);
  const availH = Math.max(80, h - pad.t - pad.b);
  const scale = Math.min(availW / X_MAX, availH / Y_MAX);
  const plotW = X_MAX * scale;
  const plotH = Y_MAX * scale;
  const originX = pad.l + (availW - plotW) / 2;
  const originY = pad.t + (availH - plotH) / 2 + plotH;
  const px = (x) => originX + x * scale;
  const py = (y) => originY - y * scale;

  // 网格 + 完整 0.0..0.8 / 0.0..0.9 坐标刻度
  ctx.strokeStyle = withAlpha(resolveToken("--label-3"), 0.2);
  ctx.fillStyle = withAlpha(resolveToken("--label-2"), 0.85);
  ctx.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 8; i++) {
    const v = i / 10;
    const sx = px(v);
    ctx.beginPath();
    ctx.moveTo(sx, py(0));
    ctx.lineTo(sx, py(Y_MAX));
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(v.toFixed(1), sx, originY + 5);
  }
  for (let i = 0; i <= 9; i++) {
    const v = i / 10;
    const sy = py(v);
    ctx.beginPath();
    ctx.moveTo(px(0), sy);
    ctx.lineTo(px(X_MAX), sy);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(v.toFixed(1), originX - 6, sy);
  }

  // 完整四边封闭坐标框与轴标题
  ctx.strokeStyle = withAlpha(resolveToken("--label-3"), 0.48);
  ctx.strokeRect(originX, py(Y_MAX), plotW, plotH);

  ctx.fillStyle = withAlpha(resolveToken("--label-2"), 0.9);
  ctx.font = "10.5px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText("CIE 1931 x（2° · D50 PCS → Bradford D65）", originX + plotW / 2, h - 2);
  ctx.save();
  ctx.translate(12, originY - plotH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillText("CIE 1931 y", 0, 0);
  ctx.restore();

  // 系列（色域多边形 / 凸包 / 点集）
  for (const s of series) {
    if (!s.points || !s.points.length) continue;
    const solid = withAlpha(s.color, 1);
    if (s.hull && s.hull.length >= 3) {
      ctx.beginPath();
      s.hull.forEach((idx, i) => {
        const [x, y] = s.points[idx];
        i ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y));
      });
      ctx.closePath();
      ctx.fillStyle = withAlpha(s.color, s.hullAlpha ?? 0.12);
      ctx.fill();
      ctx.strokeStyle = solid;
      ctx.lineWidth = s.hullWidth ?? 2;
      ctx.stroke();
    }
    if (s.fill && s.points.length > 2) {
      ctx.beginPath();
      s.points.forEach(([x, y], i) => (i ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y))));
      ctx.closePath();
      ctx.fillStyle = withAlpha(s.color, s.fillAlpha ?? 0.13);
      ctx.fill();
      ctx.strokeStyle = solid;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    } else if (!s.hidePoints && s.labPoints && s.labPoints.length === s.points.length) {
      const r = s.pointSize ?? 1.8;
      for (let i = 0; i < s.points.length; i++) {
        const alpha = s.alphaFn ? s.alphaFn(i) : (s.pointAlpha ?? 0.85);
        if (alpha <= 0.01) continue;
        const [x, y] = s.points[i];
        ctx.fillStyle = withAlpha(labToCss(s.labPoints[i]), alpha);
        ctx.beginPath();
        ctx.arc(px(x), py(y), r, 0, Math.PI * 2);
        ctx.fill();
      }
    } else if (!s.hidePoints) {
      ctx.fillStyle = withAlpha(s.color, s.dotAlpha ?? 0.4);
      for (const [x, y] of s.points) {
        ctx.beginPath();
        ctx.arc(px(x), py(y), s.pointSize ?? 1.6, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  // 凸包轮廓最后再描一遍，避免被高密度采样点盖住边界。
  for (const s of series) {
    if (!s.hull || s.hull.length < 3) continue;
    ctx.beginPath();
    s.hull.forEach((idx, i) => {
      const [x, y] = s.points[idx];
      i ? ctx.lineTo(px(x), py(y)) : ctx.moveTo(px(x), py(y));
    });
    ctx.closePath();
    ctx.strokeStyle = withAlpha(s.color, 1);
    ctx.lineWidth = s.hullWidth ?? 2;
    ctx.stroke();
  }

  // 光谱轨迹置顶绘制，带背景描边与碰撞避让。
  const spectrumPoints = drawSpectrumOverlay(ctx, opts.spectrum, px, py, w, h, pad);

  return { size: Math.min(w, h), width: w, height: h, scale, spectrumPoints, toScreen: (x, y) => [px(x), py(y)] };
}

/* ---------- 模态（Esc / 焦点圈闭 / 焦点还原 / aria） ---------- */
let modalSeq = 0;
const modalStack = [];
let modalA11ySnapshot = null;
let modalBodyOverflow = null;

function setInert(el, inert) {
  if (inert) {
    el.setAttribute("inert", "");
    el.inert = true;
  } else {
    el.removeAttribute("inert");
    el.inert = false;
  }
}

function syncModalA11y() {
  const top = modalStack[modalStack.length - 1];
  if (!top || !modalA11ySnapshot) return;

  const backgrounds = [document.querySelector(".wb-app") || document.querySelector(".app"), ...document.querySelectorAll(".modal-mask")];
  backgrounds.forEach((el) => {
    if (!el) return;
    if (!modalA11ySnapshot.has(el)) {
      modalA11ySnapshot.set(el, {
        inert: el.hasAttribute("inert"),
        ariaHidden: el.getAttribute("aria-hidden"),
      });
    }
    const isTop = el === top.mask;
    setInert(el, !isTop);
    if (isTop) {
      const original = modalA11ySnapshot.get(el).ariaHidden;
      if (original == null) el.removeAttribute("aria-hidden");
      else el.setAttribute("aria-hidden", original);
    } else {
      el.setAttribute("aria-hidden", "true");
    }
  });
}

function restoreModalA11y() {
  if (modalA11ySnapshot) {
    modalA11ySnapshot.forEach((state, el) => {
      if (!el.isConnected) return;
      setInert(el, state.inert);
      if (state.ariaHidden == null) el.removeAttribute("aria-hidden");
      else el.setAttribute("aria-hidden", state.ariaHidden);
    });
  }
  modalA11ySnapshot = null;
  if (modalBodyOverflow == null) document.body.style.removeProperty("overflow");
  else document.body.style.overflow = modalBodyOverflow;
  modalBodyOverflow = null;
}

export function openModal(html, { onClose } = {}) {
  const mask = document.createElement("div");
  mask.className = "modal-mask";
  mask.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
  document.body.appendChild(mask);

  const modal = mask.querySelector(".modal");
  modal.tabIndex = -1;
  const title = modal.querySelector("h1, h2, h3, h4, .card-title, .cd-title");
  if (title) {
    let titleId;
    do {
      titleId = `modal-title-${++modalSeq}`;
    } while (document.getElementById(titleId));
    title.id = titleId;
    modal.setAttribute("aria-labelledby", titleId);
  } else {
    modal.setAttribute("aria-label", "对话框");
  }

  const prevFocus = document.activeElement;
  let closed = false;
  const record = { mask, modal, close: null };

  if (!modalStack.length) {
    modalA11ySnapshot = new Map();
    modalBodyOverflow = document.body.style.overflow || null;
  }
  modalStack.push(record);
  syncModalA11y();

  const focusables = () =>
    modal.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');

  const focusObserver = new MutationObserver(() => {
    if (closed || modalStack[modalStack.length - 1] !== record) return;
    if (modal.contains(document.activeElement) && document.activeElement !== modal) return;
    const f = [...focusables()].filter((el) => !el.disabled && el.offsetParent !== null);
    if (f.length) f[0].focus();
  });
  focusObserver.observe(modal, { childList: true, subtree: true });

  requestAnimationFrame(() => {
    if (closed || modalStack[modalStack.length - 1] !== record) return;
    const f = [...focusables()].filter((el) => !el.disabled && el.offsetParent !== null);
    if (f.length) f[0].focus();
    else modal.focus();
  });

  function close() {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKey, true);
    focusObserver.disconnect();
    mask.remove();
    const stackIndex = modalStack.indexOf(record);
    if (stackIndex >= 0) modalStack.splice(stackIndex, 1);
    if (modalStack.length) {
      document.body.style.setProperty("overflow", "hidden");
      syncModalA11y();
    } else {
      restoreModalA11y();
    }
    if (prevFocus && typeof prevFocus.focus === "function") prevFocus.focus();
    if (onClose) onClose();
  }

  function onKey(e) {
    if (modalStack[modalStack.length - 1] !== record) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === "Tab") {
      // 焦点圈闭：Tab 循环限制在模态内
      const f = [...focusables()].filter((el) => !el.disabled && el.offsetParent !== null);
      if (!f.length) return;
      const first = f[0];
      const last = f[f.length - 1];
      if (e.shiftKey && (document.activeElement === first || !modal.contains(document.activeElement))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (document.activeElement === last || !modal.contains(document.activeElement))) {
        e.preventDefault();
        first.focus();
      }
    }
  }

  record.close = close;
  document.addEventListener("keydown", onKey, true);
  document.body.style.setProperty("overflow", "hidden");
  mask.addEventListener("click", (e) => {
    if (e.target === mask && modalStack[modalStack.length - 1] === record) close();
  });

  return { mask, modal, close };
}

/** 路由切换时关闭所有残留模态并还原背景 inert/滚动状态 */
export function closeAllModals() {
  while (modalStack.length) {
    const top = modalStack[modalStack.length - 1];
    if (top && typeof top.close === "function") top.close();
    else break;
  }
}

/** iOS 风格危险确认弹层（替代原生 confirm）。resolve(true)=确认 / false=取消 */
export function confirmDanger({ title, message = "", confirmText = "确认" }) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const m = openModal(
      `
      <div class="confirm-danger">
        <div class="cd-icon">${icon("warn")}</div>
        <div class="cd-title">${esc(title)}</div>
        ${message ? `<div class="cd-msg">${esc(message)}</div>` : ""}
        <div style="display:flex;flex-direction:column;gap:8px;margin-top:18px">
          <button class="btn btn-danger btn-block" data-cd="ok">${esc(confirmText)}</button>
          <button class="btn btn-ghost btn-block" data-cd="cancel">取消</button>
        </div>
      </div>
      `,
      { onClose: () => done(false) }
    );
    m.modal.classList.add("modal-confirm");
    m.modal.querySelector('[data-cd="ok"]').addEventListener("click", () => { done(true); m.close(); });
    m.modal.querySelector('[data-cd="cancel"]').addEventListener("click", () => m.close());
  });
}

/* ---------- canvas 重绘契约：resize + 主题切换自动重绘 ---------- */
export function observeRedraw(target, redrawFn) {
  const ro = new ResizeObserver(() => redrawFn());
  ro.observe(target);
  const onTheme = () => redrawFn();
  window.addEventListener("themechange", onTheme);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  const onMq = () => redrawFn();
  mq.addEventListener("change", onMq);
  return () => {
    ro.disconnect();
    window.removeEventListener("themechange", onTheme);
    mq.removeEventListener("change", onMq);
  };
}

/* ---------- 弹出面板（Popover：点击外部/Esc 关闭，自动翻转不超出视口） ---------- */
let activePopover = null;

export function closeAllPopovers({ restoreFocus = false } = {}) {
  if (activePopover) {
    activePopover.close({ restoreFocus });
  }
}

export function popover(anchorEl, contentElOrHtml, { placement = "bottom-end", onClose } = {}) {
  if (!anchorEl) return null;
  // 若点同一锚点则切换关闭
  if (activePopover && activePopover.anchorEl === anchorEl) {
    activePopover.close({ restoreFocus: true });
    return null;
  }
  closeAllPopovers({ restoreFocus: false });

  const el = document.createElement("div");
  el.className = "wb-popover";
  el.setAttribute("role", "dialog");
  el.tabIndex = -1;
  if (typeof contentElOrHtml === "string") {
    el.innerHTML = contentElOrHtml;
  } else if (contentElOrHtml instanceof Node) {
    el.appendChild(contentElOrHtml);
  }
  document.body.appendChild(el);
  anchorEl.setAttribute("aria-expanded", "true");

  function position() {
    if (!anchorEl.isConnected || !el.isConnected) return;
    const ar = anchorEl.getBoundingClientRect();
    const pr = el.getBoundingClientRect();
    const gap = 6;
    const pad = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    const wantTop = placement.startsWith("top");
    const wantEnd = placement.endsWith("end");

    let top = wantTop ? ar.top - pr.height - gap : ar.bottom + gap;
    if (!wantTop && top + pr.height > vh - pad && ar.top - pr.height - gap >= pad) {
      top = ar.top - pr.height - gap;
    } else if (wantTop && top < pad && ar.bottom + pr.height + gap <= vh - pad) {
      top = ar.bottom + gap;
    }
    top = Math.min(Math.max(pad, top), Math.max(pad, vh - pr.height - pad));

    let left = wantEnd ? ar.right - pr.width : ar.left;
    left = Math.min(Math.max(pad, left), Math.max(pad, vw - pr.width - pad));

    el.style.top = `${Math.round(top)}px`;
    el.style.left = `${Math.round(left)}px`;
  }

  position();

  let closed = false;
  function close({ restoreFocus = false } = {}) {
    if (closed) return;
    closed = true;
    document.removeEventListener("pointerdown", onDocPointer, true);
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", position);
    window.removeEventListener("scroll", position, true);
    el.remove();
    anchorEl.setAttribute("aria-expanded", "false");
    if (activePopover && activePopover.el === el) activePopover = null;
    if (restoreFocus && typeof anchorEl.focus === "function" && anchorEl.isConnected) {
      anchorEl.focus();
    }
    if (typeof onClose === "function") onClose();
  }

  function onDocPointer(e) {
    if (el.contains(e.target) || anchorEl.contains(e.target)) return;
    close({ restoreFocus: false });
  }

  function onKey(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close({ restoreFocus: true });
    }
  }

  document.addEventListener("pointerdown", onDocPointer, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", position);
  window.addEventListener("scroll", position, true);

  const api = { el, anchorEl, close, reposition: position };
  activePopover = api;
  return api;
}

/* ---------- 分段切换组件（工具条 Tab / 视图切换，支持键盘方向键） ---------- */
export function segmented(items, activeValue, onChange) {
  const wrap = document.createElement("div");
  wrap.className = "seg";
  wrap.setAttribute("role", "tablist");

  const buttons = (items || []).map((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("role", "tab");
    btn.dataset.segVal = item.value;
    if (item.title) btn.title = item.title;
    const isAct = item.value === activeValue;
    btn.classList.toggle("active", isAct);
    btn.setAttribute("aria-selected", isAct ? "true" : "false");
    btn.tabIndex = isAct ? 0 : -1;
    btn.innerHTML = `${item.iconName ? icon(item.iconName) : ""}<span>${esc(item.label)}</span>`;
    wrap.appendChild(btn);
    return btn;
  });

  function select(value, { fire = true, focus = false } = {}) {
    buttons.forEach((b) => {
      const match = b.dataset.segVal === value;
      b.classList.toggle("active", match);
      b.setAttribute("aria-selected", match ? "true" : "false");
      b.tabIndex = match ? 0 : -1;
      if (match && focus) b.focus();
    });
    if (fire && typeof onChange === "function") onChange(value);
  }

  wrap.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-seg-val]");
    if (!btn || btn.classList.contains("active")) return;
    select(btn.dataset.segVal, { fire: true, focus: false });
  });

  wrap.addEventListener("keydown", (e) => {
    const idx = buttons.findIndex((b) => b === document.activeElement);
    if (idx < 0) return;
    let next = -1;
    if (e.key === "ArrowRight") next = (idx + 1) % buttons.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + buttons.length) % buttons.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = buttons.length - 1;
    if (next >= 0 && next !== idx) {
      e.preventDefault();
      select(buttons[next].dataset.segVal, { fire: true, focus: true });
    }
  });

  wrap.setValue = (val) => select(val, { fire: false, focus: false });
  return wrap;
}
