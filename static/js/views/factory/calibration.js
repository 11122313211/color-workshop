/* 工厂生产 ③：机台校准（三步向导：下载 28 块样张 → 上传测色文件 → 一键生效与补测推荐） */

import { apiDelete, apiGet, apiPost } from "../../api.js";
import {
  bindDisclosures,
  confirmDanger,
  disclosure,
  downloadText,
  emptyState,
  esc,
  labToCss,
  popover,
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
import { workspaceCache } from "../../workspace-cache.js";

export async function renderFactoryCalibrationView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const store = workspaceCache.calibration;
  const form = store.form;

  let fwDoc = null;
  let sessions = [];
  let selectedPatchLabel = null;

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
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start">
        <span class="badge ${fwDoc?.active ? "badge-green" : "badge-muted"}">
          ${fwDoc?.active ? `当前已校准 v${fwDoc.version}（${fwDoc.n_unique} 块）` : "当前使用标准 ICC（未校准）"}
        </span>
      </div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="fw-dl-form" type="button" ${proc?.icc_meta?.device_space === "CMYK" ? "" : "disabled"}>
          ${icon("download")}<span>下载 28 块校准样张</span>
        </button>
        ${
          fwDoc?.active
            ? `<button class="btn btn-sm" id="fw-go-diag" type="button">${icon("chart")}<span>实验室诊断图</span></button>`
            : ""
        }
        <button class="btn btn-sm" id="fw-more-menu" type="button" aria-expanded="false">
          <span>更多</span>${icon("chevronD")}
        </button>
      </div>
    `;

    toolbar.querySelector("#fw-dl-form")?.addEventListener("click", downloadCalForm);
    toolbar.querySelector("#fw-go-diag")?.addEventListener("click", () => navigate("#/lab/diagnostics"));

    const moreBtn = toolbar.querySelector("#fw-more-menu");
    moreBtn?.addEventListener("click", () => {
      const menu = document.createElement("div");
      menu.style.display = "flex";
      menu.style.flexDirection = "column";
      menu.style.gap = "4px";
      menu.innerHTML = `
        <button class="popover-menu-btn danger" id="fw-reset" type="button" ${fwDoc?.active ? "" : "disabled"}>
          ${icon("trash")}<span>重置为标准 ICC</span>
        </button>
      `;
      const pop = popover(moreBtn, menu, { placement: "bottom-end" });
      if (!pop) return;
      menu.querySelector("#fw-reset")?.addEventListener("click", async () => {
        pop.close({ restoreFocus: false });
        if (!fwDoc?.active) return;
        const ok = await confirmDanger({
          title: "重置机台校准？",
          message: `将清除「${proc?.name || "当前工艺"}」的 v${fwDoc.version} 实测校准数据，恢复为标准 ICC。`,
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
        ${icon("activity")}<span>应用机台校准</span>
      </button>
      <button class="btn btn-block" id="fw-active" type="button" ${proc ? "" : "disabled"}>
        ${icon("target")}<span>生成建议补测色块</span>
      </button>
    `;
    leftActions.querySelector("#fw-fit")?.addEventListener("click", runFit);
    leftActions.querySelector("#fw-active")?.addEventListener("click", runActiveSampling);
  }

  function renderLeft() {
    const dataHtml = `
      <div class="dropzone" id="fw-drop">
        <div style="font-size:12px;font-weight:600">${esc(store.cgatsFilename || "拖入分光光度计测色文件（CGATS）")}</div>
        <div style="font-size:11px;margin-top:2px">支持含 CMYK + Lab 列的控制条或 28 块校准样张测色文件</div>
        <input type="file" id="fw-file" accept=".txt,.cgats,.it8,.tsv,.csv" hidden>
      </div>

      <div class="field">
        <label for="fw-session">或选用已有测量记录</label>
        <select class="input" id="fw-session">
          <option value="">（使用上方上传的测色文件）</option>
          ${sessions
            .map(
              (s) => `<option value="${esc(s.id)}" ${form.session_id === s.id ? "selected" : ""}>${esc(s.instrument)} · ${esc(s.condition)}（有效 ${s.stats?.verified ?? 0} 块）</option>`
            )
            .join("")}
        </select>
      </div>
    `;

    const optHtml = `
      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="fw-merge" ${form.merge_existing ? "checked" : ""}>
        <span>累计合并历史测色数据（越测越准）</span>
      </label>
      <div class="grid-2" style="margin-top:8px">
        <div class="field"><label for="fw-n">建议补测块数</label><input class="input" type="number" min="4" max="32" id="fw-n" value="${form.n_patches}"></div>
        <div class="field"><label for="fw-tac">总墨量上限%</label><input class="input" type="number" min="180" max="400" step="10" id="fw-tac" value="${form.tac_limit}"></div>
      </div>
    `;

    leftPanel.innerHTML =
      disclosure("导入测色数据", dataHtml, true, "factory.cal.data") +
      disclosure("校准与补测设置", optHtml, false, "factory.cal.opts");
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
      if (f) {
        store.cgatsText = await f.text();
        store.cgatsFilename = f.name;
        form.session_id = "";
        renderLeft();
        renderStage();
      }
    });
    finp.addEventListener("change", async () => {
      const f = finp.files?.[0];
      if (f) {
        store.cgatsText = await f.text();
        store.cgatsFilename = f.name;
        form.session_id = "";
        renderLeft();
        renderStage();
      }
    });

    leftPanel.querySelector("#fw-session").addEventListener("change", (e) => { form.session_id = e.target.value; });
    leftPanel.querySelector("#fw-merge").addEventListener("change", (e) => { form.merge_existing = e.target.checked; });
    leftPanel.querySelector("#fw-n").addEventListener("change", (e) => { form.n_patches = Number(e.target.value) || 12; });
    leftPanel.querySelector("#fw-tac").addEventListener("change", (e) => { form.tac_limit = Number(e.target.value) || 300; });
  }

  async function runFit() {
    const proc = getActiveProcess();
    if (!proc) return;
    if (!form.session_id && !store.cgatsText.trim()) {
      toast("请先上传测色文件（CGATS）或选择已有测量记录", "warn");
      return;
    }
    const btn = leftActions?.querySelector("#fw-fit");
    if (btn) btn.disabled = true;
    try {
      fwDoc = await apiPost("/api/engine/flywheel/fit", {
        process_id: proc.id,
        session_id: form.session_id,
        cgats_text: form.session_id ? "" : store.cgatsText,
        residual_mode: form.residual_mode,
        merge_existing: form.merge_existing,
      });
      await refreshFlywheelStatus();
      toast(`机台校准已生效（v${fwDoc.version}，平均色差 ΔE00 ${fwDoc.metrics?.after_flywheel_mean_de00}）`, "ok");
      renderToolbar();
      renderLeftActions();
      renderStage();
    } catch (e) {
      toast(e.message || "机台校准拟合失败", "err");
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
      store.activeRec = await apiPost(`/api/engine/flywheel/${encodeURIComponent(proc.id)}/active-patches`, {
        n_patches: form.n_patches,
        tac_limit: form.tac_limit,
      });
      selectedPatchLabel = null;
      toast(`已生成 ${store.activeRec.count} 个建议补测色块`, "ok");
      renderStage();
    } catch (e) {
      toast(e.message || "生成补测色块失败", "err");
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
        toast("已下载 28 块校准样张文件", "ok");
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
      toast("已恢复为标准 ICC", "ok");
      renderToolbar();
      renderLeftActions();
      renderStage();
    } catch (e) {
      toast(e.message || "重置失败", "err");
    }
  }

  function renderActivePatchesCard() {
    const activeRec = store.activeRec;
    if (!activeRec) return "";
    const patches = activeRec.patches || [];
    return `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("target")}建议补测色块（${activeRec.count} 块）</div>
            <div class="card-sub">优先补测当前机台误差最不确定的色域区域（总墨量 ≤ ${activeRec.tac_limit ?? "—"}%）</div>
          </div>
          <button class="btn btn-sm btn-primary" id="fw-dl-active" type="button">${icon("download")}导出补测目标单</button>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>编号</th><th>色块</th><th>CMYK 网点（%）</th><th>总墨量 TAC</th><th>预测 Lab</th></tr></thead>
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

  function bindActivePatchHandlers(proc) {
    stage.querySelector("#fw-dl-active")?.addEventListener("click", () => {
      if (store.activeRec?.cgats_target) {
        downloadText(store.activeRec.cgats_target, `patch-target-${proc.id}-${store.activeRec.count}p.cgats.txt`);
        toast("已导出补测目标单", "ok");
      }
    });
    const patches = store.activeRec?.patches || [];
    stage.querySelectorAll("tr[data-patch-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const p = patches[Number(tr.dataset.patchIdx)];
        if (!p) return;
        selectedPatchLabel = p.label;
        stage.querySelectorAll("tr[data-patch-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.patchIdx) === Number(tr.dataset.patchIdx))
        );
        const lab = Array.isArray(p.predicted_lab) && p.predicted_lab.length === 3 ? p.predicted_lab : null;
        if (lab) updateProbeLab(lab, `补测色块 ${p.label}`);
        setSelection({
          title: `建议补测 · ${p.label}`,
          rows: [
            ["CMYK 网点 (%)", (p.device || []).join(" / ")],
            ["总墨量 TAC", p.tac != null ? `${p.tac}%` : "—"],
            ["预测 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
          ],
          lab,
        });
      });
    });
  }

  function renderStage() {
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "activity",
        title: "尚未导入印刷工艺 ICC",
        desc: "请先在「工艺库」导入印刷机 ICC 文件，再进行机台实测校准。",
        action: `<a class="btn btn-primary" href="#/factory/processes">前往工艺库导入</a>`,
      });
      return;
    }

    if (!fwDoc?.active) {
      stage.innerHTML = `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("activity")}机台实测校准向导 · ${esc(proc.name)}</div>
              <div class="card-sub">当实际印刷与理论 ICC 出现纸白或网点偏差时，只需 28 块实测数据即可修正全站软打样与分色</div>
            </div>
          </div>
          <div class="guide-steps">
            <div class="guide-step">
              <span class="guide-step-num">1</span>
              <div class="guide-step-title">下载 28 块校准样张</div>
              <div class="guide-step-desc">导出标准 28 色块校准参考文件，在目标印刷机上正常打样输出。</div>
              <button class="btn btn-sm" id="fw-guide-dl" type="button" ${proc.icc_meta?.device_space === "CMYK" ? "" : "disabled"}>
                ${icon("download")}<span>下载校准样张</span>
              </button>
            </div>
            <div class="guide-step">
              <span class="guide-step-num">2</span>
              <div class="guide-step-title">分光仪测量色块</div>
              <div class="guide-step-desc">用分光光度计测量样张色块并导出 CGATS 文件${store.cgatsFilename ? `（已选：${esc(store.cgatsFilename)}）` : ""}。</div>
              <button class="btn btn-sm" id="fw-guide-upload" type="button">
                ${icon("upload")}<span>选择测色文件</span>
              </button>
            </div>
            <div class="guide-step">
              <span class="guide-step-num">3</span>
              <div class="guide-step-title">一键校准全站生效</div>
              <div class="guide-step-desc">自动完成纸白、网点阶调与残差纠偏，软打样和分色立即按机台真实状态计算。</div>
              <button class="btn btn-sm btn-primary" id="fw-guide-fit" type="button">
                ${icon("activity")}<span>应用机台校准</span>
              </button>
            </div>
          </div>
        </div>
        ${renderActivePatchesCard()}
      `;
      stage.querySelector("#fw-guide-dl")?.addEventListener("click", downloadCalForm);
      stage.querySelector("#fw-guide-upload")?.addEventListener("click", () => leftPanel.querySelector("#fw-file")?.click());
      stage.querySelector("#fw-guide-fit")?.addEventListener("click", runFit);
      bindActivePatchHandlers(proc);
      return;
    }

    const m = fwDoc.metrics || {};
    const histRows = (fwDoc.history || []).slice().reverse();

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("activity")}机台校准已生效 · ${esc(proc.name)}</div>
            <div class="card-sub">当前版本 <strong>v${fwDoc.version}</strong> · 累计 ${fwDoc.n_unique} 块实测色块 · 更新于 ${esc(fwDoc.fitted_at)}</div>
          </div>
          <button class="btn btn-sm" id="fw-open-diag" type="button">${icon("chart")}<span>查看详细诊断曲线</span></button>
        </div>
        <div class="grid-3">
          <div class="kpi">
            <div class="kpi-label">校准前平均色差（标准 ICC）</div>
            <div class="kpi-val">ΔE ${m.pure_icc_mean_de00 ?? "—"}</div>
            <div class="kpi-sub">95% 分位 ΔE ${m.pure_icc_p95_de00 ?? "—"}</div>
          </div>
          <div class="kpi">
            <div class="kpi-label">校准后平均色差（当前生效）</div>
            <div class="kpi-val" style="color:var(--green)">ΔE ${m.after_flywheel_mean_de00 ?? "—"}</div>
            <div class="kpi-sub">95% 分位 ΔE ${m.after_flywheel_p95_de00 ?? "—"}</div>
          </div>
          <div class="kpi">
            <div class="kpi-label">纸白偏移修正</div>
            <div class="kpi-val">${fwDoc.scca?.white_shift_de00 != null ? `ΔE ${fwDoc.scca.white_shift_de00}` : "—"}</div>
            <div class="kpi-sub">软打样与分色已自动应用最新校准</div>
          </div>
        </div>
      </div>

      ${
        histRows.length
          ? `
        <div class="card">
          <div class="card-head"><div class="card-title">校准记录（v1 → v${fwDoc.version}）</div></div>
          <div class="table-wrap">
            <table class="tbl">
              <thead><tr><th>版本</th><th>新增 / 累计块数</th><th>校准前 ΔE00</th><th>校准后 ΔE00</th><th>更新时间</th></tr></thead>
              <tbody>
                ${histRows
                  .map(
                    (h) => `
                  <tr>
                    <td><span class="badge badge-blue">v${h.version}</span></td>
                    <td class="mono">+${h.added_patches} / ${h.total_unique_patches}</td>
                    <td class="mono">${h.pure_icc_mean_de00}</td>
                    <td class="mono" style="color:var(--green);font-weight:600">${h.after_flywheel_mean_de00}</td>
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

      ${renderActivePatchesCard()}
    `;

    stage.querySelector("#fw-open-diag")?.addEventListener("click", () => navigate("#/lab/diagnostics"));
    bindActivePatchHandlers(proc);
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
      store.activeRec = null;
      selectedPatchLabel = null;
      await loadData();
      if (ctx.isActive()) {
        renderToolbar();
        renderLeftActions();
        renderStage();
      }
    }
  });
  return () => { unsub(); };
}
