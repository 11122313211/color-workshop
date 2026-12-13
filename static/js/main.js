/* 色彩工坊 v0.14 入口：天头上下文联动、左右栏折叠/响应式抽屉、主题、自诊断与 4 大工作区路由 */

import { openModal, esc } from "./components.js";
import { icon } from "./icons.js";
import { mountRightInspector } from "./inspector.js";
import { navigate, register, startRouter } from "./router.js";
import {
  bootstrapState,
  getActiveProcess,
  setActiveProcess,
  setDstViewing,
  state,
  subscribe,
} from "./state.js";
import { renderBridgeView } from "./views/bridge.js";
import { renderFlywheelView } from "./views/flywheel.js";
import { renderLabView } from "./views/lab.js";
import { renderSeparationView } from "./views/separation.js";

function injectIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    el.innerHTML = icon(el.dataset.icon);
  });
}

function initTheme() {
  const saved = localStorage.getItem("theme");
  const preferDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (preferDark ? "dark" : "light"));

  document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      localStorage.setItem("theme", next);
      applyTheme(next);
    });
  });
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const iconEl = document.querySelector("#theme-btn [data-icon]");
  if (iconEl) iconEl.innerHTML = icon(theme === "dark" ? "sun" : "moon");
  window.dispatchEvent(new CustomEvent("themechange", { detail: { theme } }));
}

function initPanelToggles() {
  const app = document.getElementById("wb-app");
  const btnL = document.getElementById("btn-toggle-left");
  const btnR = document.getElementById("btn-toggle-right");
  const backdrop = document.getElementById("wb-drawer-backdrop");

  // 窄屏默认折叠右检查抽屉（防遮挡），宽屏 >=1280px 常驻普通流
  if (window.innerWidth < 1280) {
    app.classList.add("right-collapsed");
    btnR?.setAttribute("aria-expanded", "false");
  }
  if (window.innerWidth <= 860) {
    app.classList.add("left-collapsed");
    btnL?.setAttribute("aria-expanded", "false");
  }

  function syncBackdrop() {
    const isNarrow = window.innerWidth < 1280;
    const rightOpen = !app.classList.contains("right-collapsed");
    if (backdrop) backdrop.hidden = !(isNarrow && rightOpen);
  }

  btnL?.addEventListener("click", () => {
    const collapsed = app.classList.toggle("left-collapsed");
    btnL.setAttribute("aria-expanded", String(!collapsed));
    window.dispatchEvent(new Event("resize"));
  });

  btnR?.addEventListener("click", () => {
    const collapsed = app.classList.toggle("right-collapsed");
    btnR.setAttribute("aria-expanded", String(!collapsed));
    syncBackdrop();
    window.dispatchEvent(new Event("resize"));
  });

  backdrop?.addEventListener("click", () => {
    app.classList.add("right-collapsed");
    btnR?.setAttribute("aria-expanded", "false");
    syncBackdrop();
  });

  window.addEventListener("resize", syncBackdrop);
}

function syncHeaderControls() {
  const procSel = document.getElementById("global-process-select");
  const fwPill = document.getElementById("global-flywheel-pill");
  const vcSel = document.getElementById("global-vc-select");
  const docDot = document.getElementById("doctor-dot");

  if (procSel) {
    const activeList = state.processes.filter((p) => !p.is_archived);
    const cur = getActiveProcess();
    if (!activeList.length) {
      procSel.innerHTML = `<option value="">未导入工艺 ICC</option>`;
    } else {
      procSel.innerHTML = activeList
        .map(
          (p) =>
            `<option value="${esc(p.id)}" ${cur && p.id === cur.id ? "selected" : ""}>${esc(p.name)} (${esc(p.icc_meta?.device_space || "")})</option>`
        )
        .join("");
    }
  }

  if (fwPill) {
    const fw = state.flywheelStatus;
    if (fw && fw.active) {
      fwPill.className = "pill pill-green";
      fwPill.textContent = `飞轮 v${fw.version} · ${fw.n_unique}块`;
    } else {
      fwPill.className = "pill pill-muted";
      fwPill.textContent = "纯 ICC";
    }
  }

  if (vcSel) vcSel.value = state.dstViewing;

  if (docDot && state.doctor) {
    const ok = state.doctor.verdict === "PASS" || state.doctor.status === "pass" || state.doctor.ok === true;
    docDot.className = `status-dot ${ok ? "ok" : "warn"}`;
  }
}

function bindHeaderEvents() {
  document.querySelectorAll("[data-route]").forEach((btn) => {
    btn.addEventListener("click", () => navigate(btn.dataset.route));
  });

  document.getElementById("global-process-select")?.addEventListener("change", (e) => {
    setActiveProcess(e.target.value);
  });
  document.getElementById("global-vc-select")?.addEventListener("change", (e) => {
    setDstViewing(e.target.value);
  });

  document.getElementById("btn-doctor-status")?.addEventListener("click", () => {
    const d = state.doctor || {};
    const checks = Array.isArray(d.checks) ? d.checks : [];
    const html = `
      <div class="modal-head">
        <h3 class="modal-title" style="margin:0">色彩工坊环境自诊断</h3>
        <button class="btn btn-sm" type="button" data-doc-close>关闭</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <div class="row" style="justify-content:space-between">
          <span>状态：<strong>${esc(d.verdict || d.status || "unknown")}</strong></span>
          <span class="mono">v${esc(d.version || "0.14.0")}</span>
        </div>
        ${checks
          .map(
            (c) => `<div class="issue ${(c.status || "").toUpperCase() === "PASS" ? "issue-ok" : "issue-warn"}">
              <strong>${esc(c.name)}</strong><span>${esc(c.summary || c.detail || "")}</span>
            </div>`
          )
          .join("")}
      </div>
    `;
    const m = openModal(html);
    m.modal.querySelector("[data-doc-close]")?.addEventListener("click", () => m.close());
  });
}

function bindGlobalDragGuard() {
  ["dragover", "drop"].forEach((ev) => {
    window.addEventListener(ev, (e) => {
      if (e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files")) {
        if (!e.defaultPrevented) e.preventDefault();
      }
    });
  });
}

register("#/bridge", renderBridgeView);
register("#/separation", renderSeparationView);
register("#/flywheel", renderFlywheelView);
register("#/lab", renderLabView);

initTheme();
injectIcons();
initPanelToggles();
bindHeaderEvents();
bindGlobalDragGuard();
mountRightInspector();
subscribe(() => syncHeaderControls());

bootstrapState().then(() => {
  syncHeaderControls();
  startRouter();
});
