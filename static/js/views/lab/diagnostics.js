/* 色彩实验室 ③：黑版替代曲线（1D K-流形）与三层校准模型诊断（阶梯收敛图 / TVI 曲线 / LOOCV） */

import { apiGet, apiPost } from "../../api.js";
import { drawFlywheelStairChart, drawKManifoldChart, drawTviCurvesChart } from "../../charts.js";
import {
  bindDisclosures,
  disclosure,
  emptyState,
  esc,
  observeRedraw,
  toast,
} from "../../components.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import {
  getActiveProcess,
  refreshFlywheelStatus,
  setSelection,
  subscribe,
  updateProbeLab,
} from "../../state.js";
import { RESIDUAL_MODE_LIST } from "../../terminology.js";
import { workspaceCache } from "../../workspace-cache.js";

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
    if (onHeightChange) onHeightChange();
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
      if (onHeightChange) onHeightChange();
    };
    const onUp = () => {
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      try { localStorage.setItem(storageKey, String(curH)); } catch (_) {}
      if (onHeightChange) onHeightChange();
    };
    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  });
}

export async function renderLabDiagnosticsView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const sepStore = workspaceCache.separation;
  const calStore = workspaceCache.calibration;
  const sepForm = sepStore.form;
  const calForm = calStore.form;

  let fwDoc = null;
  let selectedHistVer = null;
  const disposers = [];

  function clearDisposers() {
    while (disposers.length) {
      try { disposers.pop()(); } catch (_) {}
    }
  }

  function publishManifoldSelection(pt) {
    if (!pt) return;
    const rec = pt.recipe || {};
    setSelection({
      title: `K=${pt.k_pct}% 同色异谱配方`,
      rows: [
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
      ],
      lab: Array.isArray(pt.predicted_lab) ? pt.predicted_lab : null,
    });
  }

  async function loadCalibrationDoc() {
    const proc = getActiveProcess();
    if (!proc) { fwDoc = null; return; }
    try {
      fwDoc = await apiGet(`/api/engine/flywheel/${encodeURIComponent(proc.id)}`, { signal: ctx.signal });
    } catch (_) {
      fwDoc = null;
    }
  }

  async function runManifoldScan() {
    const proc = getActiveProcess();
    if (!proc) return;
    if (proc.icc_meta?.device_space !== "CMYK") {
      sepStore.lastManifold = null;
      renderStage();
      return;
    }
    updateProbeLab([sepForm.L, sepForm.a, sepForm.b], sepForm.label);
    const btn = leftActions?.querySelector("#diag-scan-k");
    if (btn) btn.disabled = true;
    try {
      sepStore.lastManifold = await apiPost(
        "/api/recipes/k-manifold",
        {
          process_id: proc.id,
          lab: [sepForm.L, sepForm.a, sepForm.b],
          tac_limit: sepForm.tac_limit,
          tolerance: sepForm.tolerance,
          method: sepForm.method,
        },
        { signal: ctx.signal }
      );
      if (sepStore.lastManifold?.points?.length && sepStore.selectedManifoldIdx < 0) {
        const recK = sepStore.lastManifold.recommended?.min_sensitivity?.k_pct;
        const idx = sepStore.lastManifold.points.findIndex((p) => p.k_pct === recK);
        sepStore.selectedManifoldIdx = idx >= 0 ? idx : 0;
      }
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "黑版曲线扫描失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function runLabRefit() {
    const proc = getActiveProcess();
    if (!proc) return;
    if (!calForm.session_id && !calStore.cgatsText.trim()) {
      toast("请先在「工厂 → 机台校准」或左侧上传 CGATS 测色文件", "warn");
      return;
    }
    const btn = leftActions?.querySelector("#diag-refit");
    if (btn) btn.disabled = true;
    try {
      fwDoc = await apiPost("/api/engine/flywheel/fit", {
        process_id: proc.id,
        session_id: calForm.session_id,
        cgats_text: calForm.session_id ? "" : calStore.cgatsText,
        residual_mode: calForm.residual_mode,
        merge_existing: calForm.merge_existing,
      });
      await refreshFlywheelStatus();
      toast(`三层校准模型已更新至 v${fwDoc.version}`, "ok");
      renderToolbar();
      await runManifoldScan();
      renderStage();
    } catch (e) {
      toast(e.message || "模型拟合失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderToolbar() {
    if (!toolbar) return;
    const layers = fwDoc?.metrics?.layers_active || {};
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start">
        <span class="badge ${layers.scca ? "badge-green" : "badge-muted"}">L1 SCCA 纸白</span>
        <span class="badge ${layers.curves_1d ? "badge-green" : "badge-muted"}">L2 1D TVI</span>
        <span class="badge ${layers.residual ? "badge-green" : "badge-muted"}">L3 ${esc((layers.residual_mode || "GPR").toUpperCase())} 残差</span>
      </div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="diag-go-cal" type="button">${icon("printer")}<span>前往工厂机台校准</span></button>
      </div>
    `;
    toolbar.querySelector("#diag-go-cal")?.addEventListener("click", () => navigate("#/factory/calibration"));
  }

  function renderLeftActions() {
    if (!leftActions) return;
    leftActions.hidden = false;
    leftActions.innerHTML = `
      <button class="btn btn-primary btn-block" id="diag-scan-k" type="button">
        ${icon("chart")}<span>扫描同色异谱黑版曲线</span>
      </button>
      <button class="btn btn-block" id="diag-refit" type="button">
        ${icon("activity")}<span>按此模型配置重新拟合</span>
      </button>
    `;
    leftActions.querySelector("#diag-scan-k")?.addEventListener("click", runManifoldScan);
    leftActions.querySelector("#diag-refit")?.addEventListener("click", runLabRefit);
  }

  function renderLeft() {
    const kHtml = `
      <div style="font-size:11px;color:var(--label-3);margin-bottom:6px">与「工厂 → 分色与专色」共用当前目标色</div>
      <div class="grid-3">
        <div class="field"><label for="dk-L">L*</label><input class="input" type="number" step="0.5" min="0" max="100" id="dk-L" value="${sepForm.L}"></div>
        <div class="field"><label for="dk-a">a*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="dk-a" value="${sepForm.a}"></div>
        <div class="field"><label for="dk-b">b*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="dk-b" value="${sepForm.b}"></div>
      </div>
      <div class="field">
        <label><span>总墨量上限 TAC</span><span class="mono" id="dk-tac-val">${sepForm.tac_limit}%</span></label>
        <input type="range" id="dk-tac" min="180" max="400" step="10" value="${sepForm.tac_limit}">
      </div>
      <div class="field">
        <label for="dk-tol">容差 ΔE</label>
        <input class="input" type="number" step="0.1" min="0.2" max="10" id="dk-tol" value="${sepForm.tolerance}">
      </div>
    `;

    const modelHtml = `
      <div class="field">
        <label for="dk-res-mode">Layer 3 非线性残差模型</label>
        <select class="input" id="dk-res-mode">
          ${RESIDUAL_MODE_LIST.map(
            (m) => `<option value="${esc(m.id)}" ${calForm.residual_mode === m.id ? "selected" : ""}>${esc(m.lab)}</option>`
          ).join("")}
        </select>
      </div>
      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="dk-merge" ${calForm.merge_existing ? "checked" : ""}>
        <span>增量合并历史色块（v1 → vN）</span>
      </label>
      <div class="dropzone" id="dk-drop" style="margin-top:8px">
        <div style="font-size:11.5px;font-weight:600">${esc(calStore.cgatsFilename || "拖入 CGATS 测色文件做消融对比")}</div>
        <input type="file" id="dk-file" accept=".txt,.cgats,.it8,.tsv,.csv" hidden>
      </div>
    `;

    leftPanel.innerHTML =
      disclosure("黑版扫描目标色", kHtml, true, "lab.diag.k") +
      disclosure("三层校准模型配置", modelHtml, true, "lab.diag.model");
    bindDisclosures(leftPanel);

    leftPanel.querySelector("#dk-L").addEventListener("change", (e) => { sepForm.L = Number(e.target.value) || 0; });
    leftPanel.querySelector("#dk-a").addEventListener("change", (e) => { sepForm.a = Number(e.target.value) || 0; });
    leftPanel.querySelector("#dk-b").addEventListener("change", (e) => { sepForm.b = Number(e.target.value) || 0; });
    leftPanel.querySelector("#dk-tac").addEventListener("input", (e) => {
      sepForm.tac_limit = Number(e.target.value);
      leftPanel.querySelector("#dk-tac-val").textContent = `${sepForm.tac_limit}%`;
    });
    leftPanel.querySelector("#dk-tol").addEventListener("change", (e) => { sepForm.tolerance = Number(e.target.value) || 1.5; });
    leftPanel.querySelector("#dk-res-mode").addEventListener("change", (e) => { calForm.residual_mode = e.target.value; });
    leftPanel.querySelector("#dk-merge").addEventListener("change", (e) => { calForm.merge_existing = e.target.checked; });

    const drop = leftPanel.querySelector("#dk-drop");
    const finp = leftPanel.querySelector("#dk-file");
    drop.addEventListener("click", () => finp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", async (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      const f = e.dataTransfer?.files?.[0];
      if (f) {
        calStore.cgatsText = await f.text();
        calStore.cgatsFilename = f.name;
        calForm.session_id = "";
        renderLeft();
      }
    });
    finp.addEventListener("change", async () => {
      const f = finp.files?.[0];
      if (f) {
        calStore.cgatsText = await f.text();
        calStore.cgatsFilename = f.name;
        calForm.session_id = "";
        renderLeft();
      }
    });
  }

  function renderStage() {
    clearDisposers();
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "chart",
        title: "尚未配置目标印刷工艺",
        desc: "请先导入 CMYK 印刷工艺 ICC，即可分析黑版替代曲线（K-流形）与三层校准收敛诊断。",
        action: `<a class="btn btn-primary" href="#/lab/gamut">前往导入 ICC</a>`,
      });
      return;
    }

    const kHeight = getSavedHeight("cw.sep.kH", 300, 220, 520);
    const stairH = getSavedHeight("cw.fw.stairH", 260, 200, 440);
    const tviH = getSavedHeight("cw.fw.tviH", 260, 200, 440);
    const lastManifold = sepStore.lastManifold;
    const activeFw = Boolean(fwDoc?.active);
    const m = fwDoc?.metrics || {};
    const histRows = (fwDoc?.history || []).slice().reverse();

    const kCardHtml =
      proc.icc_meta?.device_space === "CMYK" && lastManifold
        ? `
        <div class="card chart-resize-wrap">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}同色异谱黑版曲线（1D K-流形 · 点击任意 K 点锁定配方）</div>
              <div class="card-sub">
                目标 Lab [${sepForm.L.toFixed(1)}, ${sepForm.a.toFixed(1)}, ${sepForm.b.toFixed(1)}] ·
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
        : `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}同色异谱黑版曲线（1D K-流形）</div>
              <div class="card-sub">${proc.icc_meta?.device_space === "CMYK" ? "点击左侧「扫描同色异谱黑版曲线」生成 CMYK 黑版权衡与漂移灵敏度分析。" : "当前工艺非 CMYK 四色设备，黑版流形仅适用于 CMYK 印刷工艺。"}</div>
            </div>
          </div>
        </div>
      `;

    const calDiagHtml = activeFw
      ? `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("activity")}三层小样本校准诊断 · ${esc(proc.name)}</div>
              <div class="card-sub">当前版本 <strong>v${fwDoc.version}</strong> · ${fwDoc.n_unique} 个去重实测色块 · 更新于 ${esc(fwDoc.fitted_at)}</div>
            </div>
          </div>
          <div class="grid-4">
            <div class="kpi"><div class="kpi-label">纯 ICC 误差</div><div class="kpi-val">ΔE ${m.pure_icc_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.pure_icc_p95_de00 ?? "—"}</div></div>
            <div class="kpi"><div class="kpi-label">三层校准后</div><div class="kpi-val" style="color:var(--green)">ΔE ${m.after_flywheel_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.after_flywheel_p95_de00 ?? "—"}</div></div>
            <div class="kpi"><div class="kpi-label">LOOCV 留一验证</div><div class="kpi-val">${m.residual_loocv_mean_de00 != null ? `ΔE₀₀ ${m.residual_loocv_mean_de00}` : m.residual_loocv_rmse != null ? `RMSE ${m.residual_loocv_rmse}` : "—"}</div><div class="kpi-sub">${esc(fwDoc.residual?.reason || "防过拟合校验已通过")}</div></div>
            <div class="kpi"><div class="kpi-label">SCCA 纸白偏移</div><div class="kpi-val">${fwDoc.scca?.white_shift_de00 != null ? `ΔE ${fwDoc.scca.white_shift_de00}` : "—"}</div><div class="kpi-sub">黑位锚点 ${esc(fwDoc.scca?.black_source || "—")}</div></div>
          </div>
        </div>

        <div class="grid-2 fw-charts-grid">
          <div class="card chart-resize-wrap">
            <div class="card-head">
              <div>
                <div class="card-title">三层误差阶梯收敛图</div>
                <div class="card-sub">含 ΔE₀₀ = 2.0 / 1.0 行业门禁、P95 分位与 LOOCV 留一验证</div>
              </div>
            </div>
            <canvas id="fw-stair-canvas" style="width:100%;height:${stairH}px;display:block"></canvas>
            <div class="chart-resizer-y" id="fw-stair-resizer" title="拖拽调整图表高度（双击恢复默认）"></div>
          </div>

          <div class="card chart-resize-wrap">
            <div class="card-head">
              <div>
                <div class="card-title">Layer 2 · 1D 通道阶调特性（TVI）</div>
                <div class="card-sub">${calStore.tviMode === "delta" ? "相对基准 ICC 阶调偏移 Δφ（含 ISO 12647-2 ±4% 公差带）" : "1:1 等比真 45° 等效输入传递曲线 φ(x)"}</div>
              </div>
              <div class="seg seg-compact" id="fw-tvi-mode">
                <button type="button" data-tvi-mode="transfer" class="${calStore.tviMode === "transfer" ? "active" : ""}">传递 φ(x)</button>
                <button type="button" data-tvi-mode="delta" class="${calStore.tviMode === "delta" ? "active" : ""}">偏移 Δφ</button>
              </div>
            </div>
            <canvas id="fw-tvi-canvas" style="width:100%;height:${tviH}px;display:block"></canvas>
            <div class="chart-resizer-y" id="fw-tvi-resizer" title="拖拽调整图表高度（双击恢复默认）"></div>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><div class="card-title">校准版本迭代历史（v1 → v${fwDoc.version}）</div></div>
          <div class="table-wrap">
            <table class="tbl">
              <thead><tr><th>版本</th><th>来源</th><th>新增 / 累计块数</th><th>纯 ICC ΔE00</th><th>校准后 ΔE00</th><th>LOOCV RMSE</th><th>时间</th></tr></thead>
              <tbody>
                ${histRows
                  .map(
                    (h, idx) => `
                  <tr class="clickable ${selectedHistVer === h.version ? "is-selected" : ""}" data-hist-idx="${idx}">
                    <td><span class="badge badge-blue">v${h.version}</span></td>
                    <td>${esc(h.source)}</td>
                    <td class="mono">+${h.added_patches} / ${h.total_unique_patches}</td>
                    <td class="mono">${h.pure_icc_mean_de00}</td>
                    <td class="mono" style="color:var(--green);font-weight:600">${h.after_flywheel_mean_de00}</td>
                    <td class="mono">${h.residual_loocv_rmse ?? "—"}</td>
                    <td class="mono">${esc(h.fitted_at)}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `
      : `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("activity")}三层校准诊断（尚未激活）</div>
              <div class="card-sub">当前工艺处于纯 ICC 基线状态。上传 28 块 CGATS 实测数据后，此处将展示 L1 SCCA / L2 TVI / L3 GPR 收敛图与交叉验证明细。</div>
            </div>
            <button class="btn btn-sm btn-primary" id="diag-empty-go-cal" type="button">前往机台校准上传</button>
          </div>
        </div>
      `;

    stage.innerHTML = kCardHtml + calDiagHtml;

    stage.querySelector("#diag-empty-go-cal")?.addEventListener("click", () => navigate("#/factory/calibration"));

    const canvas = stage.querySelector("#k-manifold-canvas");
    const kTip = stage.querySelector("#sep-k-tip");
    if (canvas && lastManifold) {
      let hits = [];
      let hoverIdx = -1;
      const redraw = () => {
        hits = drawKManifoldChart(canvas, lastManifold, {
          selectedIdx: sepStore.selectedManifoldIdx,
          hoverIdx,
          tacLimit: lastManifold.tac_limit ?? sepForm.tac_limit,
        });
      };
      redraw();
      disposers.push(observeRedraw(canvas, redraw));
      bindChartHeightResizer(stage.querySelector("#sep-k-resizer"), canvas, {
        storageKey: "cw.sep.kH",
        def: 300,
        min: 220,
        max: 520,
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
        sepStore.selectedManifoldIdx = idx;
        publishManifoldSelection(lastManifold.points[idx]);
        redraw();
      };

      if (kTip) {
        canvas.addEventListener("pointermove", (e) => {
          const { idx, x, rect } = nearestHit(e.clientX);
          if (idx !== hoverIdx) { hoverIdx = idx; redraw(); }
          const pt = lastManifold.points[idx];
          if (!pt) { kTip.hidden = true; return; }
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
          if (hoverIdx !== -1) { hoverIdx = -1; redraw(); }
          kTip.hidden = true;
        });
      }

      canvas.addEventListener("click", (e) => selectKIndex(nearestHit(e.clientX).idx));
      stage.querySelector("#man-pick-tac")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_tac?.k_pct;
        selectKIndex(lastManifold.points.findIndex((p) => p.k_pct === recK));
      });
      stage.querySelector("#man-pick-sens")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_sensitivity?.k_pct;
        selectKIndex(lastManifold.points.findIndex((p) => p.k_pct === recK));
      });
    }

    const cStair = stage.querySelector("#fw-stair-canvas");
    if (cStair) {
      const drawStair = () => drawFlywheelStairChart(cStair, m);
      drawStair();
      disposers.push(observeRedraw(cStair, drawStair));
      bindChartHeightResizer(stage.querySelector("#fw-stair-resizer"), cStair, {
        storageKey: "cw.fw.stairH",
        def: 260,
        min: 200,
        max: 440,
        onHeightChange: drawStair,
      });
    }

    const cTvi = stage.querySelector("#fw-tvi-canvas");
    if (cTvi) {
      const drawTvi = () => drawTviCurvesChart(cTvi, fwDoc.curves_1d, { mode: calStore.tviMode });
      drawTvi();
      disposers.push(observeRedraw(cTvi, drawTvi));
      bindChartHeightResizer(stage.querySelector("#fw-tvi-resizer"), cTvi, {
        storageKey: "cw.fw.tviH",
        def: 260,
        min: 200,
        max: 440,
        onHeightChange: drawTvi,
      });
      stage.querySelector("#fw-tvi-mode")?.addEventListener("click", (e) => {
        const btn = e.target.closest("button[data-tvi-mode]");
        if (!btn || btn.dataset.tviMode === calStore.tviMode) return;
        calStore.tviMode = btn.dataset.tviMode;
        renderStage();
      });
    }

    stage.querySelectorAll("tr[data-hist-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const h = histRows[Number(tr.dataset.histIdx)];
        if (!h) return;
        selectedHistVer = h.version;
        stage.querySelectorAll("tr[data-hist-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.histIdx) === Number(tr.dataset.histIdx))
        );
        setSelection({
          title: `校准版本 v${h.version}`,
          rows: [
            ["数据来源", h.source || "—"],
            ["新增色块", `+${h.added_patches}`],
            ["累计去重块数", String(h.total_unique_patches)],
            ["纯 ICC ΔE00", String(h.pure_icc_mean_de00 ?? "—")],
            ["校准后 ΔE00", String(h.after_flywheel_mean_de00 ?? "—")],
            ["LOOCV RMSE", String(h.residual_loocv_rmse ?? "—")],
            ["拟合时间", h.fitted_at || "—"],
          ],
        });
      });
    });
  }

  await loadCalibrationDoc();
  if (!ctx.isActive()) return;
  renderToolbar();
  renderLeftActions();
  renderLeft();
  renderStage();
  if (getActiveProcess() && !sepStore.lastManifold) {
    runManifoldScan();
  }

  const unsub = subscribe(async (topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "flywheel") {
      await loadCalibrationDoc();
      renderToolbar();
      await runManifoldScan();
    }
  });
  return () => { unsub(); clearDisposers(); };
}
