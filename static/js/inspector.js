/* 右侧检查器：可停靠/弹出的实时色貌探针（CIECAM16 / CAM16-UCS / JzAzBz / Oklab，支持迷你 HUD 模式）+ 选中项详情通道 */

import { esc, labToCss } from "./components.js";
import { createDockableWidget } from "./float-widget.js";
import { state, subscribe, updateProbeLab } from "./state.js";

let probeBody = null;
let detailCard = null;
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
  const labStr = lab.map((v) => Number(v).toFixed(1)).join(", ");

  probeBody.innerHTML = `
    <div class="probe-compact-row">
      <div class="swatch probe-compact-swatch" style="background:${cssCol}" title="${esc(label || "当前探针色")}"></div>
      <div class="probe-compact-meta">
        <div class="mono">Lab [${labStr}]</div>
        <div class="mono" style="color:var(--label-2)">J ${cam ? cam.J.toFixed(1) : "—"} · C ${cam ? cam.C.toFixed(1) : "—"} · h ${cam ? cam.h.toFixed(0) + "°" : "—"}</div>
      </div>
    </div>

    <div class="probe-full">
      <div class="row" style="margin-bottom:8px">
        <div class="swatch" style="background:${cssCol}" title="当前探针色"></div>
        <div style="min-width:0;flex:1">
          <div style="font-weight:600;font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(label || "焦点色")}</div>
          <div class="mono" style="color:var(--label-2);font-size:11px">D50 Lab [${labStr}]</div>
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
    </div>
  `;

  probeBody.querySelectorAll("input[data-p]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const next = [0, 1, 2].map((i) => Number(probeBody.querySelector(`input[data-p="${i}"]`).value) || 0);
      updateProbeLab(next, "手动探针");
    });
  });
}

function renderDetailCard() {
  if (!detailCard) return;
  const sel = state.selection;
  if (!sel) {
    detailCard.innerHTML = `
      <div class="sec-title" style="margin-top:0">选中项详情</div>
      <div class="inspector-detail-empty">在主区选中一项查看详情</div>
    `;
    return;
  }

  const hasLab = Array.isArray(sel.lab) && sel.lab.length === 3;
  const rowsHtml = (sel.rows || [])
    .map(
      ([k, v]) => `
        <tr>
          <th>${esc(k)}</th>
          <td class="mono">${esc(v)}</td>
        </tr>
      `
    )
    .join("");

  detailCard.innerHTML = `
    <div class="row" style="justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px">
      <div style="min-width:0">
        <div class="sec-title" style="margin-top:0">选中项详情</div>
        <div style="font-weight:600;font-size:12.5px;word-break:break-word">${esc(sel.title || "已选项")}</div>
      </div>
      ${
        hasLab
          ? `<div class="swatch" style="width:26px;height:26px;border-radius:6px;background:${labToCss(sel.lab)}" title="Lab [${sel.lab.map((v) => v.toFixed(1)).join(", ")}]"></div>`
          : ""
      }
    </div>
    ${
      rowsHtml
        ? `<table class="detail-tbl"><tbody>${rowsHtml}</tbody></table>`
        : ""
    }
    ${
      hasLab
        ? `<button class="btn btn-sm btn-block" id="detail-send-probe" type="button" style="margin-top:8px">送入探针</button>`
        : ""
    }
  `;

  detailCard.querySelector("#detail-send-probe")?.addEventListener("click", () => {
    if (sel.lab) updateProbeLab(sel.lab, sel.title || "选中项");
  });
}

export function mountRightInspector() {
  if (mounted) return;
  const host = document.getElementById("right-panel");
  if (!host) return;
  mounted = true;

  const dockSlot = document.createElement("div");
  dockSlot.id = "inspector-probe-slot";
  host.appendChild(dockSlot);

  probeBody = document.createElement("div");
  createDockableWidget({
    id: "color-probe",
    title: "实时色貌探针（CIECAM16）",
    dockHost: dockSlot,
    bodyEl: probeBody,
    defaultWidth: 320,
    defaultHeight: 300,
    compactBreakpoint: { w: 280, h: 240 },
  });

  detailCard = document.createElement("div");
  detailCard.id = "inspector-detail";
  detailCard.className = "card inspector-detail-card";
  host.appendChild(detailCard);

  renderProbeBody();
  renderDetailCard();

  subscribe((topic) => {
    if (topic === "probe" || topic === "viewing" || topic === "bootstrap") renderProbeBody();
    if (topic === "selection" || topic === "bootstrap") renderDetailCard();
  });
}
