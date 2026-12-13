/* 工作区 ③：飞轮与校准闭环（三层 SCCA + 1D TVI + 4D GPR/TPS 增量校准 · 主动采样 · CGATS/会话接入） */

import { apiDelete, apiGet, apiPost } from "../api.js";
import { drawFlywheelStairChart, drawTviCurvesChart } from "../charts.js";
import {
  bindDisclosures,
  confirmDanger,
  disclosure,
  downloadText,
  emptyState,
  esc,
  labToCss,
  observeRedraw,
  popover,
  toast,
} from "../components.js";
import { icon } from "../icons.js";
import {
  getActiveProcess,
  refreshFlywheelStatus,
  setSelection,
  subscribe,
  updateProbeLab,
} from "../state.js";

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

export async function renderFlywheelView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;

  let fwDoc = null;
  let sessions = [];
  let activeRec = null;
  let cgatsText = "";
  let cgatsFilename = "";
  let selectedHistVer = null;
  let selectedPatchLabel = null;
  let tviMode = "transfer"; // "transfer" (45° 有效网点) | "delta" (ΔTVI 扩大曲线)
  let form = {
    session_id: "",
    residual_mode: "gpr",
    merge_existing: true,
    n_patches: 12,
    tac_limit: 300,
  };
  const disposers = [];

  function clearDisposers() {
    while (disposers.length) {
      try { disposers.pop()(); } catch (_) {}
    }
  }

  async function loadData() {
    const proc = getActiveProcess();
    if (!proc) { fwDoc = null; sessions = []; return; }
    try {
      const [fw, sess] = await Promise.all([
        apiGet(`/api/engine/flywheel/${encodeURIComponent(proc.id)}`, { signal: ctx.signal }),
        apiGet("/api/qc/measurements", { signal: ctx.signal }),
      ]);
      fwDoc = fw;
      sessions = Array.isArray(sess)
        ? sess.filter((s) => !s.process_id || s.process_id === proc.id)
        : [];
    } catch (_) {}
  }

  function renderToolbar() {
    if (!toolbar) return;
    const proc = getActiveProcess();
    const layers = fwDoc?.metrics?.layers_active || {};
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start">
        <span class="badge ${layers.scca ? "badge-green" : "badge-muted"}">L1 SCCA</span>
        <span class="badge ${layers.curves_1d ? "badge-green" : "badge-muted"}">L2 1D TVI</span>
        <span class="badge ${layers.residual ? "badge-green" : "badge-muted"}">L3 ${esc((layers.residual_mode || "GPR").toUpperCase())}</span>
      </div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="fw-dl-form" type="button" ${proc?.icc_meta?.device_space === "CMYK" ? "" : "disabled"}>
          ${icon("download")}<span>下载 28 块校准样张</span>
        </button>
        <button class="btn btn-sm" id="fw-more-menu" type="button" aria-expanded="false">
          <span>更多</span>${icon("chevronD")}
        </button>
      </div>
    `;

    toolbar.querySelector("#fw-dl-form")?.addEventListener("click", downloadCalForm);
    const moreBtn = toolbar.querySelector("#fw-more-menu");
    moreBtn?.addEventListener("click", () => {
      const menu = document.createElement("div");
      menu.style.display = "flex";
      menu.style.flexDirection = "column";
      menu.style.gap = "4px";
      menu.innerHTML = `
        <button class="popover-menu-btn danger" id="fw-reset" type="button" ${fwDoc?.active ? "" : "disabled"}>
          ${icon("trash")}<span>重置飞轮（回退纯 ICC）</span>
        </button>
      `;
      const pop = popover(moreBtn, menu, { placement: "bottom-end" });
      if (!pop) return;
      menu.querySelector("#fw-reset")?.addEventListener("click", async () => {
        pop.close({ restoreFocus: false });
        if (!fwDoc?.active) return;
        const ok = await confirmDanger({
          title: "确认重置生产飞轮？",
          message: `将清除「${proc?.name || "当前工艺"}」的 v${fwDoc.version} 校准飞轮模型并回退至纯 ICC 基线。`,
          confirmText: "确认重置",
        });
        if (ok) await runReset();
      });
    });
  }

  function renderLeftActions() {
    if (!leftActions) return;
    const proc = getActiveProcess();
    leftActions.hidden = false;
    leftActions.innerHTML = `
      <button class="btn btn-primary btn-block" id="fw-fit" type="button" ${proc ? "" : "disabled"}>
        ${icon("activity")}<span>拟合 / 更新飞轮</span>
      </button>
      <button class="btn btn-block" id="fw-active" type="button" ${proc ? "" : "disabled"}>
        ${icon("target")}<span>生成主动采样</span>
      </button>
    `;
    leftActions.querySelector("#fw-fit")?.addEventListener("click", runFit);
    leftActions.querySelector("#fw-active")?.addEventListener("click", runActiveSampling);
  }

  function renderLeft() {
    const dataHtml = `
      <div class="dropzone" id="fw-drop">
        <div style="font-size:12px;font-weight:600">${esc(cgatsFilename || "拖入或点击上传 CGATS.17 控制条")}</div>
        <div style="font-size:11px;margin-top:2px">支持含 CMYK_C..K + LAB 列或 28 块校准版标签</div>
        <input type="file" id="fw-file" accept=".txt,.cgats,.it8,.tsv,.csv" hidden>
      </div>

      <div class="field">
        <label for="fw-session">或选择已验证测量会话</label>
        <select class="input" id="fw-session">
          <option value="">（使用上传的 CGATS 文件）</option>
          ${sessions
            .map(
              (s) => `<option value="${esc(s.id)}" ${form.session_id === s.id ? "selected" : ""}>${esc(s.instrument)} · ${esc(s.condition)}（verified ${s.stats?.verified ?? 0}）</option>`
            )
            .join("")}
        </select>
      </div>
    `;

    const modelHtml = `
      <div class="field">
        <label for="fw-mode">Layer 3 非线性残差模型</label>
        <select class="input" id="fw-mode">
          <option value="gpr" ${form.residual_mode === "gpr" ? "selected" : ""}>Matérn-3/2 GPR（推荐 · 带不确定度）</option>
          <option value="tps" ${form.residual_mode === "tps" ? "selected" : ""}>正则化 TPS 薄板样条</option>
          <option value="none" ${form.residual_mode === "none" ? "selected" : ""}>仅物理先验（SCCA + 1D）</option>
        </select>
      </div>

      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="fw-merge" ${form.merge_existing ? "checked" : ""}>
        <span>增量合并历史色块（推进 v1 → v2 → v3）</span>
      </label>
    `;

    const activeHtml = `
      <div class="grid-2">
        <div class="field"><label for="fw-n">推荐块数</label><input class="input" type="number" min="4" max="32" id="fw-n" value="${form.n_patches}"></div>
        <div class="field"><label for="fw-tac">TAC 上限%</label><input class="input" type="number" min="180" max="400" step="10" id="fw-tac" value="${form.tac_limit}"></div>
      </div>
    `;

    leftPanel.innerHTML =
      disclosure("实测数据", dataHtml, true, "fw.data") +
      disclosure("模型配置", modelHtml, true, "fw.model") +
      disclosure("主动采样", activeHtml, false, "fw.active");
    bindDisclosures(leftPanel);

    const drop = leftPanel.querySelector("#fw-drop");
    const finp = leftPanel.querySelector("#fw-file");
    drop.addEventListener("click", () => finp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", async (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      const f = e.dataTransfer?.files?.[0];
      if (f) { cgatsText = await f.text(); cgatsFilename = f.name; form.session_id = ""; renderLeft(); renderStage(); }
    });
    finp.addEventListener("change", async () => {
      const f = finp.files?.[0];
      if (f) { cgatsText = await f.text(); cgatsFilename = f.name; form.session_id = ""; renderLeft(); renderStage(); }
    });

    leftPanel.querySelector("#fw-session").addEventListener("change", (e) => { form.session_id = e.target.value; });
    leftPanel.querySelector("#fw-mode").addEventListener("change", (e) => { form.residual_mode = e.target.value; });
    leftPanel.querySelector("#fw-merge").addEventListener("change", (e) => { form.merge_existing = e.target.checked; });
    leftPanel.querySelector("#fw-n").addEventListener("change", (e) => { form.n_patches = Number(e.target.value) || 12; });
    leftPanel.querySelector("#fw-tac").addEventListener("change", (e) => { form.tac_limit = Number(e.target.value) || 300; });
  }

  async function runFit() {
    const proc = getActiveProcess();
    if (!proc) return;
    if (!form.session_id && !cgatsText.trim()) {
      toast("请先上传 CGATS.17 控制条文件或选择一个已验证测量会话", "warn");
      return;
    }
    const btn = leftActions?.querySelector("#fw-fit");
    if (btn) btn.disabled = true;
    try {
      fwDoc = await apiPost("/api/engine/flywheel/fit", {
        process_id: proc.id,
        session_id: form.session_id,
        cgats_text: form.session_id ? "" : cgatsText,
        residual_mode: form.residual_mode,
        merge_existing: form.merge_existing,
      });
      await refreshFlywheelStatus();
      toast(`飞轮已更新至 v${fwDoc.version}（均值 ΔE00 ${fwDoc.metrics?.after_flywheel_mean_de00}）`, "ok");
      renderToolbar();
      renderLeftActions();
      renderLeft();
      renderStage();
    } catch (e) {
      toast(e.message || "飞轮拟合失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function runActiveSampling() {
    const proc = getActiveProcess();
    if (!proc) return;
    const btn = leftActions?.querySelector("#fw-active");
    if (btn) btn.disabled = true;
    try {
      activeRec = await apiPost(`/api/engine/flywheel/${encodeURIComponent(proc.id)}/active-patches`, {
        n_patches: form.n_patches,
        tac_limit: form.tac_limit,
      });
      selectedPatchLabel = null;
      toast(`已生成 ${activeRec.count} 个高不确定度增补色块`, "ok");
      renderStage();
    } catch (e) {
      toast(e.message || "主动采样失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function downloadCalForm() {
    const proc = getActiveProcess();
    if (!proc) return;
    try {
      const res = await apiPost(`/api/qc/calibration/form?process_id=${encodeURIComponent(proc.id)}`, {});
      if (res.reference?.reference_cgats) {
        downloadText(res.reference.reference_cgats, `calibration-28p-${proc.id}.cgats.txt`);
        toast("已导出 28 色块校准参考 CGATS", "ok");
      }
    } catch (e) {
      toast(e.message || "样张生成失败", "err");
    }
  }

  async function runReset() {
    const proc = getActiveProcess();
    if (!proc) return;
    try {
      await apiDelete(`/api/engine/flywheel/${encodeURIComponent(proc.id)}`);
      await loadData();
      await refreshFlywheelStatus();
      selectedHistVer = null;
      toast("已重置飞轮并回退至纯 ICC 基线", "ok");
      renderToolbar();
      renderLeftActions();
      renderLeft();
      renderStage();
    } catch (e) {
      toast(e.message || "重置失败", "err");
    }
  }

  function renderActivePatchesCard() {
    if (!activeRec) return "";
    const patches = activeRec.patches || [];
    return `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("target")}主动采样推荐增补色块（${activeRec.count} 块）</div>
            <div class="card-sub">平均后验不确定度 σ_ΔE = ${activeRec.mean_uncertainty_de} · 已满足 TAC ≤ ${activeRec.tac_limit ?? "—"}%（点击行同步探针与详情）</div>
          </div>
          <button class="btn btn-sm btn-primary" id="fw-dl-active" type="button">${icon("download")}导出 CGATS 测试目标单</button>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>编号</th><th>色块</th><th>设备值（%）</th><th>TAC</th><th>预测 Lab</th><th>不确定度 σ_ΔE</th></tr></thead>
            <tbody>
              ${patches
                .map(
                  (p, idx) => `
                <tr class="clickable ${selectedPatchLabel === p.label ? "is-selected" : ""}" data-patch-idx="${idx}">
                  <td class="mono">${esc(p.label)}</td>
                  <td><span class="swatch" style="display:inline-block;width:20px;height:20px;vertical-align:middle;background:${labToCss(p.predicted_lab)}"></span></td>
                  <td class="mono">${(p.device || []).join(" / ")}</td>
                  <td class="mono">${p.tac != null ? `${p.tac}%` : "—"}</td>
                  <td class="mono">${(p.predicted_lab || []).join(", ")}</td>
                  <td class="mono">${p.uncertainty_de}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderStage() {
    clearDisposers();
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "activity",
        title: "尚未配置目标印刷工艺",
        desc: "请先在「设备与光谱实验室」导入 ICC 工艺，再构建小样本生产校准飞轮。",
        action: `<a class="btn btn-primary" href="#/lab">前往导入 ICC</a>`,
      });
      return;
    }

    const active = Boolean(fwDoc?.active);
    const m = fwDoc?.metrics || {};
    const stairH = getSavedHeight("cw.fw.stairH", 270, 200, 440);
    const tviH = getSavedHeight("cw.fw.tviH", 270, 200, 440);

    if (!active) {
      stage.innerHTML = `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("activity")}启动「${esc(proc.name)}」三层小样本生产校准飞轮</div>
              <div class="card-sub">当前工艺处于纯 ICC 基线状态 · 只需 28–54 个实测色块即可完成 SCCA + 1D TVI + 4D 残差实时闭环</div>
            </div>
          </div>
          <div class="guide-steps">
            <div class="guide-step">
              <span class="guide-step-num">1</span>
              <div class="guide-step-title">下载校准样张</div>
              <div class="guide-step-desc">导出 28 色块标准参考 CGATS 文件用于印刷机打样输出。</div>
              <button class="btn btn-sm" id="fw-guide-dl" type="button" ${proc.icc_meta?.device_space === "CMYK" ? "" : "disabled"}>
                ${icon("download")}<span>下载 28 块样张</span>
              </button>
            </div>
            <div class="guide-step">
              <span class="guide-step-num">2</span>
              <div class="guide-step-title">打印并测量</div>
              <div class="guide-step-desc">使用分光光度计实测色块，导出 CGATS.17 控制条${cgatsFilename ? `（已载入：${esc(cgatsFilename)}）` : ""}。</div>
              <button class="btn btn-sm" id="fw-guide-upload" type="button">
                ${icon("upload")}<span>选择 CGATS 文件</span>
              </button>
            </div>
            <div class="guide-step">
              <span class="guide-step-num">3</span>
              <div class="guide-step-title">上传 CGATS 拟合</div>
              <div class="guide-step-desc">自动执行三层拟合与 LOOCV 交叉验证，全链路软打样与分色立即生效。</div>
              <button class="btn btn-sm btn-primary" id="fw-guide-fit" type="button">
                ${icon("activity")}<span>拟合 / 更新飞轮</span>
              </button>
            </div>
          </div>
        </div>
        ${renderActivePatchesCard()}
      `;
      stage.querySelector("#fw-guide-dl")?.addEventListener("click", downloadCalForm);
      stage.querySelector("#fw-guide-upload")?.addEventListener("click", () => {
        leftPanel.querySelector("#fw-file")?.click();
      });
      stage.querySelector("#fw-guide-fit")?.addEventListener("click", runFit);
      bindActivePatchHandlers(proc);
      return;
    }

    const histRows = (fwDoc.history || []).slice().reverse();

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("activity")}三层小样本生产闭环飞轮 · ${esc(proc.name)}</div>
            <div class="card-sub">当前激活 <strong>v${fwDoc.version}</strong> · ${fwDoc.n_unique} 个去重实测色块 · 更新于 ${esc(fwDoc.fitted_at)}</div>
          </div>
        </div>
        <div class="grid-4">
          <div class="kpi"><div class="kpi-label">纯 ICC 误差</div><div class="kpi-val">ΔE ${m.pure_icc_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.pure_icc_p95_de00 ?? "—"}</div></div>
          <div class="kpi"><div class="kpi-label">飞轮校准后</div><div class="kpi-val" style="color:var(--green)">ΔE ${m.after_flywheel_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.after_flywheel_p95_de00 ?? "—"}</div></div>
          <div class="kpi"><div class="kpi-label">LOOCV 留一验证</div><div class="kpi-val">${m.residual_loocv_mean_de00 != null ? `ΔE₀₀ ${m.residual_loocv_mean_de00}` : m.residual_loocv_rmse != null ? `RMSE ${m.residual_loocv_rmse}` : "—"}</div><div class="kpi-sub">${m.residual_loocv_rmse != null ? `Lab 分量 RMSE ${m.residual_loocv_rmse} · ` : ""}${esc(fwDoc.residual?.reason || "交叉验证已通过")}</div></div>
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
              <div class="card-sub">${tviMode === "delta" ? "相对基准 ICC 阶调偏移 Δφ（含 ISO 12647-2 ±4% 公差带）" : "1:1 等比真 45° 等效 ICC 输入传递曲线 φ(x)"}</div>
            </div>
            <div class="seg seg-compact" id="fw-tvi-mode">
              <button type="button" data-tvi-mode="transfer" class="${tviMode === "transfer" ? "active" : ""}">传递 φ(x)</button>
              <button type="button" data-tvi-mode="delta" class="${tviMode === "delta" ? "active" : ""}">偏移 Δφ</button>
            </div>
          </div>
          <canvas id="fw-tvi-canvas" style="width:100%;height:${tviH}px;display:block"></canvas>
          <div class="chart-resizer-y" id="fw-tvi-resizer" title="拖拽调整图表高度（双击恢复默认）"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">飞轮版本迭代历史（v1 → vN）</div></div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>版本</th><th>来源</th><th>新增 / 累计块数</th><th>纯 ICC ΔE00</th><th>飞轮后 ΔE00</th><th>LOOCV RMSE</th><th>时间</th></tr></thead>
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

      ${renderActivePatchesCard()}
    `;

    const cStair = stage.querySelector("#fw-stair-canvas");
    const cTvi = stage.querySelector("#fw-tvi-canvas");
    if (cStair) {
      const drawStair = () => drawFlywheelStairChart(cStair, m);
      drawStair();
      disposers.push(observeRedraw(cStair, drawStair));
      bindChartHeightResizer(stage.querySelector("#fw-stair-resizer"), cStair, {
        storageKey: "cw.fw.stairH",
        def: 270,
        min: 200,
        max: 440,
        onHeightChange: drawStair,
      });
    }
    if (cTvi) {
      const drawTvi = () => drawTviCurvesChart(cTvi, fwDoc.curves_1d, { mode: tviMode });
      drawTvi();
      disposers.push(observeRedraw(cTvi, drawTvi));
      bindChartHeightResizer(stage.querySelector("#fw-tvi-resizer"), cTvi, {
        storageKey: "cw.fw.tviH",
        def: 270,
        min: 200,
        max: 440,
        onHeightChange: drawTvi,
      });
      stage.querySelector("#fw-tvi-mode")?.addEventListener("click", (e) => {
        const btn = e.target.closest("button[data-tvi-mode]");
        if (!btn || btn.dataset.tviMode === tviMode) return;
        tviMode = btn.dataset.tviMode;
        renderStage();
      });
    }

    stage.querySelectorAll("tr[data-hist-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const h = histRows[Number(tr.dataset.histIdx)];
        if (!h) return;
        selectedHistVer = h.version;
        selectedPatchLabel = null;
        stage.querySelectorAll("tr[data-hist-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.histIdx) === Number(tr.dataset.histIdx))
        );
        stage.querySelectorAll("tr[data-patch-idx]").forEach((r) => r.classList.remove("is-selected"));
        setSelection({
          title: `飞轮版本 v${h.version}`,
          rows: [
            ["数据来源", h.source || "—"],
            ["新增色块", `+${h.added_patches}`],
            ["累计去重块数", String(h.total_unique_patches)],
            ["纯 ICC ΔE00", String(h.pure_icc_mean_de00 ?? "—")],
            ["飞轮后 ΔE00", String(h.after_flywheel_mean_de00 ?? "—")],
            ["LOOCV RMSE", String(h.residual_loocv_rmse ?? "—")],
            ["拟合时间", h.fitted_at || "—"],
          ],
        });
      });
    });

    bindActivePatchHandlers(proc);
  }

  function bindActivePatchHandlers(proc) {
    stage.querySelector("#fw-dl-active")?.addEventListener("click", () => {
      if (activeRec?.cgats_target) {
        downloadText(activeRec.cgats_target, `active-sampling-${proc.id}-${activeRec.count}p.cgats.txt`);
        toast("已下载主动采样 CGATS 目标单", "ok");
      }
    });

    const patches = activeRec?.patches || [];
    stage.querySelectorAll("tr[data-patch-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const p = patches[Number(tr.dataset.patchIdx)];
        if (!p) return;
        selectedPatchLabel = p.label;
        selectedHistVer = null;
        stage.querySelectorAll("tr[data-patch-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.patchIdx) === Number(tr.dataset.patchIdx))
        );
        stage.querySelectorAll("tr[data-hist-idx]").forEach((r) => r.classList.remove("is-selected"));
        const lab = Array.isArray(p.predicted_lab) && p.predicted_lab.length === 3 ? p.predicted_lab : null;
        if (lab) updateProbeLab(lab, `推荐色块 ${p.label}`);
        setSelection({
          title: `推荐色块 · ${p.label}`,
          rows: [
            ["设备通道值 (%)", (p.device || []).join(" / ")],
            ["总墨量 TAC", p.tac != null ? `${p.tac}%` : "—"],
            ["预测 D50 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
            ["不确定度 σ_ΔE", String(p.uncertainty_de ?? "—")],
          ],
          lab,
        });
      });
    });
  }

  await loadData();
  if (!ctx.isActive()) return;
  renderToolbar();
  renderLeftActions();
  renderLeft();
  renderStage();

  const unsub = subscribe(async (topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process") {
      activeRec = null;
      selectedHistVer = null;
      selectedPatchLabel = null;
      await loadData();
      if (ctx.isActive()) {
        renderToolbar();
        renderLeftActions();
        renderLeft();
        renderStage();
      }
    }
  });
  return () => { unsub(); clearDisposers(); };
}
