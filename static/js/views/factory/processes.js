/* 工厂生产 ④：印刷工艺库（导入、切换、查看基本信息、归档与恢复印刷机 ICC） */

import { apiPost, apiUploadICC, fileToArrayBuffer } from "../../api.js";
import { bindDisclosures, disclosure, esc, popover, toast } from "../../components.js";
import { openProcessIccInspectModal } from "../../icc-inspector.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import {
  getActiveProcess,
  refreshProcesses,
  setActiveProcess,
  setSelection,
  state,
  subscribe,
} from "../../state.js";

export async function renderFactoryProcessesView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  let selectedProcId = null;

  if (toolbar) toolbar.hidden = true;

  function publishProcessSelection(p) {
    if (!p) return;
    const meta = p.icc_meta || {};
    setSelection({
      title: p.name,
      rows: [
        ["色彩空间", meta.device_space || "—"],
        ["通道数量", meta.channels != null ? String(meta.channels) : "—"],
        ["ICC 版本", meta.version || "—"],
        ["承印纸张", p.paper || "未填写"],
        ["测量条件", p.measurement_condition || "未登记"],
        ["档案状态", p.is_archived ? "已归档" : "正常使用"],
      ],
    });
  }

  function renderLeft() {
    const importHtml = `
      <div class="field"><label for="icc-name">工艺名称</label><input class="input" id="icc-name" placeholder="例如：海德堡四色 · 铜版纸 157g"></div>
      <div class="grid-2">
        <div class="field"><label for="icc-paper">纸张类型</label><input class="input" id="icc-paper" placeholder="铜版纸 / 哑粉纸"></div>
        <div class="field">
          <label for="icc-cond">测量条件</label>
          <select class="input" id="icc-cond">
            <option value="M1">M1 (D50 含 UV)</option>
            <option value="M0">M0 (标准 A 光源)</option>
            <option value="M2">M2 (滤除 UV)</option>
            <option value="">暂不登记</option>
          </select>
        </div>
      </div>
      <div class="dropzone" id="icc-drop">
        <div style="font-size:12px;font-weight:600">拖入或点击选择 .icc / .icm 文件</div>
        <div style="font-size:11px;margin-top:3px">导入后自动设为当前印刷工艺</div>
        <input type="file" id="icc-file" accept=".icc,.icm" hidden>
      </div>
    `;
    leftPanel.innerHTML = disclosure("导入印刷机 ICC", importHtml, true, "factory.proc.import");
    bindDisclosures(leftPanel);

    if (leftActions) {
      leftActions.hidden = false;
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="icc-pick-btn" type="button">
          ${icon("upload")}<span>选择 ICC 文件导入</span>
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
        leftPanel.querySelector("#icc-name").value = "";
        leftPanel.querySelector("#icc-paper").value = "";
        await refreshProcesses();
        await setActiveProcess(created.id);
        renderStage();
      } catch (e) {
        toast(e.message || "ICC 导入失败", "err");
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

  function renderStage() {
    const proc = getActiveProcess();
    const activeCount = state.processes.filter((p) => !p.is_archived).length;
    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("stack")}印刷工艺库（${activeCount} 项可用）</div>
            <div class="card-sub">选择当前用于软打样、分色与机台校准的印刷机 ICC；点击行查看详情</div>
          </div>
          ${
            proc
              ? `<button class="btn btn-sm" id="proc-go-gamut" type="button">${icon("cube")}<span>在实验室看 3D 色域</span></button>`
              : ""
          }
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>工艺名称</th><th>色彩空间</th><th>纸张与条件</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>
              ${
                state.processes.length
                  ? state.processes
                      .map(
                        (p) => `
                    <tr class="clickable ${p.id === proc?.id ? "is-best" : ""} ${selectedProcId === p.id ? "is-selected" : ""}" data-proc-row="${esc(p.id)}">
                      <td>
                        <strong>${esc(p.name)}</strong>
                        ${p.id === proc?.id ? ' <span class="badge badge-blue">当前使用</span>' : ""}
                      </td>
                      <td><span class="proc-chip">${esc(p.icc_meta?.device_space || "—")}</span></td>
                      <td>${esc(p.paper || "未填纸张")}${p.measurement_condition ? ` · ${esc(p.measurement_condition)}` : ""} · ICC v${esc(p.icc_meta?.version || "—")}</td>
                      <td>${p.is_archived ? '<span class="badge badge-muted">已归档</span>' : '<span class="badge badge-green">可用</span>'}</td>
                      <td>
                        <div class="row" style="gap:4px">
                          ${!p.is_archived && p.id !== proc?.id ? `<button class="btn btn-sm" data-sel-proc="${esc(p.id)}" type="button">设为当前</button>` : ""}
                          <button class="icon-btn icon-btn-sm" data-proc-menu="${esc(p.id)}" type="button" title="更多操作" aria-label="更多操作" aria-expanded="false">${icon("more")}</button>
                        </div>
                      </td>
                    </tr>
                  `
                      )
                      .join("")
                  : `<tr><td colspan="5" style="color:var(--label-2)">尚未导入任何工艺 ICC，请从左侧上传。</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    stage.querySelector("#proc-go-gamut")?.addEventListener("click", () => navigate("#/lab/gamut"));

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
        toast("已切换当前印刷工艺", "ok");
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
            ${icon("search")}<span>查看 ICC 信息</span>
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
            renderStage();
          } catch (e) {
            toast(e.message || "操作失败", "err");
          }
        });
      });
    });
  }

  renderLeft();
  renderStage();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process") renderStage();
  });
  return () => { unsub(); };
}
