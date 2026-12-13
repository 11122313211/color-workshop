/* 工作区 ②：分色与 K-流形（双模式工具条：单色求解 / 专色批量核验 · TAC/GCR · 交互式 K-流形） */

import { apiGet, apiPost, apiPostRaw } from "../api.js";
import { drawKManifoldChart } from "../charts.js";
import {
  bindDisclosures,
  disclosure,
  emptyState,
  esc,
  labToCss,
  observeRedraw,
  segmented,
  statusBadge,
  toast,
} from "../components.js";
import { icon } from "../icons.js";
import { navigate } from "../router.js";
import { getActiveProcess, setSelection, subscribe, updateProbeLab } from "../state.js";

const PRESETS = [
  { label: "中性灰 L50", lab: [50.0, 0.0, 0.0] },
  { label: "暖肤色", lab: [68.0, 14.0, 18.0] },
  { label: "深暖褐", lab: [38.0, 12.0, 15.0] },
  { label: "品牌红", lab: [48.0, 56.0, 34.0] },
  { label: "森林绿", lab: [45.0, -32.0, 20.0] },
];

// 模块级会话缓存，确保单色 / 专色模式来回切换及后退时不丢失输入与结果
const sessionCache = {
  form: {
    label: "中性灰 L50",
    L: 50.0,
    a: 0.0,
    b: 0.0,
    tac_limit: 280,
    gcr_strategy: "medium",
    tolerance: 1.5,
    method: "cie2000",
  },
  lastSpot: null,
  lastSpotFile: null, // { name, bytes }
  spotSortKey: "delta_e", // "delta_e" | "name"
  spotSortDir: "desc", // "asc" | "desc"
  spotOnlyOog: false,
};

function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v));
}

function getSavedHeight(key, def, min, max) {
  const n = Number(localStorage.getItem(key));
  return Number.isFinite(n) && n >= min ? clamp(Math.round(n), min, max) : def;
}

function bindChartHeightResizer(handle, canvas, { storageKey, def, min, max, onHeightChange }) {
  if (!handle || !canvas) return;
  handle.addEventListener("dblclick", () => {
    canvas.style.height = `${def}px`;
    try { localStorage.setItem(storageKey, String(def)); } catch (_) {}
    if (onHeightChange) onHeightChange(def);
  });
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    const startY = e.clientY;
    const startH = canvas.getBoundingClientRect().height || def;
    let curH = startH;
    const onMove = (ev) => {
      curH = clamp(Math.round(startH + (ev.clientY - startY)), min, max);
      canvas.style.height = `${curH}px`;
      if (onHeightChange) onHeightChange(curH);
    };
    const onUp = () => {
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      try { localStorage.setItem(storageKey, String(curH)); } catch (_) {}
      if (onHeightChange) onHeightChange(curH);
    };
    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  });
}

export async function renderSeparationView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const form = sessionCache.form;

  // 解析并持久化分色模式（single | spot），无 ?mode= 时规范化当前历史项，保证浏览器后退精确还原上个模式
  const qMode = ctx.query?.mode;
  if (qMode !== "spot" && qMode !== "single") {
    const saved = localStorage.getItem("cw.sep.mode") === "spot" ? "spot" : "single";
    location.replace(`#/separation?mode=${saved}`);
    return;
  }
  const mode = qMode;
  try { localStorage.setItem("cw.sep.mode", mode); } catch (_) {}

  let lastRecipe = null;
  let lastManifold = null;
  let selectedManifoldIdx = -1;
  let selectedSpotIdx = -1;
  let history = [];
  let disposeChartRedraw = null;

  function publishManifoldSelection(pt) {
    if (!pt) return;
    const rec = pt.recipe || {};
    const rows = [
      ["黑版 K", `${pt.k_pct}%`],
      ...Object.entries(rec).map(([ch, v]) => [`通道 ${ch}`, `${Number(v).toFixed(1)}%`]),
      ["总墨量 TAC", `${Number(pt.tac ?? 0).toFixed(1)}%`],
      ["色差 ΔE", String(pt.delta_e ?? "—")],
      ["漂移灵敏度", `${pt.sensitivity_per_1pct ?? "—"} ΔE₇₆/1%`],
      ["满足容差", pt.feasible ? "是" : "否"],
      [
        "预测 Lab",
        Array.isArray(pt.predicted_lab)
          ? `[${pt.predicted_lab.map((v) => Number(v).toFixed(1)).join(", ")}]`
          : "—",
      ],
    ];
    setSelection({
      title: `K=${pt.k_pct}% 锁定配方`,
      rows,
      lab: Array.isArray(pt.predicted_lab) ? pt.predicted_lab : null,
    });
  }

  function renderToolbar() {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="sep-mode-slot"></span></div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end"></div>
    `;
    const seg = segmented(
      [
        { value: "single", label: "单色求解", iconName: "sliders" },
        { value: "spot", label: "专色批量核验", iconName: "target" },
      ],
      mode,
      (nextMode) => {
        if (nextMode === mode) return;
        try { localStorage.setItem("cw.sep.mode", nextMode); } catch (_) {}
        navigate(`#/separation?mode=${nextMode}`);
      }
    );
    toolbar.querySelector("#sep-mode-slot").replaceWith(seg);
  }

  function renderLeftActions() {
    if (!leftActions) return;
    leftActions.hidden = false;
    if (mode === "single") {
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="sep-solve" type="button">
          ${icon("sliders")}<span>求解并扫描 K-流形</span>
        </button>
      `;
      leftActions.querySelector("#sep-solve").addEventListener("click", runSolve);
    } else {
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="sep-spot-run" type="button">
          ${icon("target")}<span>开始核验</span>
        </button>
      `;
      leftActions.querySelector("#sep-spot-run").addEventListener("click", () => {
        if (sessionCache.lastSpotFile) {
          runSpotVerify(sessionCache.lastSpotFile.name, sessionCache.lastSpotFile.bytes);
        } else {
          leftPanel.querySelector("#sep-cxf-file")?.click();
        }
      });
    }
  }

  function renderLeft() {
    if (mode === "single") {
      const targetHtml = `
        <div class="row-wrap">
          ${PRESETS.map(
            (p, i) => `<button class="btn btn-sm" type="button" data-preset="${i}">${esc(p.label)}</button>`
          ).join("")}
        </div>
        <div class="field">
          <label for="sep-label">色样名称</label>
          <input class="input" id="sep-label" value="${esc(form.label)}">
        </div>
        <div class="grid-3">
          <div class="field"><label for="sep-L">L*</label><input class="input" type="number" step="0.5" min="0" max="100" id="sep-L" value="${form.L}"></div>
          <div class="field"><label for="sep-a">a*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-a" value="${form.a}"></div>
          <div class="field"><label for="sep-b">b*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-b" value="${form.b}"></div>
        </div>
      `;

      const constraintHtml = `
        <div class="field">
          <label><span>总墨量上限 TAC</span><span class="mono" id="sep-tac-val">${form.tac_limit}%</span></label>
          <input type="range" id="sep-tac" min="180" max="400" step="10" value="${form.tac_limit}">
        </div>
        <div class="field">
          <label for="sep-gcr">GCR 灰成分替代策略</label>
          <select class="input" id="sep-gcr">
            <option value="none" ${form.gcr_strategy === "none" ? "selected" : ""}>none · 最小 K（优先彩墨）</option>
            <option value="light" ${form.gcr_strategy === "light" ? "selected" : ""}>light · 轻度 GCR（25%）</option>
            <option value="medium" ${form.gcr_strategy === "medium" ? "selected" : ""}>medium · 中度 GCR（50%）</option>
            <option value="heavy" ${form.gcr_strategy === "heavy" ? "selected" : ""}>heavy · 重度 GCR（75%）</option>
            <option value="max_k" ${form.gcr_strategy === "max_k" ? "selected" : ""}>max_k · 最大黑版（最省墨）</option>
            <option value="min_sensitivity" ${form.gcr_strategy === "min_sensitivity" ? "selected" : ""}>min_sensitivity · 最抗机台漂移</option>
          </select>
        </div>
        <div class="grid-2">
          <div class="field"><label for="sep-tol">容差 ΔE</label><input class="input" type="number" step="0.1" min="0.2" max="10" id="sep-tol" value="${form.tolerance}"></div>
          <div class="field">
            <label for="sep-method">色差公式</label>
            <select class="input" id="sep-method">
              <option value="cie2000" ${form.method === "cie2000" ? "selected" : ""}>CIEDE2000</option>
              <option value="cie1976" ${form.method === "cie1976" ? "selected" : ""}>CIE76</option>
              <option value="cmc" ${form.method === "cmc" ? "selected" : ""}>CMC</option>
            </select>
          </div>
        </div>
      `;

      leftPanel.innerHTML =
        disclosure("目标色", targetHtml, true, "sep.target") +
        disclosure("分色约束", constraintHtml, true, "sep.constraints");
      bindDisclosures(leftPanel);

      leftPanel.querySelectorAll("[data-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const p = PRESETS[Number(btn.dataset.preset)];
          form.label = p.label;
          [form.L, form.a, form.b] = p.lab;
          renderLeft();
          runSolve();
        });
      });
      leftPanel.querySelector("#sep-label").addEventListener("input", (e) => { form.label = e.target.value; });
      leftPanel.querySelector("#sep-L").addEventListener("change", (e) => { form.L = Number(e.target.value) || 0; });
      leftPanel.querySelector("#sep-a").addEventListener("change", (e) => { form.a = Number(e.target.value) || 0; });
      leftPanel.querySelector("#sep-b").addEventListener("change", (e) => { form.b = Number(e.target.value) || 0; });
      leftPanel.querySelector("#sep-tac").addEventListener("input", (e) => {
        form.tac_limit = Number(e.target.value);
        leftPanel.querySelector("#sep-tac-val").textContent = `${form.tac_limit}%`;
      });
      leftPanel.querySelector("#sep-gcr").addEventListener("change", (e) => { form.gcr_strategy = e.target.value; });
      leftPanel.querySelector("#sep-tol").addEventListener("change", (e) => { form.tolerance = Number(e.target.value) || 1.5; });
      leftPanel.querySelector("#sep-method").addEventListener("change", (e) => { form.method = e.target.value; });
    } else {
      const stagedName = sessionCache.lastSpotFile?.name || "";
      const spotFormHtml = `
        <div class="dropzone" id="sep-cxf-drop">
          <div style="font-size:12px;font-weight:600">${esc(stagedName || "上传 ISO 17972 CxF3 (.cxf/.xml) 或 CSV")}</div>
          <div style="font-size:11px;margin-top:3px">核验四色可达 ΔE00 与光谱光源偏移</div>
          <input type="file" id="sep-cxf-file" accept=".cxf,.xml,.csv,.tsv" hidden>
        </div>
        <div class="field">
          <label for="sep-spot-tol">色域内判定容差 ΔE00</label>
          <input class="input" type="number" step="0.1" min="0.2" max="20" id="sep-spot-tol" value="${form.tolerance}">
        </div>
      `;
      leftPanel.innerHTML = disclosure("专色色表（CxF3 / CSV）", spotFormHtml, true, "sep.spotUpload");
      bindDisclosures(leftPanel);

      const drop = leftPanel.querySelector("#sep-cxf-drop");
      const finp = leftPanel.querySelector("#sep-cxf-file");
      const handleFile = async (f) => {
        if (!f) return;
        const bytes = await f.arrayBuffer();
        sessionCache.lastSpotFile = { name: f.name, bytes };
        renderLeft();
        await runSpotVerify(f.name, bytes);
      };
      drop.addEventListener("click", () => finp.click());
      drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
      drop.addEventListener("drop", async (e) => {
        e.preventDefault();
        drop.classList.remove("drag");
        await handleFile(e.dataTransfer?.files?.[0]);
      });
      finp.addEventListener("change", async () => {
        await handleFile(finp.files?.[0]);
      });
      leftPanel.querySelector("#sep-spot-tol").addEventListener("change", (e) => {
        form.tolerance = Number(e.target.value) || 2.0;
      });
    }
  }

  async function runSpotVerify(filename, bytes) {
    const proc = getActiveProcess();
    if (!proc) return toast("请先选择目标工艺", "warn");
    const btn = leftActions?.querySelector("#sep-spot-run");
    if (btn) btn.disabled = true;
    try {
      sessionCache.lastSpot = await apiPostRaw(
        "/api/files/spot-check/cxf",
        { process_id: proc.id, filename, tolerance: form.tolerance },
        bytes,
        { signal: ctx.signal }
      );
      selectedSpotIdx = -1;
      toast(`已核验 ${sessionCache.lastSpot.items?.length || 0} 个专色`, "ok");
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "CxF 核验失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function loadHistory() {
    const proc = getActiveProcess();
    if (!proc) { history = []; return; }
    try {
      const list = await apiGet(`/api/recipes?process_id=${encodeURIComponent(proc.id)}`, { signal: ctx.signal });
      history = Array.isArray(list) ? list.slice(0, 8) : [];
    } catch (_) { history = []; }
  }

  async function runSolve() {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先在「设备与光谱实验室」导入工艺 ICC", "warn");
      renderStage();
      return;
    }
    const isCmyk = proc.icc_meta?.device_space === "CMYK";
    updateProbeLab([form.L, form.a, form.b], form.label);

    const btn = leftActions?.querySelector("#sep-solve");
    if (btn) btn.disabled = true;
    try {
      const predReq = {
        process_id: proc.id,
        targets: [{ label: form.label, lab: [form.L, form.a, form.b] }],
        tolerance: form.tolerance,
        method: form.method,
      };
      if (isCmyk) {
        predReq.tac_limit = form.tac_limit;
        predReq.gcr_strategy = form.gcr_strategy;
      }
      const [predRes, manRes] = await Promise.all([
        apiPost("/api/recipes/predict", predReq, { signal: ctx.signal }),
        isCmyk
          ? apiPost(
              "/api/recipes/k-manifold",
              {
                process_id: proc.id,
                lab: [form.L, form.a, form.b],
                tac_limit: form.tac_limit,
                tolerance: form.tolerance,
                method: form.method,
              },
              { signal: ctx.signal }
            )
          : Promise.resolve(null),
      ]);
      lastRecipe = predRes.results?.[0] || null;
      lastManifold = manRes;
      if (lastManifold && lastRecipe?.recipe?.K != null) {
        let bestI = 0;
        let bestD = Infinity;
        lastManifold.points.forEach((p, i) => {
          const d = Math.abs(p.k_pct - lastRecipe.recipe.K);
          if (d < bestD) { bestD = d; bestI = i; }
        });
        selectedManifoldIdx = bestI;
        publishManifoldSelection(lastManifold.points[bestI]);
      } else {
        selectedManifoldIdx = -1;
      }
      await loadHistory();
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "分色求解失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderSpotStage() {
    const spot = sessionCache.lastSpot;
    if (!spot) {
      stage.innerHTML = emptyState({
        iconName: "target",
        title: "专色批量色域核验（CxF3 / CSV）",
        desc: "在左侧上传 ISO 17972 CxF3 (.cxf/.xml) 或 CSV/TSV 专色表，批量核验当前工艺四色模拟 ΔE00 与色域可达性。",
        action: `<button class="btn btn-primary" id="sep-spot-empty-btn" type="button">选择专色文件</button>`,
      });
      stage.querySelector("#sep-spot-empty-btn")?.addEventListener("click", () => {
        leftPanel.querySelector("#sep-cxf-file")?.click();
      });
      return;
    }

    const allItems = Array.isArray(spot.items) ? spot.items : [];
    const oogCount = allItems.filter((it) => !it.in_gamut).length;
    const filtered = sessionCache.spotOnlyOog ? allItems.filter((it) => !it.in_gamut) : allItems.slice();

    const dir = sessionCache.spotSortDir === "asc" ? 1 : -1;
    filtered.sort((a, b) => {
      if (sessionCache.spotSortKey === "name") {
        return String(a.name || "").localeCompare(String(b.name || ""), "zh-CN") * dir;
      }
      const da = Number(a.delta_e ?? -1);
      const db = Number(b.delta_e ?? -1);
      return (da - db) * dir;
    });

    const sortArrow = (key) =>
      sessionCache.spotSortKey === key ? (sessionCache.spotSortDir === "asc" ? " ▲" : " ▼") : "";

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("target")}CxF3 / 专色核验结果（${esc(spot.palette?.filename || "专色表")}）</div>
            <div class="card-sub">共 ${allItems.length} 项 · 不可达（超色域）${oogCount} 项 · 点击列头排序，点击行查看详情</div>
          </div>
          <div class="row-wrap">
            <label class="row" style="font-size:12px;cursor:pointer">
              <input type="checkbox" id="sep-spot-only-oog" ${sessionCache.spotOnlyOog ? "checked" : ""}>
              <span>只看不可达（${oogCount}）</span>
            </label>
            <span class="badge ${spot.verdict === "verified" ? "badge-green" : "badge-orange"}">${esc(spot.verdict)}</span>
          </div>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead>
              <tr>
                <th class="sortable" data-sort="name">专色名${sortArrow("name")}</th>
                <th>色块</th>
                <th>目标 Lab</th>
                <th class="sortable" data-sort="delta_e">四色模拟 ΔE00${sortArrow("delta_e")}</th>
                <th>判定</th>
                <th>推荐分色</th>
              </tr>
            </thead>
            <tbody>
              ${
                filtered.length
                  ? filtered
                      .map((it, idx) => {
                        const lab = Array.isArray(it.target_lab) ? it.target_lab : null;
                        return `
                          <tr class="clickable ${selectedSpotIdx === idx ? "is-selected" : ""}" data-spot-idx="${idx}">
                            <td><strong>${esc(it.name)}</strong></td>
                            <td>${lab ? `<span class="swatch" style="display:inline-block;width:18px;height:18px;vertical-align:middle;background:${labToCss(lab)}"></span>` : "—"}</td>
                            <td class="mono">${lab ? lab.map((v) => Number(v).toFixed(1)).join(", ") : "—"}</td>
                            <td class="mono">${it.delta_e ?? "—"}</td>
                            <td>${it.in_gamut ? '<span class="badge badge-green">色域内</span>' : '<span class="badge badge-orange">不可达</span>'}</td>
                            <td class="mono">${it.recipe ? Object.entries(it.recipe).map(([k, v]) => `${esc(k)}${esc(v)}`).join(" ") : "—"}</td>
                          </tr>
                        `;
                      })
                      .join("")
                  : `<tr><td colspan="6" style="color:var(--label-2)">当前筛选条件下无匹配专色</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    stage.querySelector("#sep-spot-only-oog")?.addEventListener("change", (e) => {
      sessionCache.spotOnlyOog = e.target.checked;
      selectedSpotIdx = -1;
      renderSpotStage();
    });

    stage.querySelectorAll("th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (sessionCache.spotSortKey === key) {
          sessionCache.spotSortDir = sessionCache.spotSortDir === "asc" ? "desc" : "asc";
        } else {
          sessionCache.spotSortKey = key;
          sessionCache.spotSortDir = key === "name" ? "asc" : "desc";
        }
        selectedSpotIdx = -1;
        renderSpotStage();
      });
    });

    stage.querySelectorAll("tr[data-spot-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const idx = Number(tr.dataset.spotIdx);
        const it = filtered[idx];
        if (!it) return;
        selectedSpotIdx = idx;
        stage.querySelectorAll("tr[data-spot-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.spotIdx) === idx)
        );
        const lab = Array.isArray(it.target_lab) && it.target_lab.length === 3 ? it.target_lab : null;
        setSelection({
          title: it.name || "专色",
          rows: [
            ["目标 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
            ["四色模拟 ΔE00", String(it.delta_e ?? "—")],
            ["色域判定", it.in_gamut ? "色域内可达" : "超色域（不可达）"],
            [
              "推荐分色",
              it.recipe ? Object.entries(it.recipe).map(([k, v]) => `${k}${v}%`).join(" ") : "—",
            ],
            ...(it.metamerism_max_de != null ? [["最大光源偏移 ΔE", String(it.metamerism_max_de)]] : []),
          ],
          lab,
        });
      });
    });
  }

  function renderStage() {
    if (disposeChartRedraw) { disposeChartRedraw(); disposeChartRedraw = null; }
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "sliders",
        title: "尚未配置目标印刷工艺",
        desc: "请先在「设备与光谱实验室」导入 CMYK 或 RGB ICC 工艺，即可使用 TAC/GCR 分色与 K-流形分析。",
        action: `<a class="btn btn-primary" href="#/lab">前往导入 ICC</a>`,
      });
      return;
    }

    if (mode === "spot") {
      renderSpotStage();
      return;
    }

    const kHeight = getSavedHeight("cw.sep.kH", 320, 240, 540);
    const activePt = selectedManifoldIdx >= 0 && lastManifold?.points?.[selectedManifoldIdx]
      ? lastManifold.points[selectedManifoldIdx]
      : null;
    const shownRecipe = activePt ? activePt.recipe : lastRecipe?.recipe;
    const shownLab = activePt ? activePt.predicted_lab : lastRecipe?.predicted_lab;
    const shownDe = activePt ? activePt.delta_e : lastRecipe?.delta_e;
    const shownTac = shownRecipe
      ? Object.values(shownRecipe).reduce((s, v) => s + Number(v || 0), 0)
      : 0;
    const cMeta = lastRecipe?.constraints;

    const barsHtml = shownRecipe
      ? Object.entries(shownRecipe)
          .map(
            ([ch, val]) => `
          <div class="ink-bar-row">
            <strong class="mono">${esc(ch)}</strong>
            <div class="ink-track"><div class="ink-fill ink-${esc(ch)}" style="width:${Math.min(100, Math.max(0, Number(val)))}%"></div></div>
            <span class="mono" style="text-align:right">${Number(val).toFixed(1)}%</span>
          </div>
        `
          )
          .join("")
      : `<div style="color:var(--label-2);font-size:12px">点击左栏底部「求解并扫描 K-流形」开始计算。</div>`;

    const historyTableHtml = `
      <div class="table-wrap">
        <table class="tbl">
          <thead><tr><th>名称</th><th>目标 Lab</th><th>分色值</th><th>ΔE</th><th>状态</th></tr></thead>
          <tbody>
            ${
              history.length
                ? history
                    .map(
                      (r, i) => `
                  <tr class="clickable" data-hist-idx="${i}">
                    <td>${esc(r.label || "未命名")}</td>
                    <td class="mono">${(r.target_lab || []).map((v) => esc(Number(v).toFixed(1))).join(", ")}</td>
                    <td class="mono">${Object.entries(r.recipe || {}).map(([k, v]) => `${esc(k)}${esc(v)}`).join(" ")}</td>
                    <td class="mono">${esc(r.delta_e)}</td>
                    <td>${statusBadge(Number(r.delta_e), Number(r.tolerance || 2))}</td>
                  </tr>
                `
                    )
                    .join("")
                : `<tr><td colspan="5" style="color:var(--label-2)">暂无历史配方记录</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;

    stage.innerHTML = `
      ${
        lastManifold
          ? `
        <div class="card chart-resize-wrap">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}一维同色异谱 K-流形（点击任意 K 点即时锁定配方）</div>
              <div class="card-sub">
                可行黑版区间：<strong>${lastManifold.feasible_k_range ? `${lastManifold.feasible_k_range[0]}% – ${lastManifold.feasible_k_range[1]}%` : "无满足容差区间"}</strong>
                · 最大省墨潜力 <strong>${lastManifold.ink_saving_potential_pct}%</strong>
              </div>
            </div>
            <div class="row-wrap">
              <button class="btn btn-sm" id="man-pick-tac" type="button">选最省墨 K</button>
              <button class="btn btn-sm" id="man-pick-sens" type="button">选最抗漂移 K</button>
            </div>
          </div>
          <div class="chart-stage-rel">
            <canvas id="k-manifold-canvas" style="width:100%;height:${kHeight}px;display:block;cursor:crosshair"></canvas>
            <div class="chart-hover-tip" id="sep-k-tip" hidden></div>
          </div>
          <div class="chart-resizer-y" id="sep-k-resizer" title="拖拽调整图表高度（双击恢复默认）"></div>
        </div>
      `
          : ""
      }

      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("target")}分色配方（设备通道值）</div>
              <div class="card-sub">
                ${lastRecipe?.flywheel?.applied ? `<strong style="color:var(--green)">飞轮 v${lastRecipe.flywheel.version} 实时驱动</strong>` : "M1 float64 ICC 引擎"}
                ${activePt ? ` · 已手动锁定 K=${activePt.k_pct}%` : ""}
              </div>
            </div>
            ${shownDe != null ? statusBadge(shownDe, form.tolerance) : ""}
          </div>
          <div class="row" style="margin-bottom:10px">
            <div class="swatch" style="background:${labToCss([form.L, form.a, form.b])}" title="目标色"></div>
            <div class="swatch" style="background:${shownLab ? labToCss(shownLab) : "var(--surface-3)"}" title="预测色"></div>
            <div style="font-size:12px;color:var(--label-2)">
              <div>目标 Lab：<span class="mono">[${form.L.toFixed(1)}, ${form.a.toFixed(1)}, ${form.b.toFixed(1)}]</span></div>
              <div>预测 Lab：<span class="mono">${shownLab ? `[${shownLab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"}</span></div>
            </div>
          </div>
          <div class="ink-bars">${barsHtml}</div>
          ${
            shownRecipe
              ? `
            <div class="row-wrap" style="margin-top:10px;justify-content:space-between">
              <span class="pill ${shownTac <= form.tac_limit + 0.5 ? "pill-green" : "pill-red"}">总墨量 TAC ${shownTac.toFixed(1)}%</span>
              ${
                activePt || cMeta
                  ? `<span class="pill pill-blue">漂移灵敏度 ${(activePt?.sensitivity_per_1pct ?? cMeta?.sensitivity_per_1pct ?? "—")} ΔE₇₆/1%</span>`
                  : ""
              }
              ${
                lastRecipe?.recipe_id
                  ? `<a class="btn btn-sm" href="/api/recipes/${encodeURIComponent(lastRecipe.recipe_id)}/export?format=md" target="_blank">导出配方单</a>`
                  : ""
              }
            </div>
          `
              : ""
          }
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("check")}打样实测回填闭环</div>
              <div class="card-sub">输入分光光度计实测 Lab，自动计算模型误差修正配方</div>
            </div>
          </div>
          <div class="grid-3" style="margin-bottom:8px">
            <div class="field"><label for="ver-L">实测 L*</label><input class="input" type="number" step="0.1" id="ver-L" value="${shownLab ? shownLab[0] : form.L}"></div>
            <div class="field"><label for="ver-a">实测 a*</label><input class="input" type="number" step="0.1" id="ver-a" value="${shownLab ? shownLab[1] : form.a}"></div>
            <div class="field"><label for="ver-b">实测 b*</label><input class="input" type="number" step="0.1" id="ver-b" value="${shownLab ? shownLab[2] : form.b}"></div>
          </div>
          <button class="btn btn-block" id="ver-submit" type="button" ${lastRecipe?.recipe_id ? "" : "disabled"}>提交实测并生成修正配方</button>
          <div id="ver-out" style="margin-top:8px;font-size:12px;color:var(--label-2)"></div>
        </div>
      </div>

      ${disclosure(`最近配方记录（${history.length}）`, historyTableHtml, false, "sep.history")}
    `;

    bindDisclosures(stage);

    // 绑定 K-流形 Canvas 绘制、调高、实时悬停读数与交互点击
    const canvas = stage.querySelector("#k-manifold-canvas");
    const kTip = stage.querySelector("#sep-k-tip");
    if (canvas && lastManifold) {
      let hits = [];
      let hoverIdx = -1;
      const redraw = () => {
        hits = drawKManifoldChart(canvas, lastManifold, {
          selectedIdx: selectedManifoldIdx,
          hoverIdx,
          tacLimit: lastManifold.tac_limit ?? form.tac_limit,
        });
      };
      redraw();
      disposeChartRedraw = observeRedraw(canvas, redraw);
      bindChartHeightResizer(stage.querySelector("#sep-k-resizer"), canvas, {
        storageKey: "cw.sep.kH",
        def: 320,
        min: 240,
        max: 540,
        onHeightChange: redraw,
      });

      const nearestHit = (clientX) => {
        const rect = canvas.getBoundingClientRect();
        const x = clientX - rect.left;
        let best = -1;
        let minD = Infinity;
        hits.forEach((h) => {
          const d = Math.abs(h.x - x);
          if (d < minD) { minD = d; best = h.idx; }
        });
        return { idx: best, x, rect };
      };

      const selectKIndex = (idx) => {
        if (idx < 0 || !lastManifold.points[idx]) return;
        selectedManifoldIdx = idx;
        publishManifoldSelection(lastManifold.points[idx]);
        renderStage();
      };

      if (kTip) {
        canvas.addEventListener("pointermove", (e) => {
          const { idx, x, rect } = nearestHit(e.clientX);
          if (idx !== hoverIdx) {
            hoverIdx = idx;
            redraw();
          }
          const pt = lastManifold.points[idx];
          if (!pt) {
            kTip.hidden = true;
            return;
          }
          const r = pt.recipe || {};
          kTip.innerHTML =
            `<b>K ${pt.k_pct}%</b> · C${Number(r.C || 0).toFixed(0)} M${Number(r.M || 0).toFixed(0)} Y${Number(r.Y || 0).toFixed(0)} ` +
            `· TAC ${Number(pt.tac || 0).toFixed(1)}% · ΔE ${Number(pt.delta_e || 0).toFixed(2)} · 灵敏度 ${Number(pt.sensitivity_per_1pct || 0).toFixed(2)}`;
          kTip.hidden = false;
          const tw = kTip.offsetWidth || 240;
          const py = e.clientY - rect.top;
          kTip.style.left = `${Math.min(Math.max(6, x + 12), Math.max(6, rect.width - tw - 6))}px`;
          kTip.style.top = `${Math.max(6, py - 34)}px`;
        });
        canvas.addEventListener("pointerleave", () => {
          if (hoverIdx !== -1) {
            hoverIdx = -1;
            redraw();
          }
          kTip.hidden = true;
        });
      }

      canvas.addEventListener("click", (e) => {
        const { idx } = nearestHit(e.clientX);
        selectKIndex(idx);
      });

      stage.querySelector("#man-pick-tac")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_tac?.k_pct;
        const idx = lastManifold.points.findIndex((p) => p.k_pct === recK);
        selectKIndex(idx);
      });
      stage.querySelector("#man-pick-sens")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_sensitivity?.k_pct;
        const idx = lastManifold.points.findIndex((p) => p.k_pct === recK);
        selectKIndex(idx);
      });
    }

    // 实测验证闭环按钮
    stage.querySelector("#ver-submit")?.addEventListener("click", async () => {
      if (!lastRecipe?.recipe_id) return;
      const mLab = [
        Number(stage.querySelector("#ver-L").value) || 0,
        Number(stage.querySelector("#ver-a").value) || 0,
        Number(stage.querySelector("#ver-b").value) || 0,
      ];
      try {
        const v = await apiPost("/api/recipes/verify", {
          recipe_id: lastRecipe.recipe_id,
          measured_lab: mLab,
        });
        const out = stage.querySelector("#ver-out");
        if (out) {
          out.innerHTML = `<div class="issue ${v.improved ? "issue-ok" : "issue-warn"}">
            实测 ΔE ${v.delta_e_measured} → 修正预测 ΔE ${v.delta_e_corrected}；修正配方：
            <span class="mono">${Object.entries(v.corrected_recipe || {}).map(([k, val]) => `${esc(k)}${val}%`).join(" ")}</span>
          </div>`;
        }
        toast("实测闭环修正已生成", "ok");
      } catch (e) {
        toast(e.message || "验证失败", "err");
      }
    });

    // 点击历史记录送入探针并更新右侧详情
    stage.querySelectorAll("[data-hist-idx]").forEach((row) => {
      row.addEventListener("click", () => {
        const r = history[Number(row.dataset.histIdx)];
        if (!r) return;
        const lab = Array.isArray(r.target_lab) && r.target_lab.length === 3 ? r.target_lab : null;
        if (lab) updateProbeLab(lab, r.label || "历史配方目标");
        setSelection({
          title: `历史配方 · ${r.label || "未命名"}`,
          rows: [
            ["目标 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
            ["分色值", Object.entries(r.recipe || {}).map(([k, v]) => `${k}${v}%`).join(" ")],
            ["色差 ΔE", String(r.delta_e ?? "—")],
            ["容差", String(r.tolerance ?? "—")],
          ],
          lab,
        });
      });
    });
  }

  renderToolbar();
  renderLeftActions();
  renderLeft();
  if (mode === "single") {
    await loadHistory();
    renderStage();
    if (getActiveProcess()) await runSolve();
  } else {
    renderStage();
  }

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "flywheel") {
      if (mode === "single") runSolve();
      else renderStage();
    }
  });
  return () => {
    unsub();
    if (disposeChartRedraw) disposeChartRedraw();
  };
}
