/* 色彩工坊入口：双工作域外壳（工厂生产 / 色彩实验室）、天头、二级任务栏、自适应侧栏与状态条 */

import { esc, openModal, popover } from "./components.js";
import { icon } from "./icons.js";
import { mountRightInspector } from "./inspector.js";
import { navigate, onRouteResolved, register, setActiveNav, startRouter } from "./router.js";
import {
  bootstrapState,
  getActiveProcess,
  getLastRouteForDomain,
  refreshDoctor,
  setActiveProcess,
  setDstViewing,
  state,
  subscribe,
} from "./state.js";
import {
  DOMAIN_META,
  DOMAIN_TABS,
  DST_VIEWING_LIST,
  formatDuration,
  formatRunPath,
} from "./terminology.js";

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

const LEFT_DEFAULT = 260;
const LEFT_MIN = 220;
const LEFT_MAX = 380;
const RIGHT_DEFAULT = 296;
const RIGHT_MIN = 260;
const RIGHT_MAX = 400;

const MQ_WIDE = window.matchMedia("(min-width: 1440px)");
const MQ_DESKTOP = window.matchMedia("(min-width: 900px)");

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
      // ≥900px 时左栏保持常驻可见，确保上传与主执行按钮无需寻找抽屉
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
  const name = String(p.name || "").trim();
  const paper = String(p.paper || "").trim();
  const space = String(p.icc_meta?.device_space || "").trim();
  const parts = [name];
  if (paper && !name.includes(paper)) parts.push(paper);
  if (space && !name.includes(space)) parts.push(space);
  return parts.join(" · ");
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
  const verdict = String(d.verdict || d.status || "PASS").toUpperCase();
  const verdictLabel = verdict === "PASS" ? "运行正常" : verdict === "WARN" ? "存在提醒" : "需排查异常";
  const html = `
    <div class="modal-head">
      <h3 class="modal-title" style="margin:0">系统环境自诊断</h3>
      <button class="btn btn-sm" type="button" data-doc-close>关闭</button>
    </div>
    <div style="display:flex;flex-direction:column;gap:8px">
      <div class="row" style="justify-content:space-between">
        <span>检测结论：<strong>${esc(verdictLabel)}</strong></span>
        <span class="mono" style="color:var(--label-2)">色彩工坊 v${esc(d.version || "0.15.0")}</span>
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

function renderDomainChrome(activeRoute = "") {
  const domain = state.domain === "lab" ? "lab" : "factory";
  const app = document.getElementById("wb-app");
  if (app) app.dataset.domain = domain;

  document.querySelectorAll("[data-domain-tab]").forEach((btn) => {
    const active = btn.dataset.domainTab === domain;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  const vcLabel = document.getElementById("global-vc-label");
  if (vcLabel) vcLabel.textContent = domain === "lab" ? "观色" : "灯光";

  const tabs = DOMAIN_TABS[domain] || DOMAIN_TABS.factory;
  const subnav = document.getElementById("wb-subnav");
  if (subnav) {
    subnav.innerHTML = `
      <div class="wb-subnav-tabs" role="navigation" aria-label="${esc(DOMAIN_META[domain].label)}任务导航">
        ${tabs
          .map(
            (t) => `<button class="wb-subnav-btn" type="button" data-route="${esc(t.route)}" title="${esc(t.title)}">
              ${icon(t.icon)}<span>${esc(t.label)}</span>
            </button>`
          )
          .join("")}
      </div>
      <div class="wb-subnav-hint">${esc(DOMAIN_META[domain].desc)}</div>
    `;
    subnav.querySelectorAll("[data-route]").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.route));
    });
  }

  const tabbar = document.getElementById("wb-tabbar");
  if (tabbar) {
    tabbar.innerHTML = tabs
      .map(
        (t) => `<button class="wb-tab-btn" type="button" data-route="${esc(t.route)}">
          ${icon(t.icon)}<span>${esc(t.label)}</span>
        </button>`
      )
      .join("");
    tabbar.querySelectorAll("[data-route]").forEach((btn) => {
      btn.addEventListener("click", () => navigate(btn.dataset.route));
    });
  }

  if (activeRoute) setActiveNav(activeRoute);
  syncHeaderControls();
  syncStatusBar();
}

function syncHeaderControls() {
  const procSel = document.getElementById("global-process-select");
  const vcSel = document.getElementById("global-vc-select");
  const domain = state.domain;

  if (procSel) {
    const activeList = state.processes.filter((p) => !p.is_archived);
    const cur = getActiveProcess();
    if (!activeList.length) {
      procSel.innerHTML = `<option value="">未导入印刷工艺</option><option value="__manage__">＋ 导入 / 管理工艺…</option>`;
    } else {
      procSel.innerHTML =
        activeList
          .map(
            (p) =>
              `<option value="${esc(p.id)}" ${cur && p.id === cur.id ? "selected" : ""}>${esc(formatProcessOption(p))}</option>`
          )
          .join("") + `<option value="__manage__">＋ 导入 / 管理工艺…</option>`;
    }
  }

  if (vcSel) {
    vcSel.innerHTML = DST_VIEWING_LIST.map(
      (v) =>
        `<option value="${esc(v.id)}" ${state.dstViewing === v.id ? "selected" : ""}>${esc(domain === "lab" ? v.short : v.factory)}</option>`
    ).join("");
    vcSel.value = state.dstViewing;
  }
}

function syncStatusBar() {
  const fwDot = document.getElementById("sb-fw-dot");
  const fwText = document.getElementById("sb-fw-text");
  const dispDot = document.getElementById("sb-disp-dot");
  const dispText = document.getElementById("sb-disp-text");
  const docDot = document.getElementById("doctor-dot");
  const lastRunEl = document.getElementById("sb-last-run");
  const isLab = state.domain === "lab";

  const fw = state.flywheelStatus;
  if (fwDot && fwText) {
    if (fw && fw.active) {
      fwDot.className = "sb-dot ok";
      fwText.textContent = isLab
        ? `三层校准 v${fw.version} · ${fw.n_unique} 块`
        : `机台已校准 v${fw.version} · ${fw.n_unique} 块`;
    } else {
      fwDot.className = "sb-dot";
      fwText.textContent = isLab ? "纯 ICC 基线" : "标准 ICC（未校准）";
    }
  }

  const disp = state.activeDisplayStatus;
  if (dispDot && dispText) {
    if (disp?.status === "ok") {
      dispDot.className = "sb-dot ok";
      dispText.textContent = "显示器 校准有效";
    } else if (disp?.status === "expiring") {
      dispDot.className = "sb-dot warn";
      dispText.textContent = "显示器 建议复校";
    } else {
      dispDot.className = "sb-dot";
      dispText.textContent = "显示器 未登记";
    }
  }

  if (docDot && state.doctor) {
    const ok = state.doctor.verdict === "PASS" || state.doctor.status === "pass" || state.doctor.ok === true;
    docDot.className = `status-dot ${ok ? "ok" : "warn"}`;
  }

  // 工厂模式隐藏开发耗时明细，仅实验室模式展示中文运算名称与耗时
  if (lastRunEl) {
    if (isLab && state.lastRun) {
      lastRunEl.hidden = false;
      const dur = formatDuration(state.lastRun.ms);
      const friendly = formatRunPath(state.lastRun.path);
      lastRunEl.textContent = `最近计算：${friendly} · ${dur}`;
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
      ? "建议复校"
      : disp?.status_label || "未登记";
  wrap.innerHTML = `
    <div class="row" style="justify-content:space-between;gap:8px">
      <strong style="font-size:12px">软打样显示器状态</strong>
      <span class="badge ${badgeClass}">${esc(badgeText)}</span>
    </div>
    <div style="font-size:12px;color:var(--label)">${esc(disp?.name || "尚未登记软打样显示器")}</div>
    <div style="font-size:11.5px;color:var(--label-2)">${esc(disp?.message || "登记并导入屏幕实测数据后，可监控亮度漂移并导出校色 3D LUT")}</div>
    <button class="btn btn-sm btn-block" type="button" data-go-display>前往实验室管理显示器</button>
  `;
  return wrap;
}

function bindStatusBarEvents() {
  document.getElementById("sb-flywheel")?.addEventListener("click", () => {
    navigate(state.domain === "lab" ? "#/lab/diagnostics" : "#/factory/calibration");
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
        navigate("#/lab/hardware?tab=display");
      });
    };

    dispBtn.addEventListener("mouseenter", () => openDispPop(false));
    dispBtn.addEventListener("focus", () => openDispPop(false));
    dispBtn.addEventListener("mouseleave", scheduleClose);
    dispBtn.addEventListener("click", () => openDispPop(true));
  }
}

function bindHeaderEvents() {
  document.querySelectorAll("[data-domain-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetDomain = btn.dataset.domainTab === "lab" ? "lab" : "factory";
      if (targetDomain === state.domain) return;
      navigate(getLastRouteForDomain(targetDomain));
    });
  });

  document.getElementById("global-process-select")?.addEventListener("change", (e) => {
    if (e.target.value === "__manage__") {
      syncHeaderControls();
      navigate("#/factory/processes");
      return;
    }
    setActiveProcess(e.target.value);
  });

  document.getElementById("global-vc-select")?.addEventListener("change", (e) => {
    setDstViewing(e.target.value);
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

// 工厂生产 4 视图
register("#/factory/softproof", lazyView(() => import("./views/factory/softproof.js"), "renderFactorySoftproofView"));
register("#/factory/separation", lazyView(() => import("./views/factory/separation.js"), "renderFactorySeparationView"));
register("#/factory/calibration", lazyView(() => import("./views/factory/calibration.js"), "renderFactoryCalibrationView"));
register("#/factory/processes", lazyView(() => import("./views/factory/processes.js"), "renderFactoryProcessesView"));

// 色彩实验室 4 视图
register("#/lab/gamut", lazyView(() => import("./views/lab/gamut.js"), "renderLabGamutView"));
register("#/lab/gma", lazyView(() => import("./views/lab/gma.js"), "renderLabGmaView"));
register("#/lab/diagnostics", lazyView(() => import("./views/lab/diagnostics.js"), "renderLabDiagnosticsView"));
register("#/lab/hardware", lazyView(() => import("./views/lab/hardware.js"), "renderLabHardwareView"));

onRouteResolved(({ route }) => {
  renderDomainChrome(route);
});

initTheme();
injectIcons();
initPanelWidths();
initPanelToggles();
bindHeaderEvents();
bindStatusBarEvents();
bindGlobalDragGuard();
mountRightInspector();
renderDomainChrome();

subscribe((topic) => {
  if (topic === "domain") {
    renderDomainChrome();
  }
  if (topic === "process" || topic === "viewing" || topic === "bootstrap" || topic === "all") {
    syncHeaderControls();
  }
  if (
    topic === "domain" ||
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
