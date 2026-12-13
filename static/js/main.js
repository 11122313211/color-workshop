/* 色彩工坊入口：天头上下文、可拖宽左右栏与图标轨、底部状态条、响应式抽屉、主题、自诊断与 4 工作区路由 */

import { esc, openModal, popover } from "./components.js";
import { icon } from "./icons.js";
import { mountRightInspector } from "./inspector.js";
import { navigate, register, startRouter } from "./router.js";
import {
  bootstrapState,
  getActiveProcess,
  refreshDoctor,
  setActiveProcess,
  setDstViewing,
  state,
  subscribe,
} from "./state.js";

function lazyView(loader, exportName) {
  let promise = null;
  return async (stage, leftPanel, params) => {
    if (!promise) promise = loader().then((mod) => mod[exportName]);
    const fn = await promise;
    return fn(stage, leftPanel, params);
  };
}

function readStorage(key, fallback = "") {
  try {
    const val = localStorage.getItem(key);
    return val != null ? val : fallback;
  } catch (_) {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch (_) {}
}

const LEFT_DEFAULT = 264;
const LEFT_MIN = 220;
const LEFT_MAX = 400;
const RIGHT_DEFAULT = 300;
const RIGHT_MIN = 260;
const RIGHT_MAX = 420;

const VC_OPTIONS = [
  ["print_booth_d50", "P1 灯箱 D50"],
  ["print_booth_p2", "P2 灯箱 500lx"],
  ["office_d65", "办公光 D65"],
  ["display_proof_d50", "软打样屏 D50"],
  ["display_srgb_d65", "设计屏 D65"],
];

const MQ_WIDE = window.matchMedia("(min-width: 1440px)");
const MQ_DESKTOP = window.matchMedia("(min-width: 1024px)");
const MQ_MOBILE = window.matchMedia("(max-width: 767px)");

function injectIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    el.innerHTML = icon(el.dataset.icon);
  });
}

function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v));
}

function initTheme() {
  const saved = readStorage("theme", "");
  const preferDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (preferDark ? "dark" : "light"));

  document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      writeStorage("theme", next);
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

function initPanelWidths() {
  const root = document.documentElement;
  const app = document.getElementById("wb-app");

  function setWidth(side, value, persist = false) {
    if (side === "left") {
      const w = Math.round(clamp(value, LEFT_MIN, LEFT_MAX));
      root.style.setProperty("--left-w", `${w}px`);
      if (persist) writeStorage("cw.leftW", String(w));
      return w;
    }
    const w = Math.round(clamp(value, RIGHT_MIN, RIGHT_MAX));
    root.style.setProperty("--right-w", `${w}px`);
    if (persist) writeStorage("cw.rightW", String(w));
    return w;
  }

  const savedLeft = Number(readStorage("cw.leftW", ""));
  if (Number.isFinite(savedLeft) && savedLeft >= LEFT_MIN) setWidth("left", savedLeft, false);
  const savedRight = Number(readStorage("cw.rightW", ""));
  if (Number.isFinite(savedRight) && savedRight >= RIGHT_MIN) setWidth("right", savedRight, false);

  let resizeRaf = 0;
  function scheduleResizeEvent() {
    if (resizeRaf) return;
    resizeRaf = requestAnimationFrame(() => {
      resizeRaf = 0;
      window.dispatchEvent(new Event("resize"));
    });
  }

  document.querySelectorAll(".wb-resizer[data-resize]").forEach((handle) => {
    const side = handle.dataset.resize;

    handle.addEventListener("dblclick", (e) => {
      e.preventDefault();
      const def = side === "left" ? LEFT_DEFAULT : RIGHT_DEFAULT;
      setWidth(side, def, true);
      window.dispatchEvent(new Event("resize"));
    });

    handle.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 24 : 10;
      const cur =
        parseFloat(getComputedStyle(root).getPropertyValue(side === "left" ? "--left-w" : "--right-w")) ||
        (side === "left" ? LEFT_DEFAULT : RIGHT_DEFAULT);
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        const delta = e.key === "ArrowRight" ? step : -step;
        setWidth(side, side === "left" ? cur + delta : cur - delta, true);
        window.dispatchEvent(new Event("resize"));
      } else if (e.key === "Home" || e.key === "Enter") {
        e.preventDefault();
        setWidth(side, side === "left" ? LEFT_DEFAULT : RIGHT_DEFAULT, true);
        window.dispatchEvent(new Event("resize"));
      }
    });

    handle.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      const startX = e.clientX;
      const startW =
        parseFloat(getComputedStyle(root).getPropertyValue(side === "left" ? "--left-w" : "--right-w")) ||
        (side === "left" ? LEFT_DEFAULT : RIGHT_DEFAULT);
      let currentW = startW;
      app?.classList.add("resizing");

      const onMove = (ev) => {
        const dx = ev.clientX - startX;
        currentW = setWidth(side, side === "left" ? startW + dx : startW - dx, false);
        scheduleResizeEvent();
      };
      const onUp = () => {
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", onUp);
        handle.removeEventListener("pointercancel", onUp);
        app?.classList.remove("resizing");
        setWidth(side, currentW, true);
        window.dispatchEvent(new Event("resize"));
      };
      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onUp);
      handle.addEventListener("pointercancel", onUp);
    });
  });
}

function initPanelToggles() {
  const app = document.getElementById("wb-app");
  const btnL = document.getElementById("btn-toggle-left");
  const btnR = document.getElementById("btn-toggle-right");
  const backdrop = document.getElementById("wb-drawer-backdrop");
  const railButtons = [...document.querySelectorAll(".wb-rail [data-rail]")];
  let activeRailTarget = "";

  const isLeftDrawerMode = () => !MQ_DESKTOP.matches;
  const isRightDrawerMode = () => !MQ_WIDE.matches;

  function syncAriaAndBackdrop() {
    const leftOpen = !app.classList.contains("left-collapsed");
    const rightOpen = !app.classList.contains("right-collapsed");
    btnL?.setAttribute("aria-expanded", String(leftOpen));
    btnR?.setAttribute("aria-expanded", String(rightOpen));

    const showBackdrop =
      (isLeftDrawerMode() && leftOpen) || (isRightDrawerMode() && rightOpen);
    if (backdrop) backdrop.hidden = !showBackdrop;

    railButtons.forEach((b) => {
      b.classList.toggle("active", isRightDrawerMode() && rightOpen && b.dataset.rail === activeRailTarget);
    });
  }

  function closeDrawers() {
    let changed = false;
    if (isLeftDrawerMode() && !app.classList.contains("left-collapsed")) {
      app.classList.add("left-collapsed");
      changed = true;
    }
    if (isRightDrawerMode() && !app.classList.contains("right-collapsed")) {
      app.classList.add("right-collapsed");
      changed = true;
    }
    if (changed) {
      activeRailTarget = "";
      syncAriaAndBackdrop();
    }
  }

  function applyBreakpointDefaults() {
    if (MQ_WIDE.matches) {
      app.classList.remove("left-collapsed", "right-collapsed");
    } else if (MQ_DESKTOP.matches) {
      app.classList.remove("left-collapsed");
      app.classList.add("right-collapsed");
    } else {
      app.classList.add("left-collapsed", "right-collapsed");
    }
    activeRailTarget = "";
    syncAriaAndBackdrop();
    window.dispatchEvent(new Event("resize"));
  }

  applyBreakpointDefaults();

  MQ_WIDE.addEventListener("change", applyBreakpointDefaults);
  MQ_DESKTOP.addEventListener("change", applyBreakpointDefaults);

  btnL?.addEventListener("click", () => {
    const collapsed = app.classList.toggle("left-collapsed");
    if (!collapsed && isLeftDrawerMode() && isRightDrawerMode()) {
      app.classList.add("right-collapsed");
    }
    syncAriaAndBackdrop();
    window.dispatchEvent(new Event("resize"));
  });

  btnR?.addEventListener("click", () => {
    const collapsed = app.classList.toggle("right-collapsed");
    if (!collapsed && isRightDrawerMode() && isLeftDrawerMode()) {
      app.classList.add("left-collapsed");
    }
    if (collapsed) activeRailTarget = "";
    syncAriaAndBackdrop();
    window.dispatchEvent(new Event("resize"));
  });

  railButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.rail;
      const rightOpen = !app.classList.contains("right-collapsed");
      if (rightOpen && activeRailTarget === target) {
        app.classList.add("right-collapsed");
        activeRailTarget = "";
        syncAriaAndBackdrop();
        return;
      }
      if (isLeftDrawerMode()) app.classList.add("left-collapsed");
      app.classList.remove("right-collapsed");
      activeRailTarget = target;
      syncAriaAndBackdrop();

      const rightPanel = document.getElementById("right-panel");
      const anchor =
        target === "detail"
          ? document.getElementById("inspector-detail")
          : document.getElementById("inspector-probe-slot") || rightPanel?.firstElementChild;
      if (anchor && typeof anchor.scrollIntoView === "function") {
        anchor.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });

  backdrop?.addEventListener("click", closeDrawers);

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && backdrop && !backdrop.hidden) {
      if (document.querySelector(".modal-mask, .wb-popover")) return;
      closeDrawers();
    }
  });

  window.addEventListener("hashchange", () => {
    if (isLeftDrawerMode()) closeDrawers();
  });
}

function formatProcessOption(p) {
  const parts = [
    p.name,
    p.icc_meta?.device_space,
    p.paper,
    p.measurement_condition,
  ].filter((v) => v && String(v).trim());
  return parts.join(" · ");
}

function formatRunPath(path) {
  const clean = String(path || "").replace(/^\/api\/(engine|recipes|qc)\/?/, "");
  return clean || path || "";
}

function formatDuration(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n)) return "";
  return n >= 1000 ? `${(n / 1000).toFixed(2)}s` : `${Math.round(n)}ms`;
}

const DOCTOR_CHECK_LABELS = {
  python: "Python 运行时",
  dependencies: "核心科学依赖",
  littlecms: "LittleCMS2 引擎",
  data_dir: "数据目录与磁盘",
  integrity: "数据完整性",
  external_tools: "可选外部工具",
};

async function openDoctorModal() {
  if (!state.doctor) {
    await refreshDoctor();
  }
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
        <span class="mono">v${esc(d.version || "0.15.0")}</span>
      </div>
      ${checks
        .map((c) => {
          const st = (c.status || "").toUpperCase();
          const cls = st === "PASS" ? "issue-ok" : st === "FAIL" ? "issue-err" : "issue-warn";
          const label = c.name || DOCTOR_CHECK_LABELS[c.id] || c.id || "检查项";
          return `<div class="issue ${cls}">
            <strong>${esc(label)}</strong><span>${esc(c.summary || "")}</span>
          </div>`;
        })
        .join("")}
    </div>
  `;
  const m = openModal(html);
  m.modal.querySelector("[data-doc-close]")?.addEventListener("click", () => m.close());
}

function syncHeaderControls() {
  const procSel = document.getElementById("global-process-select");
  const vcSel = document.getElementById("global-vc-select");

  if (procSel) {
    const activeList = state.processes.filter((p) => !p.is_archived);
    const cur = getActiveProcess();
    if (!activeList.length) {
      procSel.innerHTML = `<option value="">未导入工艺 ICC</option>`;
    } else {
      procSel.innerHTML = activeList
        .map(
          (p) =>
            `<option value="${esc(p.id)}" ${cur && p.id === cur.id ? "selected" : ""}>${esc(formatProcessOption(p))}</option>`
        )
        .join("");
    }
  }

  if (vcSel) vcSel.value = state.dstViewing;
}

function syncStatusBar() {
  const fwDot = document.getElementById("sb-fw-dot");
  const fwText = document.getElementById("sb-fw-text");
  const dispDot = document.getElementById("sb-disp-dot");
  const dispText = document.getElementById("sb-disp-text");
  const docDot = document.getElementById("doctor-dot");
  const lastRunEl = document.getElementById("sb-last-run");

  const fw = state.flywheelStatus;
  if (fwDot && fwText) {
    if (fw && fw.active) {
      fwDot.className = "sb-dot ok";
      fwText.textContent = `飞轮 v${fw.version} · ${fw.n_unique}块`;
    } else {
      fwDot.className = "sb-dot";
      fwText.textContent = "纯 ICC";
    }
  }

  const disp = state.activeDisplayStatus;
  if (dispDot && dispText) {
    if (disp?.status === "ok") {
      dispDot.className = "sb-dot ok";
      dispText.textContent = "显示器 ✓";
    } else if (disp?.status === "expiring") {
      dispDot.className = "sb-dot warn";
      dispText.textContent = "显示器 !";
    } else {
      dispDot.className = "sb-dot";
      dispText.textContent = "显示器 —";
    }
  }

  if (docDot && state.doctor) {
    const ok = state.doctor.verdict === "PASS" || state.doctor.status === "pass" || state.doctor.ok === true;
    docDot.className = `status-dot ${ok ? "ok" : "warn"}`;
  }

  if (lastRunEl) {
    if (state.lastRun) {
      lastRunEl.hidden = false;
      const dur = formatDuration(state.lastRun.ms);
      const shortPath = formatRunPath(state.lastRun.path);
      lastRunEl.textContent = `上次运算 ${dur}${shortPath ? ` · ${shortPath}` : ""}`;
    } else {
      lastRunEl.hidden = true;
    }
  }
}

function buildDisplayPopoverContent() {
  const disp = state.activeDisplayStatus;
  const wrap = document.createElement("div");
  wrap.className = "sb-pop-card";
  const badgeClass =
    disp?.status === "ok"
      ? "badge-green"
      : disp?.status === "expiring"
      ? "badge-orange"
      : "badge-muted";
  const badgeText =
    disp?.status === "ok"
      ? "校准有效"
      : disp?.status === "expiring"
      ? "即将到期"
      : disp?.status_label || "未登记";
  wrap.innerHTML = `
    <div class="row" style="justify-content:space-between;gap:8px">
      <strong style="font-size:12px">软打样显示器门禁</strong>
      <span class="badge ${badgeClass}">${esc(badgeText)}</span>
    </div>
    <div style="font-size:12px;color:var(--label)">${esc(disp?.name || "未激活显示器档案")}</div>
    <div style="font-size:11.5px;color:var(--label-2)">${esc(disp?.message || "登记并校准显示器后可获得实测白点/亮度观察条件")}</div>
    <button class="btn btn-sm btn-block" type="button" data-go-display>管理显示器档案</button>
  `;
  return wrap;
}

function bindStatusBarEvents() {
  document.getElementById("sb-flywheel")?.addEventListener("click", () => {
    navigate("#/flywheel");
  });

  document.getElementById("btn-doctor-status")?.addEventListener("click", openDoctorModal);

  const dispBtn = document.getElementById("sb-display");
  if (dispBtn) {
    let hoverPop = null;
    let closeTimer = null;
    let pinned = false;

    const clearTimer = () => {
      if (closeTimer) {
        clearTimeout(closeTimer);
        closeTimer = null;
      }
    };

    const scheduleClose = () => {
      if (pinned) return;
      clearTimer();
      closeTimer = setTimeout(() => {
        if (hoverPop) {
          hoverPop.close({ restoreFocus: false });
          hoverPop = null;
        }
      }, 160);
    };

    const openDispPop = (pin) => {
      clearTimer();
      if (hoverPop) {
        if (pin && pinned) {
          pinned = false;
          hoverPop.close({ restoreFocus: true });
          hoverPop = null;
          return;
        }
        pinned = pinned || pin;
        return;
      }
      pinned = pin;
      const content = buildDisplayPopoverContent();
      hoverPop = popover(dispBtn, content, {
        placement: "top-start",
        onClose: () => {
          hoverPop = null;
          pinned = false;
          clearTimer();
        },
      });
      if (!hoverPop) return;
      hoverPop.el.addEventListener("mouseenter", clearTimer);
      hoverPop.el.addEventListener("mouseleave", scheduleClose);
      content.querySelector("[data-go-display]")?.addEventListener("click", () => {
        hoverPop?.close({ restoreFocus: false });
        navigate("#/lab?tab=display");
      });
    };

    dispBtn.addEventListener("mouseenter", () => openDispPop(false));
    dispBtn.addEventListener("focus", () => openDispPop(false));
    dispBtn.addEventListener("mouseleave", scheduleClose);
    dispBtn.addEventListener("click", () => openDispPop(true));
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

  const ctxBtn = document.getElementById("btn-header-ctx");
  ctxBtn?.addEventListener("click", () => {
    const wrap = document.createElement("div");
    wrap.className = "wb-ctx-popover";
    const fw = state.flywheelStatus;
    const disp = state.activeDisplayStatus;
    const doc = state.doctor;
    const docOk = doc && (doc.verdict === "PASS" || doc.status === "pass" || doc.ok === true);

    wrap.innerHTML = `
      <div class="field">
        <label for="pop-vc-select">目标观色条件（CIECAM16）</label>
        <select id="pop-vc-select" class="input">
          ${VC_OPTIONS.map(
            ([val, label]) =>
              `<option value="${val}" ${state.dstViewing === val ? "selected" : ""}>${esc(label)}</option>`
          ).join("")}
        </select>
      </div>
      ${
        MQ_MOBILE.matches
          ? `
        <div class="popover-sep"></div>
        <button class="popover-menu-btn" type="button" data-ctx-act="flywheel">
          <span class="sb-dot ${fw?.active ? "ok" : ""}"></span>
          <span>${fw?.active ? `飞轮 v${fw.version} · ${fw.n_unique}块` : "飞轮：纯 ICC"}</span>
        </button>
        <button class="popover-menu-btn" type="button" data-ctx-act="display">
          <span class="sb-dot ${disp?.status === "ok" ? "ok" : disp?.status === "expiring" ? "warn" : ""}"></span>
          <span>显示器：${esc(disp?.name || disp?.status_label || "未登记")}</span>
        </button>
        <button class="popover-menu-btn" type="button" data-ctx-act="doctor">
          <span class="status-dot ${doc ? (docOk ? "ok" : "warn") : ""}"></span>
          <span>环境自诊断（${esc(doc?.verdict || doc?.status || "检查")}）</span>
        </button>
        ${
          state.lastRun
            ? `<div style="font-size:11px;color:var(--label-3);padding:2px 6px">上次运算 ${esc(formatDuration(state.lastRun.ms))} · ${esc(formatRunPath(state.lastRun.path))}</div>`
            : ""
        }
      `
          : ""
      }
    `;

    const pop = popover(ctxBtn, wrap, { placement: "bottom-end" });
    if (!pop) return;

    wrap.querySelector("#pop-vc-select")?.addEventListener("change", (e) => {
      setDstViewing(e.target.value);
    });
    wrap.querySelector('[data-ctx-act="flywheel"]')?.addEventListener("click", () => {
      pop.close({ restoreFocus: false });
      navigate("#/flywheel");
    });
    wrap.querySelector('[data-ctx-act="display"]')?.addEventListener("click", () => {
      pop.close({ restoreFocus: false });
      navigate("#/lab?tab=display");
    });
    wrap.querySelector('[data-ctx-act="doctor"]')?.addEventListener("click", () => {
      pop.close({ restoreFocus: false });
      openDoctorModal();
    });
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

function createSplashController() {
  window.__cwBootTakenOver = true;
  const el = document.getElementById("cw-splash");
  const statusEl = document.getElementById("cw-splash-status");
  const barEl = document.getElementById("cw-splash-bar");
  const trackEl = document.getElementById("cw-splash-track");
  const errBox = document.getElementById("cw-splash-error");
  const errMsgEl = document.getElementById("cw-splash-err-msg");
  const retryBtn = document.getElementById("cw-splash-retry");
  const offlineBtn = document.getElementById("cw-splash-offline");

  return {
    setStage(text, pct) {
      if (!el) return;
      el.classList.remove("is-error");
      if (errBox) errBox.hidden = true;
      if (trackEl) trackEl.hidden = false;
      if (statusEl && text) statusEl.textContent = text;
      if (barEl && Number.isFinite(pct)) barEl.style.width = `${clamp(pct, 6, 100)}%`;
    },
    showError(message, { onRetry, onOffline }) {
      if (!el) return;
      el.classList.add("is-error");
      if (trackEl) trackEl.hidden = true;
      if (statusEl) statusEl.textContent = "后端服务未连接";
      if (errMsgEl) errMsgEl.textContent = message || "无法连接本地服务，请确认后端已启动。";
      if (errBox) errBox.hidden = false;
      if (retryBtn) retryBtn.onclick = () => onRetry?.();
      if (offlineBtn) offlineBtn.onclick = () => onOffline?.();
    },
    dismiss() {
      if (!el || el.classList.contains("is-done")) return;
      if (barEl) barEl.style.width = "100%";
      if (statusEl) statusEl.textContent = "已就绪";
      el.classList.add("is-done");
      const cleanup = () => {
        el.remove();
        document.getElementById("cw-splash-style")?.remove();
      };
      el.addEventListener("transitionend", cleanup, { once: true });
      setTimeout(cleanup, 320);
    },
  };
}

register("#/bridge", lazyView(() => import("./views/bridge.js"), "renderBridgeView"));
register("#/separation", lazyView(() => import("./views/separation.js"), "renderSeparationView"));
register("#/flywheel", lazyView(() => import("./views/flywheel.js"), "renderFlywheelView"));
register("#/lab", lazyView(() => import("./views/lab.js"), "renderLabView"));

initTheme();
injectIcons();
initPanelWidths();
initPanelToggles();
bindHeaderEvents();
bindStatusBarEvents();
bindGlobalDragGuard();
mountRightInspector();
subscribe((topic) => {
  if (topic === "process" || topic === "viewing" || topic === "bootstrap" || topic === "all") {
    syncHeaderControls();
  }
  if (
    topic === "process" ||
    topic === "flywheel" ||
    topic === "displays" ||
    topic === "doctor" ||
    topic === "bootstrap" ||
    topic === "lastRun" ||
    topic === "all"
  ) {
    syncStatusBar();
  }
});

const splash = createSplashController();

async function bootApp() {
  const res = await bootstrapState({
    onStage: (text, pct) => splash.setStage(text, pct),
  });
  if (!res.ok) {
    splash.showError(res.error?.message || "无法连接本地后端服务，请检查启动终端。", {
      onRetry: () => {
        splash.setStage("正在重新连接本地色彩引擎…", 24);
        bootApp();
      },
      onOffline: async () => {
        syncHeaderControls();
        syncStatusBar();
        try {
          await startRouter();
        } finally {
          splash.dismiss();
        }
      },
    });
    return;
  }

  try {
    await startRouter();
  } finally {
    splash.dismiss();
  }
}

bootApp();
