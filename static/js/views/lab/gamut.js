/* 色彩实验室 ①：色域与 ICC 深度检验（CIE xy / u'v' 等比色度图 + 可弹出 3D 非凸 SMGBD 视口 + ICC 结构校验） */

import { apiGet, apiPost, apiUploadICC, fileToArrayBuffer } from "../../api.js";
import { drawChromaticityChart } from "../../charts.js";
import {
  bindDisclosures,
  disclosure,
  esc,
  fetchSpectrum,
  observeRedraw,
  popover,
  segmented,
  toast,
} from "../../components.js";
import { createDockableWidget } from "../../float-widget.js";
import { createGamutView } from "../../gamut-view.js";
import { openProcessIccInspectModal } from "../../icc-inspector.js";
import { icon } from "../../icons.js";
import {
  getActiveProcess,
  refreshProcesses,
  setActiveProcess,
  setSelection,
  state,
  subscribe,
} from "../../state.js";
import { workspaceCache } from "../../workspace-cache.js";

const CIE_REF_META = [
  { id: "srgb", label: "sRGB", color: "#0055d4" },
  { id: "dci-p3", label: "Display P3", color: "#15803d" },
  { id: "adobe-rgb", label: "Adobe RGB", color: "#a16207" },
  { id: "rec2020", label: "Rec.2020", color: "#c2410c" },
];

const CARD_H_STORAGE_KEY = "cw.lab.gamutCardH";

function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v));
}

function getSavedCardHeight() {
  try {
    const raw = localStorage.getItem(CARD_H_STORAGE_KEY);
    if (!raw) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 420 && n <= 980 ? Math.round(n) : null;
  } catch (_) {
    return null;
  }
}

function fullCieBounds(isUv) {
  return isUv ? { xMin: 0, xMax: 0.7, yMin: 0, yMax: 0.7 } : { xMin: 0, xMax: 0.8, yMin: 0, yMax: 0.9 };
}

function computeGamutFocusView(gamutData, isUv) {
  const full = fullCieBounds(isUv);
  const pts = isUv ? gamutData?.uv_points : gamutData?.xy_points;
  const hull = isUv ? gamutData?.uv_hull : gamutData?.hull;
  const wpD65 = isUv ? [0.1978, 0.4683] : [0.3127, 0.329];
  const wpD50 = isUv ? [0.2092, 0.4881] : [0.3457, 0.3585];
  const coords = [wpD65, wpD50];

  if (Array.isArray(pts) && Array.isArray(hull) && hull.length >= 3) {
    hull.forEach((idx) => {
      if (pts[idx]) coords.push(pts[idx]);
    });
  } else if (Array.isArray(pts) && pts.length) {
    for (let i = 0; i < pts.length; i += Math.max(1, Math.floor(pts.length / 200))) {
      coords.push(pts[i]);
    }
  } else {
    return null;
  }

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const [cx, cy] of coords) {
    if (!Number.isFinite(cx) || !Number.isFinite(cy)) continue;
    minX = Math.min(minX, cx);
    maxX = Math.max(maxX, cx);
    minY = Math.min(minY, cy);
    maxY = Math.max(maxY, cy);
  }
  if (!Number.isFinite(minX)) return null;

  const spanX = Math.max(0.18, maxX - minX);
  const spanY = Math.max(0.18, maxY - minY);
  const padX = Math.max(0.045, spanX * 0.22);
  const padY = Math.max(0.045, spanY * 0.22);
  const midX = (minX + maxX) / 2;
  const midY = (minY + maxY) / 2;
  const targetRatio = full.xMax / full.yMax;
  let w = Math.min(full.xMax, Math.max(0.28, spanX + padX * 2));
  let h = Math.min(full.yMax, Math.max(0.28, spanY + padY * 2));
  if (w / h < targetRatio) w = Math.min(full.xMax, h * targetRatio);
  else h = Math.min(full.yMax, w / targetRatio);

  const xMin = clamp(midX - w / 2, 0, full.xMax - w);
  const yMin = clamp(midY - h / 2, 0, full.yMax - h);
  return { xMin, xMax: xMin + w, yMin, yMax: yMin + h };
}

function zoomCieView(curView, isUv, factor, anchor = null) {
  const full = fullCieBounds(isUv);
  const base = curView || full;
  const curW = base.xMax - base.xMin;
  const curH = base.yMax - base.yMin;
  const nextW = clamp(curW * factor, 0.12, full.xMax);
  const nextH = clamp(curH * factor, 0.12, full.yMax);
  if (nextW >= full.xMax * 0.96 && nextH >= full.yMax * 0.96) return null;

  const ax = anchor ? clamp(anchor[0], base.xMin, base.xMax) : (base.xMin + base.xMax) / 2;
  const ay = anchor ? clamp(anchor[1], base.yMin, base.yMax) : (base.yMin + base.yMax) / 2;
  const rx = (ax - base.xMin) / Math.max(1e-6, curW);
  const ry = (ay - base.yMin) / Math.max(1e-6, curH);

  const xMin = clamp(ax - rx * nextW, 0, full.xMax - nextW);
  const yMin = clamp(ay - ry * nextH, 0, full.yMax - nextH);
  return { xMin, xMax: xMin + nextW, yMin, yMax: yMin + nextH };
}

export async function renderLabGamutView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const labCache = workspaceCache.lab;
  if (!Array.isArray(labCache.cieRefs)) {
    labCache.cieRefs = CIE_REF_META.map((r) => r.id);
  }
  if (!["split", "2d", "3d"].includes(labCache.gamutLayout)) {
    labCache.gamutLayout = "split";
  }

  let selectedProcId = null;
  let activeWidget = null;
  let activeGridEl = null;
  let activeRedrawBoth = null;
  const cleanups = [];
  function runCleanups() {
    activeWidget = null;
    activeGridEl = null;
    activeRedrawBoth = null;
    while (cleanups.length) {
      try { cleanups.pop()(); } catch (_) {}
    }
  }

  function applyLayoutMode(nextLayout, { syncToolbar = false } = {}) {
    labCache.gamutLayout = ["split", "2d", "3d"].includes(nextLayout) ? nextLayout : "split";
    if (labCache.gamutLayout === "3d" && activeWidget && activeWidget.getMode() !== "docked") {
      activeWidget.setDocked();
    }
    if (activeGridEl) {
      activeGridEl.classList.toggle("is-focus-2d", labCache.gamutLayout === "2d");
      activeGridEl.classList.toggle("is-focus-3d", labCache.gamutLayout === "3d");
    }
    const expBtn = stage.querySelector("#lab-cie-expand");
    if (expBtn) {
      const expanded = labCache.gamutLayout === "2d";
      expBtn.innerHTML = icon(expanded ? "restore" : "maximize");
      expBtn.title = expanded ? "恢复并排对比" : "全宽专注 2D 色度图";
      expBtn.setAttribute("aria-label", expBtn.title);
      expBtn.classList.toggle("active", expanded);
    }
    if (syncToolbar) renderToolbar();
    if (activeRedrawBoth) requestAnimationFrame(() => activeRedrawBoth());
  }

  function publishProcessSelection(p) {
    if (!p) return;
    const meta = p.icc_meta || {};
    const wp = Array.isArray(meta.media_white_point)
      ? `[${meta.media_white_point.map((v) => Number(v).toFixed(4)).join(", ")}]`
      : meta.white_point || "D50 PCS";
    setSelection({
      title: p.name,
      rows: [
        ["设备空间", meta.device_space || "—"],
        ["通道数", meta.channels != null ? String(meta.channels) : "—"],
        ["ICC 版本", meta.version || "—"],
        ["媒体白点", String(wp)],
        ["承印纸张", p.paper || "未填写"],
        ["测量条件", p.measurement_condition || "未登记"],
        ["状态", p.is_archived ? "已归档" : "可用"],
        ["SHA-256 指纹", p.icc_sha256 || "—"],
      ],
    });
  }

  function renderToolbar() {
    if (!toolbar) return;
    const proc = getActiveProcess();
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="lab-gm-slot"></span></div>
      <div class="wb-toolbar-center"><span id="lab-layout-slot"></span></div>
      <div class="wb-toolbar-end">
        ${
          proc
            ? `<button class="btn btn-sm" id="lab-inspect-icc" type="button">${icon("search")}<span>ICC 标签与结构校验</span></button>`
            : ""
        }
      </div>
    `;
    const segMode = segmented(
      [
        { value: "xy", label: "CIE 1931 xy" },
        { value: "uv", label: "CIE 1976 u'v'" },
      ],
      labCache.gamutMode,
      (nextMode) => {
        if (nextMode === labCache.gamutMode) return;
        labCache.gamutMode = nextMode;
        labCache.cieView = null;
        renderStage();
      }
    );
    const segLayout = segmented(
      [
        { value: "split", label: "并排对比" },
        { value: "2d", label: "2D 放大" },
        { value: "3d", label: "3D 放大" },
      ],
      labCache.gamutLayout,
      (nextLayout) => {
        if (nextLayout === labCache.gamutLayout) return;
        applyLayoutMode(nextLayout);
      }
    );
    toolbar.querySelector("#lab-gm-slot").replaceWith(segMode);
    toolbar.querySelector("#lab-layout-slot").replaceWith(segLayout);
    toolbar.querySelector("#lab-inspect-icc")?.addEventListener("click", () => {
      if (proc) openProcessIccInspectModal(proc);
    });
  }

  function renderLeft() {
    const importHtml = `
      <div class="field"><label for="icc-name">实验工艺名称</label><input class="input" id="icc-name" placeholder="如 ISO Coated v2 铜版纸"></div>
      <div class="grid-2">
        <div class="field"><label for="icc-paper">纸张</label><input class="input" id="icc-paper" placeholder="铜版纸"></div>
        <div class="field">
          <label for="icc-cond">测量条件</label>
          <select class="input" id="icc-cond">
            <option value="M1">M1 (D50)</option>
            <option value="M0">M0</option>
            <option value="M2">M2 (除UV)</option>
            <option value="">未登记</option>
          </select>
        </div>
      </div>
      <div class="dropzone" id="icc-drop">
        <div style="font-size:12px;font-weight:500">拖入或点击选择 .icc / .icm 文件</div>
        <input type="file" id="icc-file" accept=".icc,.icm" hidden>
      </div>
    `;
    leftPanel.innerHTML = disclosure("导入印刷 / 显示 ICC", importHtml, true, "lab.gamut.import");
    bindDisclosures(leftPanel);

    if (leftActions) {
      leftActions.hidden = false;
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="icc-pick-btn" type="button">
          ${icon("upload")}<span>导入实验 ICC</span>
        </button>
      `;
    }

    const drop = leftPanel.querySelector("#icc-drop");
    const finp = leftPanel.querySelector("#icc-file");
    const doUpload = async (file) => {
      try {
        const bytes = await fileToArrayBuffer(file);
        const name = leftPanel.querySelector("#icc-name").value.trim() || file.name.replace(/\.(icc|icm)$/i, "");
        const paper = leftPanel.querySelector("#icc-paper").value.trim();
        const mc = leftPanel.querySelector("#icc-cond").value;
        const created = await apiUploadICC(bytes, { name, paper, measurement_condition: mc, filename: file.name });
        toast(`已导入工艺「${created.name}」`, "ok");
        await refreshProcesses();
        await setActiveProcess(created.id);
        renderToolbar();
        renderStage();
      } catch (e) {
        toast(e.message || "ICC 上传失败", "err");
      }
    };
    drop.addEventListener("click", () => finp.click());
    leftActions?.querySelector("#icc-pick-btn")?.addEventListener("click", () => finp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      if (e.dataTransfer?.files?.[0]) doUpload(e.dataTransfer.files[0]);
    });
    finp.addEventListener("change", () => { if (finp.files?.[0]) doUpload(finp.files[0]); });
  }

  async function renderStage() {
    runCleanups();
    const proc = getActiveProcess();

    let gamutData = null;
    if (proc) {
      if (!labCache.gamutCache.has(proc.id)) {
        try {
          const g = await apiGet(`/api/processes/${encodeURIComponent(proc.id)}/gamut?levels=7`, { signal: ctx.signal });
          labCache.gamutCache.set(proc.id, g);
        } catch (_) {}
      }
      gamutData = labCache.gamutCache.get(proc.id) || null;
      if (!labCache.spectrumCache) {
        try { labCache.spectrumCache = await fetchSpectrum(); } catch (_) {}
      }
    }
    if (!ctx.isActive()) return;

    const isUv = labCache.gamutMode === "uv";
    const cov = isUv ? gamutData?.coverages_uv : gamutData?.coverages;
    const savedH = getSavedCardHeight();
    const layoutClass =
      labCache.gamutLayout === "2d"
        ? "is-focus-2d"
        : labCache.gamutLayout === "3d"
        ? "is-focus-3d"
        : "";

    const refLegendHtml = CIE_REF_META.map((r) => {
      const on = labCache.cieRefs.includes(r.id);
      const pct = cov && cov[r.id] != null ? `${(cov[r.id] * 100).toFixed(1)}%` : "";
      const barW = cov && cov[r.id] != null ? Math.min(100, Math.max(0, cov[r.id] * 100)).toFixed(1) : "0";
      return `
        <button class="cie-ref-pill ${on ? "" : "is-off"}" type="button" data-cie-ref="${r.id}"
          aria-pressed="${on ? "true" : "false"}" title="点击显示 / 隐藏 ${r.label} 参考色域">
          <span class="cie-ref-head">
            <i class="cie-ref-dash" style="--ref-col:${r.color}" aria-hidden="true"></i>
            <span class="cie-ref-name">${r.label}</span>
            ${pct ? `<span class="cie-ref-pct mono">${pct}</span>` : ""}
          </span>
          ${pct ? `<span class="cie-ref-bar" aria-hidden="true"><i style="width:${barW}%;background:${r.color}"></i></span>` : ""}
        </button>`;
    }).join("");

    const procTableHtml = `
      <div class="table-wrap">
        <table class="tbl">
          <thead><tr><th>工艺名称</th><th>空间</th><th>版本 / 纸张</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            ${
              state.processes.length
                ? state.processes
                    .map(
                      (p) => `
                  <tr class="clickable ${p.id === proc?.id ? "is-best" : ""} ${selectedProcId === p.id ? "is-selected" : ""}" data-proc-row="${esc(p.id)}">
                    <td><strong>${esc(p.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--label-3)">${esc(p.icc_sha256)}</div></td>
                    <td><span class="proc-chip">${esc(p.icc_meta?.device_space)}</span></td>
                    <td>v${esc(p.icc_meta?.version || "—")} · ${esc(p.paper || "未填纸张")} ${p.measurement_condition ? `· ${esc(p.measurement_condition)}` : ""}</td>
                    <td>${p.is_archived ? '<span class="badge badge-muted">已归档</span>' : '<span class="badge badge-green">活跃</span>'}</td>
                    <td>
                      <div class="row" style="gap:4px">
                        ${!p.is_archived ? `<button class="btn btn-sm" data-sel-proc="${esc(p.id)}" type="button">设为当前</button>` : ""}
                        <button class="icon-btn icon-btn-sm" data-proc-menu="${esc(p.id)}" type="button" title="更多操作" aria-label="更多操作" aria-expanded="false">${icon("more")}</button>
                      </div>
                    </td>
                  </tr>
                `
                    )
                    .join("")
                : `<tr><td colspan="5" style="color:var(--label-2)">尚未导入任何 ICC 文件。</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;

    stage.innerHTML = `
      <div class="lab-gamut-shell">
        <div class="grid-2 lab-gamut-grid ${layoutClass}" id="lab-gamut-grid"${savedH ? ` style="--lab-gamut-card-h:${savedH}px"` : ""}>
          <div class="card lab-cie-card">
            <div class="card-head lab-cie-head">
              <div class="lab-cie-title-group">
                <div class="card-title">${icon("chart")}色度图（${isUv ? "CIE 1976 u'v'" : "CIE 1931 xy"}）</div>
                <div class="card-sub">
                  ${
                    gamutData
                      ? `非凸体积 <strong>${Math.round(gamutData.volume_lab_nonconvex || gamutData.volume || 0).toLocaleString()} Lab³</strong>${
                          gamutData.convex_overestimate_ratio
                            ? ` · <span class="nowrap">凸包高估 +${(gamutData.convex_overestimate_ratio * 100).toFixed(1)}%</span>`
                            : ""
                        }`
                      : "请选择或导入工艺 ICC"
                  }
                </div>
              </div>
              <div class="lab-cie-actions">
                ${
                  gamutData
                    ? `<button class="btn btn-sm ${labCache.cieView ? "active" : ""}" id="lab-cie-focus" type="button" title="放大聚焦工艺色域外包络与白点细节">聚焦色域</button>`
                    : ""
                }
                <div class="cie-zoom-group" role="group" aria-label="色度图缩放控制">
                  <button class="icon-btn icon-btn-sm" id="lab-cie-zin" type="button" title="放大色度图（或 Ctrl+滚轮）" aria-label="放大色度图">+</button>
                  <button class="icon-btn icon-btn-sm" id="lab-cie-zout" type="button" title="缩小色度图" aria-label="缩小色度图">−</button>
                  <button class="icon-btn icon-btn-sm" id="lab-cie-reset" type="button" title="复位至 1:1 全图（或双击画布）" aria-label="复位至全图">${icon("refresh")}</button>
                </div>
                <button class="icon-btn icon-btn-sm ${labCache.gamutLayout === "2d" ? "active" : ""}" id="lab-cie-expand" type="button"
                  title="${labCache.gamutLayout === "2d" ? "恢复并排对比" : "全宽专注 2D 色度图"}"
                  aria-label="${labCache.gamutLayout === "2d" ? "恢复并排对比" : "全宽专注 2D 色度图"}">
                  ${icon(labCache.gamutLayout === "2d" ? "restore" : "maximize")}
                </button>
              </div>
            </div>
            <div class="lab-cie-body">
              <div class="chart-stage-rel lab-cie-stage" id="lab-cie-stage">
                <canvas id="lab-cie-canvas" class="lab-cie-canvas"></canvas>
                <div class="cie-cross-x" id="lab-cie-cx" hidden></div>
                <div class="cie-cross-y" id="lab-cie-cy" hidden></div>
                <div class="cie-snap-dot" id="lab-cie-dot" hidden></div>
                <div class="chart-hover-tip" id="lab-cie-tip" hidden></div>
              </div>
              <aside class="lab-cie-aside" aria-label="参考色域图例与读数">
                <div class="cie-aside-sec-title">参考色域与覆盖率</div>
                <div class="cie-ref-list" role="group" aria-label="切换参考色域图层">${refLegendHtml}</div>
                <div class="cie-meta-legend">
                  <span class="cie-meta-item"><i class="cie-swatch-proc" aria-hidden="true"></i><span>工艺色域</span></span>
                  <span class="cie-meta-item"><i class="cie-swatch-d65" aria-hidden="true"></i><span>D65<span class="cie-wp-coord">${isUv ? " (0.1978, 0.4683)" : " (0.3127, 0.3290)"}</span></span></span>
                  <span class="cie-meta-item"><i class="cie-swatch-d50" aria-hidden="true"></i><span>D50<span class="cie-wp-coord">${isUv ? " (0.2092, 0.4881)" : " (0.3457, 0.3585)"}</span></span></span>
                </div>
                <div class="cie-readout-box">
                  <div class="cie-aside-sec-title">实时色度读数</div>
                  <div class="cie-readout-val mono" id="lab-cie-readout">移至色度图内读取实时坐标与波长</div>
                </div>
              </aside>
            </div>
          </div>

          <div id="lab-3d-dock-host"></div>
        </div>
        <div class="chart-resizer-y" id="lab-gamut-resizer" title="拖拽调整色度图与 3D 色域高度（双击恢复自适应视口高度）"></div>
      </div>

      ${disclosure(`已注册工艺 ICC 元数据与校验（${state.processes.length}）`, procTableHtml, false, "lab.gamut.list")}
    `;

    bindDisclosures(stage);

    const gridEl = stage.querySelector("#lab-gamut-grid");
    activeGridEl = gridEl;

    const c2d = stage.querySelector("#lab-cie-canvas");
    const c2dTip = stage.querySelector("#lab-cie-tip");
    const crossX = stage.querySelector("#lab-cie-cx");
    const crossY = stage.querySelector("#lab-cie-cy");
    const snapDot = stage.querySelector("#lab-cie-dot");
    const readoutEl = stage.querySelector("#lab-cie-readout");
    const focusBtn = stage.querySelector("#lab-cie-focus");

    let cieApi = null;
    let draw2d = () => {};
    let gView = null;

    const DEFAULT_READOUT = "移至色度图内读取实时坐标与波长";

    function syncZoomUI() {
      const zoomed = Boolean(labCache.cieView);
      if (focusBtn) {
        focusBtn.classList.toggle("active", zoomed);
        const nextLabel = zoomed ? "返回全图" : "聚焦色域";
        if (focusBtn.textContent !== nextLabel) focusBtn.textContent = nextLabel;
      }
      if (c2d) {
        c2d.classList.toggle("is-zoomed", zoomed);
      }
    }

    function hideCrosshair() {
      if (c2dTip) c2dTip.hidden = true;
      if (crossX) crossX.hidden = true;
      if (crossY) crossY.hidden = true;
      if (snapDot) snapDot.hidden = true;
      if (readoutEl && readoutEl.textContent !== DEFAULT_READOUT) {
        readoutEl.textContent = DEFAULT_READOUT;
      }
    }

    if (c2d && labCache.spectrumCache) {
      draw2d = () => {
        cieApi = drawChromaticityChart(c2d, gamutData, labCache.spectrumCache, {
          mode: labCache.gamutMode,
          refs: labCache.cieRefs,
          showLegend: "none",
          view: labCache.cieView,
        });
        syncZoomUI();
      };
      draw2d();
      cleanups.push(observeRedraw(c2d, draw2d));

      // 参考色域图层显隐切换
      stage.querySelectorAll("button[data-cie-ref]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const id = btn.dataset.cieRef;
          const idx = labCache.cieRefs.indexOf(id);
          if (idx >= 0) labCache.cieRefs.splice(idx, 1);
          else labCache.cieRefs.push(id);
          const on = labCache.cieRefs.includes(id);
          btn.setAttribute("aria-pressed", String(on));
          btn.classList.toggle("is-off", !on);
          draw2d();
        });
      });

      // 2D 缩放 / 聚焦 / 复位 / 展开按钮
      focusBtn?.addEventListener("click", () => {
        if (labCache.cieView) {
          labCache.cieView = null;
        } else {
          labCache.cieView = computeGamutFocusView(gamutData, isUv);
        }
        hideCrosshair();
        draw2d();
      });
      stage.querySelector("#lab-cie-zin")?.addEventListener("click", () => {
        labCache.cieView = zoomCieView(labCache.cieView, isUv, 0.72);
        hideCrosshair();
        draw2d();
      });
      stage.querySelector("#lab-cie-zout")?.addEventListener("click", () => {
        labCache.cieView = zoomCieView(labCache.cieView, isUv, 1.38);
        hideCrosshair();
        draw2d();
      });
      stage.querySelector("#lab-cie-reset")?.addEventListener("click", () => {
        labCache.cieView = null;
        hideCrosshair();
        draw2d();
      });
      stage.querySelector("#lab-cie-expand")?.addEventListener("click", () => {
        applyLayoutMode(labCache.gamutLayout === "2d" ? "split" : "2d", { syncToolbar: true });
      });

      // Ctrl + 滚轮缩放（不劫持页面正常滚轮）；放大态支持拖拽平移与双击复位
      c2d.addEventListener(
        "wheel",
        (e) => {
          if (!e.ctrlKey || !cieApi) return;
          e.preventDefault();
          const rect = c2d.getBoundingClientRect();
          const anchor = cieApi.fromScreen(e.clientX - rect.left, e.clientY - rect.top);
          labCache.cieView = zoomCieView(labCache.cieView, isUv, e.deltaY > 0 ? 1.18 : 0.84, anchor);
          hideCrosshair();
          draw2d();
        },
        { passive: false }
      );
      c2d.addEventListener("dblclick", () => {
        if (labCache.cieView) {
          labCache.cieView = null;
        } else if (gamutData) {
          labCache.cieView = computeGamutFocusView(gamutData, isUv);
        }
        hideCrosshair();
        draw2d();
      });

      let panStart = null;
      c2d.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || !labCache.cieView || !cieApi) return;
        e.preventDefault();
        c2d.setPointerCapture(e.pointerId);
        c2d.classList.add("is-panning");
        panStart = {
          clientX: e.clientX,
          clientY: e.clientY,
          view: { ...labCache.cieView },
          scale: cieApi.scale,
        };
        hideCrosshair();
      });
      c2d.addEventListener("pointerup", (e) => {
        if (!panStart) return;
        panStart = null;
        c2d.classList.remove("is-panning");
        try { c2d.releasePointerCapture(e.pointerId); } catch (_) {}
      });
      c2d.addEventListener("pointercancel", () => {
        panStart = null;
        c2d.classList.remove("is-panning");
      });

      c2d.addEventListener("pointermove", (e) => {
        if (!cieApi) return;
        if (panStart) {
          const full = fullCieBounds(isUv);
          const dx = (e.clientX - panStart.clientX) / Math.max(1, panStart.scale);
          const dy = (e.clientY - panStart.clientY) / Math.max(1, panStart.scale);
          const w = panStart.view.xMax - panStart.view.xMin;
          const h = panStart.view.yMax - panStart.view.yMin;
          const nx = clamp(panStart.view.xMin - dx, 0, full.xMax - w);
          const ny = clamp(panStart.view.yMin + dy, 0, full.yMax - h);
          labCache.cieView = { xMin: nx, xMax: nx + w, yMin: ny, yMax: ny + h };
          draw2d();
          return;
        }
        const rect = c2d.getBoundingClientRect();
        const px = e.clientX - rect.left;
        const py = e.clientY - rect.top;
        const coord = cieApi.fromScreen(px, py);
        const hit = cieApi.hitTest(px, py, 10);
        if (!coord && !hit) {
          hideCrosshair();
          return;
        }

        const pr = cieApi.plotRect;
        const gx = hit ? hit.sx : px;
        const gy = hit ? hit.sy : py;
        if (crossX && crossY && pr) {
          crossX.hidden = false;
          crossY.hidden = false;
          crossX.style.left = `${pr.left}px`;
          crossX.style.width = `${pr.width}px`;
          crossX.style.top = `${gy}px`;
          crossY.style.top = `${pr.top}px`;
          crossY.style.height = `${pr.height}px`;
          crossY.style.left = `${gx}px`;
        }
        if (snapDot) {
          if (hit) {
            snapDot.hidden = false;
            snapDot.style.left = `${hit.sx}px`;
            snapDot.style.top = `${hit.sy}px`;
          } else {
            snapDot.hidden = true;
          }
        }

        const cxVal = hit ? hit.cx : coord[0];
        const cyVal = hit ? hit.cy : coord[1];
        const coordLabel = isUv
          ? `u' ${cxVal.toFixed(4)} · v' ${cyVal.toFixed(4)}`
          : `x ${cxVal.toFixed(4)} · y ${cyVal.toFixed(4)}`;

        const tipHtml =
          hit?.kind === "spectrum"
            ? `<b>${hit.wl} nm</b> · ${coordLabel}`
            : hit?.lab
            ? `<b>Lab [${hit.lab.map((v) => Number(v).toFixed(1)).join(", ")}]</b> · ${coordLabel}`
            : coordLabel;

        if (c2dTip) {
          c2dTip.innerHTML = tipHtml;
          c2dTip.hidden = false;
          const tw = c2dTip.offsetWidth || 160;
          const th = c2dTip.offsetHeight || 24;
          let tx = px + 14;
          if (tx + tw > rect.width - 6) tx = px - tw - 14;
          let ty = py - th - 10;
          if (ty < 6) ty = py + 14;
          c2dTip.style.left = `${Math.min(Math.max(6, tx), Math.max(6, rect.width - tw - 6))}px`;
          c2dTip.style.top = `${Math.min(Math.max(6, ty), Math.max(6, rect.height - th - 6))}px`;
        }
        if (readoutEl) {
          readoutEl.innerHTML = tipHtml;
        }
      });
      c2d.addEventListener("pointerleave", hideCrosshair);
    }

    // 3D 非凸 SMGBD 视口：默认停靠，弹出后严格受限于主区并可八向缩放，左侧色度图自动铺满整行
    const dockHost = stage.querySelector("#lab-3d-dock-host");
    if (dockHost) {
      const body3d = document.createElement("div");
      body3d.className = "lab-3d-body";
      if (gamutData && proc) {
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: `3D 非凸色域体（SMGBD）· ${proc.name}`,
          dockHost,
          bodyEl: body3d,
          defaultWidth: 660,
          defaultHeight: 560,
          onResize: () => gView && gView.redraw && gView.redraw(),
          onModeChange: (nextMode) => {
            if (nextMode !== "docked" && labCache.gamutLayout === "3d") {
              applyLayoutMode("split", { syncToolbar: true });
            } else {
              requestAnimationFrame(() => draw2d());
            }
          },
        });
        activeWidget = widget;
        if (widget) cleanups.push(() => widget.destroy());
        gView = createGamutView(body3d, {
          getData: async (intent = "relative") => {
            const safeIntent = intent === "absolute" ? "absolute" : "relative";
            if (safeIntent === "relative" && gamutData) return gamutData;
            return apiGet(`/api/processes/${encodeURIComponent(proc.id)}/gamut?levels=7&intent=${encodeURIComponent(safeIntent)}`);
          },
          levels: 7,
          intents: true,
          initialMode: "3d",
          hide2dToggle: true,
        });
        if (gView?.destroy) cleanups.push(() => gView.destroy());
      } else {
        body3d.innerHTML = `<div class="empty"><div class="empty-desc">导入 ICC 后展示 3D 非凸色域网格</div></div>`;
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: "3D 非凸色域体（SMGBD）",
          dockHost,
          bodyEl: body3d,
          defaultWidth: 580,
          defaultHeight: 480,
        });
        activeWidget = widget;
        if (widget) cleanups.push(() => widget.destroy());
      }
    }

    activeRedrawBoth = () => {
      draw2d();
      if (gView && gView.redraw) gView.redraw();
    };

    // 底部纵向调高拖条（可把 2D/3D 卡片整体拉高至 960px，双击恢复视口自适应高度）
    const resizer = stage.querySelector("#lab-gamut-resizer");
    if (resizer && gridEl) {
      resizer.addEventListener("dblclick", () => {
        gridEl.style.removeProperty("--lab-gamut-card-h");
        try { localStorage.removeItem(CARD_H_STORAGE_KEY); } catch (_) {}
        requestAnimationFrame(() => activeRedrawBoth && activeRedrawBoth());
      });
      resizer.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        resizer.setPointerCapture(e.pointerId);
        const startY = e.clientY;
        const firstCard = gridEl.querySelector(".lab-cie-card:not([hidden]), #lab-3d-dock-host > .dock-widget");
        const startH = firstCard ? firstCard.getBoundingClientRect().height : 560;
        let curH = Math.round(startH);
        const onMove = (ev) => {
          curH = clamp(Math.round(startH + (ev.clientY - startY)), 420, 960);
          gridEl.style.setProperty("--lab-gamut-card-h", `${curH}px`);
          if (activeRedrawBoth) activeRedrawBoth();
        };
        const onUp = () => {
          resizer.removeEventListener("pointermove", onMove);
          resizer.removeEventListener("pointerup", onUp);
          resizer.removeEventListener("pointercancel", onUp);
          try { localStorage.setItem(CARD_H_STORAGE_KEY, String(curH)); } catch (_) {}
          if (activeRedrawBoth) activeRedrawBoth();
        };
        resizer.addEventListener("pointermove", onMove);
        resizer.addEventListener("pointerup", onUp);
        resizer.addEventListener("pointercancel", onUp);
      });
    }

    stage.querySelectorAll("tr[data-proc-row]").forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        const pid = row.dataset.procRow;
        const p = state.processes.find((x) => x.id === pid);
        if (!p) return;
        selectedProcId = pid;
        stage.querySelectorAll("tr[data-proc-row]").forEach((tr) =>
          tr.classList.toggle("is-selected", tr.dataset.procRow === pid)
        );
        publishProcessSelection(p);
      });
    });

    stage.querySelectorAll("[data-sel-proc]").forEach((b) => {
      b.addEventListener("click", async () => {
        await setActiveProcess(b.dataset.selProc);
        renderToolbar();
        renderStage();
      });
    });

    stage.querySelectorAll("[data-proc-menu]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.procMenu;
        const p = state.processes.find((x) => x.id === pid);
        if (!p) return;
        const isArch = Boolean(p.is_archived);
        const menu = document.createElement("div");
        menu.style.display = "flex";
        menu.style.flexDirection = "column";
        menu.style.gap = "4px";
        menu.innerHTML = `
          <button class="popover-menu-btn" type="button" data-pm-act="inspect">
            ${icon("search")}<span>ICC 标签与结构校验</span>
          </button>
          <button class="popover-menu-btn ${isArch ? "" : "danger"}" type="button" data-pm-act="archive">
            ${icon(isArch ? "refresh" : "trash")}<span>${isArch ? "恢复" : "归档"}</span>
          </button>
        `;
        const pop = popover(btn, menu, { placement: "bottom-end" });
        if (!pop) return;
        menu.querySelector('[data-pm-act="inspect"]')?.addEventListener("click", () => {
          pop.close({ restoreFocus: false });
          openProcessIccInspectModal(p);
        });
        menu.querySelector('[data-pm-act="archive"]')?.addEventListener("click", async () => {
          pop.close({ restoreFocus: false });
          try {
            await apiPost(`/api/processes/${encodeURIComponent(pid)}/${isArch ? "restore" : "archive"}`, {});
            await refreshProcesses();
            toast(isArch ? "已恢复工艺" : "已归档工艺", "ok");
            renderToolbar();
            renderStage();
          } catch (e) {
            toast(e.message || "操作失败", "err");
          }
        });
      });
    });
  }

  renderToolbar();
  renderLeft();
  await renderStage();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process") {
      labCache.cieView = null;
      renderToolbar();
      renderStage();
    }
  });
  return () => { unsub(); runCleanups(); };
}
