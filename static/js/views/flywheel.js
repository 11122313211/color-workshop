/* 工作区 ③：飞轮与校准闭环（三层 SCCA + 1D TVI + 4D GPR/TPS 增量校准 · 主动采样 · CGATS/会话接入） */

import { apiDelete, apiGet, apiPost } from "../api.js";
import { drawFlywheelStairChart, drawTviCurvesChart } from "../charts.js";
import { downloadText, emptyState, esc, labToCss, observeRedraw, toast } from "../components.js";
import { icon } from "../icons.js";
import { getActiveProcess, refreshFlywheelStatus, state, subscribe } from "../state.js";

export async function renderFlywheelView(stage, leftPanel, ctx) {
  let fwDoc = null;
  let sessions = [];
  let activeRec = null;
  let cgatsText = "";
  let cgatsFilename = "";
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

  function renderLeft() {
    const proc = getActiveProcess();
    leftPanel.innerHTML = `
      <div class="sec-title">实测数据接入（28–54 色块）</div>
      <div class="dropzone" id="fw-drop">
        <div style="font-size:12px;font-weight:600">${esc(cgatsFilename || "拖入或点击上传 CGATS.17 控制条")}</div>
        <div style="font-size:11px;margin-top:2px">支持含 CMYK_C..K + LAB 列或 28 块校准版标签</div>
        <input type="file" id="fw-file" accept=".txt,.cgats,.it8,.tsv,.csv" hidden>
      </div>

      <div class="field">
        <label>或选择已验证测量会话</label>
        <select class="input" id="fw-session">
          <option value="">（使用上传的 CGATS 文件）</option>
          ${sessions
            .map(
              (s) => `<option value="${esc(s.id)}" ${form.session_id === s.id ? "selected" : ""}>${esc(s.instrument)} · ${esc(s.condition)}（verified ${s.stats?.verified ?? 0}）</option>`
            )
            .join("")}
        </select>
      </div>

      <div class="sec-title">飞轮模型配置</div>
      <div class="field">
        <label>Layer 3 非线性残差模型</label>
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

      <button class="btn btn-primary btn-block" id="fw-fit" type="button" ${proc ? "" : "disabled"}>
        ${icon("activity")}<span>拟合 / 更新生产飞轮</span>
      </button>

      <div class="sec-title">主动采样（Kriging Believer）</div>
      <div class="grid-2">
        <div class="field"><label>推荐块数</label><input class="input" type="number" min="4" max="32" id="fw-n" value="${form.n_patches}"></div>
        <div class="field"><label>TAC 上限%</label><input class="input" type="number" min="180" max="400" step="10" id="fw-tac" value="${form.tac_limit}"></div>
      </div>
      <button class="btn btn-block" id="fw-active" type="button" ${proc ? "" : "disabled"}>
        ${icon("target")}<span>推荐下一批高信息量色块</span>
      </button>

      <div class="sec-title">标准样张与重置</div>
      <button class="btn btn-sm btn-block" id="fw-dl-form" type="button" ${proc?.icc_meta?.device_space === "CMYK" ? "" : "disabled"}>
        ${icon("download")}<span>下载 28 块校准样张参考 CGATS</span>
      </button>
      <button class="btn btn-sm btn-danger btn-block" id="fw-reset" type="button" ${fwDoc?.active ? "" : "disabled"}>
        ${icon("trash")}<span>重置飞轮（回退纯 ICC）</span>
      </button>
    `;

    const drop = leftPanel.querySelector("#fw-drop");
    const finp = leftPanel.querySelector("#fw-file");
    drop.addEventListener("click", () => finp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", async (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      const f = e.dataTransfer?.files?.[0];
      if (f) { cgatsText = await f.text(); cgatsFilename = f.name; form.session_id = ""; renderLeft(); }
    });
    finp.addEventListener("change", async () => {
      const f = finp.files?.[0];
      if (f) { cgatsText = await f.text(); cgatsFilename = f.name; form.session_id = ""; renderLeft(); }
    });

    leftPanel.querySelector("#fw-session").addEventListener("change", (e) => { form.session_id = e.target.value; });
    leftPanel.querySelector("#fw-mode").addEventListener("change", (e) => { form.residual_mode = e.target.value; });
    leftPanel.querySelector("#fw-merge").addEventListener("change", (e) => { form.merge_existing = e.target.checked; });
    leftPanel.querySelector("#fw-n").addEventListener("change", (e) => { form.n_patches = Number(e.target.value) || 12; });
    leftPanel.querySelector("#fw-tac").addEventListener("change", (e) => { form.tac_limit = Number(e.target.value) || 300; });

    leftPanel.querySelector("#fw-fit").addEventListener("click", runFit);
    leftPanel.querySelector("#fw-active").addEventListener("click", runActiveSampling);
    leftPanel.querySelector("#fw-dl-form").addEventListener("click", downloadCalForm);
    leftPanel.querySelector("#fw-reset").addEventListener("click", runReset);
  }

  async function runFit() {
    const proc = getActiveProcess();
    if (!proc) return;
    if (!form.session_id && !cgatsText.trim()) {
      toast("请先上传 CGATS.17 控制条文件或选择一个已验证测量会话", "warn");
      return;
    }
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
      renderLeft();
      renderStage();
    } catch (e) {
      toast(e.message || "飞轮拟合失败", "err");
    }
  }

  async function runActiveSampling() {
    const proc = getActiveProcess();
    if (!proc) return;
    try {
      activeRec = await apiPost(`/api/engine/flywheel/${encodeURIComponent(proc.id)}/active-patches`, {
        n_patches: form.n_patches,
        tac_limit: form.tac_limit,
      });
      toast(`已生成 ${activeRec.count} 个高不确定度增补色块`, "ok");
      renderStage();
    } catch (e) {
      toast(e.message || "主动采样失败", "err");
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
      toast("已重置飞轮并回退至纯 ICC 基线", "ok");
      renderLeft();
      renderStage();
    } catch (e) {
      toast(e.message || "重置失败", "err");
    }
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
    const layers = m.layers_active || {};

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("activity")}三层小样本生产闭环飞轮 · ${esc(proc.name)}</div>
            <div class="card-sub">
              ${
                active
                  ? `当前激活 <strong>v${fwDoc.version}</strong> · ${fwDoc.n_unique} 个去重实测色块 · 更新于 ${esc(fwDoc.fitted_at)}`
                  : "当前工艺处于纯 ICC 基线状态：上传 28–54 色块控制条即可驱动全链路实时闭环补偿"
              }
            </div>
          </div>
          <div class="row-wrap">
            <span class="badge ${layers.scca ? "badge-green" : "badge-muted"}">L1 SCCA</span>
            <span class="badge ${layers.curves_1d ? "badge-green" : "badge-muted"}">L2 1D TVI</span>
            <span class="badge ${layers.residual ? "badge-green" : "badge-muted"}">L3 ${esc((layers.residual_mode || "GPR").toUpperCase())}</span>
          </div>
        </div>

        ${
          active
            ? `
          <div class="grid-4">
            <div class="kpi"><div class="kpi-label">纯 ICC 误差</div><div class="kpi-val">ΔE ${m.pure_icc_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.pure_icc_p95_de00 ?? "—"}</div></div>
            <div class="kpi"><div class="kpi-label">飞轮校准后</div><div class="kpi-val" style="color:var(--green)">ΔE ${m.after_flywheel_mean_de00 ?? "—"}</div><div class="kpi-sub">P95 ${m.after_flywheel_p95_de00 ?? "—"}</div></div>
            <div class="kpi"><div class="kpi-label">LOOCV 留一 RMSE</div><div class="kpi-val">${m.residual_loocv_rmse ?? "—"}</div><div class="kpi-sub">${esc(fwDoc.residual?.reason || "交叉验证已通过")}</div></div>
            <div class="kpi"><div class="kpi-label">SCCA 纸白偏移</div><div class="kpi-val">${fwDoc.scca?.white_shift_de00 != null ? `ΔE ${fwDoc.scca.white_shift_de00}` : "—"}</div><div class="kpi-sub">黑位锚点 ${esc(fwDoc.scca?.black_source || "—")}</div></div>
          </div>
        `
            : `<div class="issue">提示：您可先点击左侧「下载 28 块校准样张参考 CGATS」，打印实测后回传即可一键启动飞轮。</div>`
        }
      </div>

      ${
        active
          ? `
        <div class="grid-2">
          <div class="card">
            <div class="card-head"><div class="card-title">三层误差阶梯收敛图</div></div>
            <canvas id="fw-stair-canvas" style="width:100%;height:220px;display:block"></canvas>
          </div>
          <div class="card">
            <div class="card-head"><div class="card-title">Layer 2 · 1D 通道有效网点（TVI）</div></div>
            <canvas id="fw-tvi-canvas" style="width:100%;height:220px;display:block"></canvas>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><div class="card-title">飞轮版本迭代历史（v1 → vN）</div></div>
          <div class="table-wrap">
            <table class="tbl">
              <thead><tr><th>版本</th><th>来源</th><th>新增 / 累计块数</th><th>纯 ICC ΔE00</th><th>飞轮后 ΔE00</th><th>LOOCV RMSE</th><th>时间</th></tr></thead>
              <tbody>
                ${(fwDoc.history || [])
                  .slice()
                  .reverse()
                  .map(
                    (h) => `
                  <tr>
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
          : ""
      }

      ${
        activeRec
          ? `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("target")}主动采样推荐增补色块（${activeRec.count} 块）</div>
              <div class="card-sub">平均后验不确定度 σ_ΔE = ${activeRec.mean_uncertainty_de} · 已满足 TAC ≤ ${activeRec.tac_limit ?? "—"}%</div>
            </div>
            <button class="btn btn-sm btn-primary" id="fw-dl-active" type="button">${icon("download")}导出 CGATS 测试目标单</button>
          </div>
          <div class="table-wrap">
            <table class="tbl">
              <thead><tr><th>编号</th><th>色块</th><th>设备值（%）</th><th>TAC</th><th>预测 Lab</th><th>不确定度 σ_ΔE</th></tr></thead>
              <tbody>
                ${(activeRec.patches || [])
                  .map(
                    (p) => `
                  <tr>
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
      `
          : ""
      }
    `;

    if (active) {
      const cStair = stage.querySelector("#fw-stair-canvas");
      const cTvi = stage.querySelector("#fw-tvi-canvas");
      if (cStair) {
        drawFlywheelStairChart(cStair, m);
        disposers.push(observeRedraw(cStair, () => drawFlywheelStairChart(cStair, m)));
      }
      if (cTvi) {
        drawTviCurvesChart(cTvi, fwDoc.curves_1d);
        disposers.push(observeRedraw(cTvi, () => drawTviCurvesChart(cTvi, fwDoc.curves_1d)));
      }
    }

    stage.querySelector("#fw-dl-active")?.addEventListener("click", () => {
      if (activeRec?.cgats_target) {
        downloadText(activeRec.cgats_target, `active-sampling-${proc.id}-${activeRec.count}p.cgats.txt`);
        toast("已下载主动采样 CGATS 目标单", "ok");
      }
    });
  }

  await loadData();
  if (!ctx.isActive()) return;
  renderLeft();
  renderStage();

  const unsub = subscribe(async (topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process") {
      activeRec = null;
      await loadData();
      if (ctx.isActive()) { renderLeft(); renderStage(); }
    }
  });
  return () => { unsub(); clearDisposers(); };
}
