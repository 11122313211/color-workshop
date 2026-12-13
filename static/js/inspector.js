/* 右侧检查器：可弹出/停靠的实时色貌探针（CIECAM16 / CAM16-UCS / JzAzBz / Oklab）+ 软打样门禁 + 工艺飞轮摘要 */

import { esc, labToCss } from "./components.js";
import { createDockableWidget } from "./float-widget.js";
import { getActiveProcess, state, subscribe, updateProbeLab } from "./state.js";

let probeBody = null;
let statusCard = null;
let mounted = false;

function renderProbeBody() {
  if (!probeBody) return;
  const { label, lab, appearance } = state.probe;
  const cssCol = labToCss(lab);
  const cam = appearance?.cam16;
  const ucs = appearance?.cam16_ucs;
  const jz = appearance?.jzazbz;
  const ok = appearance?.oklab;
  const cmLab = appearance?.cross_media?.lab_d50_dst;

  probeBody.innerHTML = `
    <div class="row" style="margin-bottom:8px">
      <div class="swatch" style="background:${cssCol}" title="当前探针色"></div>
      <div style="min-width:0;flex:1">
        <div style="font-weight:600;font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(label || "焦点色")}</div>
        <div class="mono" style="color:var(--label-2);font-size:11px">D50 Lab [${lab.map((v) => Number(v).toFixed(1)).join(", ")}]</div>
      </div>
    </div>

    <div class="row" style="gap:4px;margin-bottom:8px">
      <input class="input" type="number" step="0.5" min="0" max="100" data-p="0" value="${Number(lab[0]).toFixed(1)}" aria-label="探针 L*" title="L*">
      <input class="input" type="number" step="0.5" min="-128" max="128" data-p="1" value="${Number(lab[1]).toFixed(1)}" aria-label="探针 a*" title="a*">
      <input class="input" type="number" step="0.5" min="-128" max="128" data-p="2" value="${Number(lab[2]).toFixed(1)}" aria-label="探针 b*" title="b*">
    </div>

    <div class="sec-title">CIECAM16 色貌（${esc(appearance?.src_viewing?.illuminant || "D65")}）</div>
    <div class="probe-grid" style="margin-bottom:8px">
      <div class="probe-cell"><span>J 明度</span><strong>${cam ? cam.J.toFixed(1) : "—"}</strong></div>
      <div class="probe-cell"><span>C 彩度</span><strong>${cam ? cam.C.toFixed(1) : "—"}</strong></div>
      <div class="probe-cell"><span>h° 色相</span><strong>${cam ? cam.h.toFixed(1) : "—"}</strong></div>
      <div class="probe-cell"><span>Q 亮度</span><strong>${cam ? cam.Q.toFixed(1) : "—"}</strong></div>
      <div class="probe-cell"><span>M 视彩度</span><strong>${cam ? cam.M.toFixed(1) : "—"}</strong></div>
      <div class="probe-cell"><span>s 饱和度</span><strong>${cam ? cam.s.toFixed(1) : "—"}</strong></div>
    </div>

    <div class="sec-title">感知均匀空间 &amp; 跨媒介迁移</div>
    <div style="display:flex;flex-direction:column;gap:4px;font-size:11.5px;color:var(--label-2)">
      <div class="row" style="justify-content:space-between">
        <span>CAM16-UCS</span>
        <span class="mono">${ucs ? ucs.map((v) => v.toFixed(1)).join(", ") : "—"}</span>
      </div>
      <div class="row" style="justify-content:space-between">
        <span>JzAzBz</span>
        <span class="mono">${jz ? jz.map((v) => v.toFixed(3)).join(", ") : "—"}</span>
      </div>
      <div class="row" style="justify-content:space-between">
        <span>Oklab</span>
        <span class="mono">${ok ? ok.map((v) => v.toFixed(3)).join(", ") : "—"}</span>
      </div>
      <div class="row" style="justify-content:space-between">
        <span>灯箱迁移 Lab</span>
        <span class="mono">${cmLab ? cmLab.map((v) => v.toFixed(1)).join(", ") : "—"}</span>
      </div>
    </div>
  `;

  probeBody.querySelectorAll("input[data-p]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const next = [0, 1, 2].map((i) => Number(probeBody.querySelector(`input[data-p="${i}"]`).value) || 0);
      updateProbeLab(next, "手动探针");
    });
  });
}

function renderStatusCard() {
  if (!statusCard) return;
  const proc = getActiveProcess();
  const fw = state.flywheelStatus;
  const disp = state.activeDisplayStatus;

  const dispBadge =
    disp?.status === "ok"
      ? `<span class="badge badge-green">校准有效</span>`
      : disp?.status === "expiring"
      ? `<span class="badge badge-orange">即将到期</span>`
      : `<span class="badge badge-muted">${esc(disp?.status_label || "未登记显示器")}</span>`;

  const fwHtml =
    fw && fw.active
      ? `
        <div class="row" style="justify-content:space-between">
          <span>生产飞轮</span>
          <span class="badge badge-green">v${fw.version} · ${fw.n_unique} 块</span>
        </div>
        <div class="row" style="justify-content:space-between;font-size:11.5px;color:var(--label-2)">
          <span>误差收敛</span>
          <span class="mono">ΔE ${fw.metrics?.pure_icc_mean_de00 ?? "—"} → ${fw.metrics?.after_flywheel_mean_de00 ?? "—"}</span>
        </div>
      `
      : `
        <div class="row" style="justify-content:space-between">
          <span>生产飞轮</span>
          <span class="badge badge-muted">未启用（纯 ICC）</span>
        </div>
      `;

  statusCard.innerHTML = `
    <div class="card" style="padding:11px 12px">
      <div class="sec-title" style="margin-top:0">当前工艺上下文</div>
      ${
        proc
          ? `
            <div style="font-weight:600;margin-bottom:4px">${esc(proc.name)}</div>
            <div class="row-wrap" style="margin-bottom:8px">
              <span class="proc-chip">${esc(proc.icc_meta?.device_space || "")}</span>
              ${proc.paper ? `<span class="proc-chip">${esc(proc.paper)}</span>` : ""}
              ${proc.measurement_condition ? `<span class="proc-chip">${esc(proc.measurement_condition)}</span>` : ""}
            </div>
            <div style="display:flex;flex-direction:column;gap:5px">${fwHtml}</div>
          `
          : `<div style="color:var(--label-2);font-size:12px">尚未导入印刷工艺 ICC，请在「设备与光谱实验室」上传。</div>`
      }
    </div>

    <div class="card" style="padding:11px 12px">
      <div class="row" style="justify-content:space-between;margin-bottom:6px">
        <span class="sec-title" style="margin:0">软打样显示器门禁</span>
        ${dispBadge}
      </div>
      <div style="font-size:12px;color:var(--label-2)">
        ${esc(disp?.name || "未激活显示器档案")}
      </div>
      <div style="font-size:11.5px;color:var(--label-3);margin-top:3px">
        ${esc(disp?.message || "登记并校准显示器后可获得实测白点/亮度观察条件")}
      </div>
    </div>
  `;
}

export function mountRightInspector() {
  if (mounted) return;
  const host = document.getElementById("right-panel");
  if (!host) return;
  mounted = true;

  const dockSlot = document.createElement("div");
  host.appendChild(dockSlot);

  probeBody = document.createElement("div");
  createDockableWidget({
    id: "color-probe",
    title: "实时色貌探针（CIECAM16）",
    dockHost: dockSlot,
    bodyEl: probeBody,
    defaultWidth: 330,
    defaultHeight: 335,
  });

  statusCard = document.createElement("div");
  statusCard.style.display = "flex";
  statusCard.style.flexDirection = "column";
  statusCard.style.gap = "10px";
  host.appendChild(statusCard);

  renderProbeBody();
  renderStatusCard();

  subscribe((topic) => {
    if (topic === "probe" || topic === "viewing" || topic === "bootstrap") renderProbeBody();
    if (topic === "process" || topic === "flywheel" || topic === "displays" || topic === "bootstrap") {
      renderStatusCard();
    }
  });
}
