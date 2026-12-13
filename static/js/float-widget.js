/* 可停靠 / 弹出画中画（Pop-out）浮动控件管理器（v0.15）：
 * - 活动范围严格限定在主区矩形（#wb-stage，排除天头/工具条/状态条/左右栏），侧栏开合或拖宽时自动夹紧；
 * - 多浮窗默认在主区右上角错开弹出，点击置顶（z-index 在 45–47 区间动态重排，永不压抽屉）；
 * - 支持八向缩放（n/s/e/w/ne/nw/se/sw）、边缘 12px 自动吸附、双击标题栏最大化主区、状态条托盘最小化；
 * - 停靠占位条（dock-placeholder）+ 父容器 .has-popped 类，3D 弹出后相邻色度图自动铺满；
 * - localStorage 持久化模式/位置/尺寸，键盘方向键移动与缩放、Esc 停靠，rAF 节流重绘，<768px 自动禁用弹出。
 */

import { esc } from "./components.js";
import { icon } from "./icons.js";

const STAGE_PAD = 8;
const DEFAULT_INSET = 16;
const CASCADE_STEP = 28;
const SNAP_DIST = 12;
const Z_BASE = 45;
const Z_SPAN = 3; // 45, 46, 47

const MQ_MOBILE = window.matchMedia("(max-width: 767px)");

const activeWidgets = new Map();
const floatOrder = []; // bottom -> top

function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v));
}

function bringToFront(rec) {
  const idx = floatOrder.indexOf(rec);
  if (idx >= 0) floatOrder.splice(idx, 1);
  floatOrder.push(rec);
  const baseIdx = Math.max(0, floatOrder.length - Z_SPAN);
  floatOrder.forEach((item, i) => {
    const z = Z_BASE + Math.max(0, i - baseIdx);
    item.shell.style.zIndex = String(z);
  });
}

function removeFromOrder(rec) {
  const idx = floatOrder.indexOf(rec);
  if (idx >= 0) {
    floatOrder.splice(idx, 1);
    const baseIdx = Math.max(0, floatOrder.length - Z_SPAN);
    floatOrder.forEach((item, i) => {
      const z = Z_BASE + Math.max(0, i - baseIdx);
      item.shell.style.zIndex = String(z);
    });
  }
}

function getStageBounds() {
  const stageEl = document.getElementById("wb-stage");
  const tbEl = document.getElementById("wb-toolbar");
  const r = stageEl
    ? stageEl.getBoundingClientRect()
    : { left: 0, top: 48, right: window.innerWidth, bottom: window.innerHeight - 24, width: window.innerWidth, height: window.innerHeight - 72 };
  const toolbarH = tbEl && !tbEl.hidden ? tbEl.getBoundingClientRect().height : 0;
  const left = r.left + STAGE_PAD;
  const right = Math.max(left + 220, r.right - STAGE_PAD);
  const top = r.top + toolbarH + STAGE_PAD;
  const bottom = Math.max(top + 96, r.bottom - STAGE_PAD);
  return {
    stageLeft: r.left,
    stageTop: r.top,
    toolbarH,
    left,
    top,
    right,
    bottom,
    width: Math.max(220, right - left),
    height: Math.max(96, bottom - top),
  };
}

function readSaved(id) {
  try {
    const raw = localStorage.getItem(`cw.float.${id}`);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    if (!obj || typeof obj !== "object") return null;
    return obj;
  } catch (_) {
    return null;
  }
}

function writeSaved(id, payload) {
  try {
    localStorage.setItem(`cw.float.${id}`, JSON.stringify(payload));
  } catch (_) {
    /* 存储受限时静默忽略 */
  }
}

const RESIZE_DIRS = [
  ["n", "向上缩放"],
  ["s", "向下缩放"],
  ["e", "向右缩放"],
  ["w", "向左缩放"],
  ["ne", "向右上缩放"],
  ["nw", "向左上缩放"],
  ["se", "向右下缩放"],
  ["sw", "向左下缩放"],
];

export function createDockableWidget({
  id,
  title,
  dockHost,
  bodyEl,
  defaultWidth = 360,
  defaultHeight = 300,
  onResize = null,
  compactBreakpoint = null,
  onModeChange = null,
}) {
  if (!dockHost || !bodyEl) return null;
  if (activeWidgets.has(id)) {
    try { activeWidgets.get(id).destroy(); } catch (_) {}
  }

  const floatHost = document.getElementById("wb-float-host") || document.body;
  const stageEl = document.getElementById("wb-stage");

  const minW = compactBreakpoint ? 220 : 240;
  const minH = compactBreakpoint ? 96 : 200;

  const shell = document.createElement("section");
  shell.className = "dock-widget is-docked";
  shell.dataset.widgetId = id;
  shell.innerHTML = `
    <header class="dock-widget-head" tabindex="0">
      <span class="dock-widget-title">${esc(title)}</span>
      <div class="dock-widget-actions">
        <button class="icon-btn icon-btn-sm" type="button" data-act="minimize" title="最小化到状态条托盘" aria-label="最小化到状态条托盘" hidden>${icon("minimize")}</button>
        <button class="icon-btn icon-btn-sm" type="button" data-act="maximize" title="最大化铺满主区" aria-label="最大化铺满主区" hidden>${icon("maximize")}</button>
        <button class="icon-btn icon-btn-sm" type="button" data-act="toggle" title="弹出为可拖拽/缩放画中画" aria-label="弹出为可拖拽/缩放画中画">${icon("popout")}</button>
      </div>
    </header>
    <div class="dock-widget-body"></div>
    ${RESIZE_DIRS.map(
      ([dir, label]) =>
        `<div class="dock-resize dock-resize-${dir}" data-resize-dir="${dir}" title="${label}" aria-hidden="true" hidden></div>`
    ).join("")}
  `;

  const head = shell.querySelector(".dock-widget-head");
  const bodySlot = shell.querySelector(".dock-widget-body");
  const btnMin = shell.querySelector('[data-act="minimize"]');
  const btnMax = shell.querySelector('[data-act="maximize"]');
  const btnToggle = shell.querySelector('[data-act="toggle"]');
  const resizeHandles = [...shell.querySelectorAll(".dock-resize")];

  bodySlot.appendChild(bodyEl);
  dockHost.appendChild(shell);

  // 弹出/最小化时留在原停靠槽的占位条
  const placeholder = document.createElement("button");
  placeholder.type = "button";
  placeholder.className = "dock-placeholder";
  placeholder.innerHTML = `${icon("dock")}<span>已弹出 · ${esc(title)} · 点击停靠</span>`;
  placeholder.addEventListener("click", () => setDocked());

  // 最小化时放在状态条 #wb-float-tray 内的托盘按钮
  const trayBtn = document.createElement("button");
  trayBtn.type = "button";
  trayBtn.className = "tray-btn";
  trayBtn.dataset.trayId = id;
  trayBtn.title = `恢复 ${title}`;
  trayBtn.setAttribute("aria-label", `恢复 ${title}`);
  trayBtn.innerHTML = `${icon("popout")}<span>${esc(title)}</span>`;
  trayBtn.addEventListener("click", () => setFloating());

  let mode = "docked"; // "docked" | "floating" | "minimized"
  let maximized = false;
  let preMax = null;
  let pos = {
    relX: null, // 相对 stageRect.left
    relY: null, // 相对 stageRect.top
    x: 0,
    y: 0,
    w: defaultWidth,
    h: defaultHeight,
  };

  const rec = { id, shell, getRect: () => ({ x: pos.x, y: pos.y, w: pos.effW || pos.w, h: pos.effH || pos.h }) };

  let resizeRafId = 0;
  function notifyResizeThrottled() {
    if (resizeRafId) return;
    resizeRafId = requestAnimationFrame(() => {
      resizeRafId = 0;
      if (typeof onResize === "function") onResize();
    });
  }

  function notifyResizeNow() {
    if (resizeRafId) {
      cancelAnimationFrame(resizeRafId);
      resizeRafId = 0;
    }
    requestAnimationFrame(() => {
      if (typeof onResize === "function") onResize();
      window.dispatchEvent(new Event("resize"));
    });
  }

  function persistState() {
    writeSaved(id, {
      mode,
      x: pos.relX,
      y: pos.relY,
      w: Math.round(pos.w),
      h: Math.round(pos.h),
    });
  }

  function syncCompactClass(w = pos.effW || pos.w, h = pos.effH || pos.h) {
    const isCompact =
      mode === "floating" &&
      !maximized &&
      Boolean(compactBreakpoint) &&
      (w < compactBreakpoint.w || h < compactBreakpoint.h);
    shell.classList.toggle("is-compact", isCompact);
  }

  function setResizeHandlesVisible(visible) {
    resizeHandles.forEach((h) => {
      h.hidden = !visible;
    });
  }

  function updatePoppedHost(popped) {
    if (popped) {
      if (!placeholder.isConnected && dockHost.isConnected) {
        dockHost.appendChild(placeholder);
      }
      if (dockHost.parentElement) dockHost.parentElement.classList.add("has-popped");
    } else {
      placeholder.remove();
      if (dockHost.parentElement) dockHost.parentElement.classList.remove("has-popped");
    }
  }

  function computeInitialOffset(bounds) {
    const others = floatOrder.filter((item) => item !== rec);
    const w = clamp(pos.w, minW, bounds.width);
    const h = clamp(pos.h, minH, bounds.height);
    const baseTop = bounds.stageTop + bounds.toolbarH + DEFAULT_INSET;
    const baseRight = bounds.right - (DEFAULT_INSET - STAGE_PAD);

    let candX = baseRight - w;
    let candY = baseTop;

    if (others.length > 0) {
      const otherRects = others.map((o) => o.getRect());
      const minOtherLeft = Math.min(...otherRects.map((r) => r.x));
      const maxOtherTop = Math.max(...otherRects.map((r) => r.y));
      // 优先放在已有浮窗左侧（完全不重叠）；空间不够则紧贴主区左沿并向下错开，保证双方均有大片可点击露边
      const sideBySideX = minOtherLeft - 12 - w;
      if (sideBySideX >= bounds.left) {
        candX = sideBySideX;
        candY = baseTop + Math.min(others.length, 4) * CASCADE_STEP;
      } else {
        candX = Math.max(bounds.left, minOtherLeft - Math.max(CASCADE_STEP, 64));
        candY = maxOtherTop + CASCADE_STEP;
      }
      // 避免与任意已有浮窗左上角重合
      for (let attempt = 0; attempt < 6; attempt++) {
        const collides = otherRects.some(
          (or) => Math.abs(or.x - candX) < 20 && Math.abs(or.y - candY) < 20
        );
        if (!collides) break;
        candX -= CASCADE_STEP;
        candY += CASCADE_STEP;
      }
    }

    candX = clamp(candX, bounds.left, Math.max(bounds.left, bounds.right - w));
    candY = clamp(candY, bounds.top, Math.max(bounds.top, bounds.bottom - h));
    pos.relX = candX - bounds.stageLeft;
    pos.relY = candY - bounds.stageTop;
  }

  function clampAndApply({ snap = false, snapDirs = null, avoidCollision = false } = {}) {
    const bounds = getStageBounds();

    if (maximized) {
      pos.x = bounds.left;
      pos.y = bounds.top;
      pos.effW = bounds.width;
      pos.effH = bounds.height;
      shell.style.left = `${Math.round(pos.x)}px`;
      shell.style.top = `${Math.round(pos.y)}px`;
      shell.style.width = `${Math.round(pos.effW)}px`;
      shell.style.height = `${Math.round(pos.effH)}px`;
      syncCompactClass(pos.effW, pos.effH);
      return;
    }

    const effW = clamp(pos.w, minW, bounds.width);
    const effH = clamp(pos.h, minH, bounds.height);

    if (pos.relX == null || pos.relY == null) {
      computeInitialOffset(bounds);
    }

    let x = bounds.stageLeft + pos.relX;
    let y = bounds.stageTop + pos.relY;

    if (avoidCollision) {
      const others = floatOrder.filter((item) => item !== rec).map((o) => o.getRect());
      const collides = others.some((or) => Math.abs(or.x - x) < 20 && Math.abs(or.y - y) < 20);
      if (collides) {
        computeInitialOffset(bounds);
        x = bounds.stageLeft + pos.relX;
        y = bounds.stageTop + pos.relY;
      }
    }

    const maxX = Math.max(bounds.left, bounds.right - effW);
    const maxY = Math.max(bounds.top, bounds.bottom - effH);
    x = clamp(x, bounds.left, maxX);
    y = clamp(y, bounds.top, maxY);

    let finalW = effW;
    let finalH = effH;
    if (snap) {
      if (!snapDirs) {
        // 拖动吸附
        if (Math.abs(x - bounds.left) <= SNAP_DIST) x = bounds.left;
        else if (Math.abs(x + finalW - bounds.right) <= SNAP_DIST) x = bounds.right - finalW;
        if (Math.abs(y - bounds.top) <= SNAP_DIST) y = bounds.top;
        else if (Math.abs(y + finalH - bounds.bottom) <= SNAP_DIST) y = bounds.bottom - finalH;
      } else {
        // 缩放边缘吸附
        if (snapDirs.includes("w") && Math.abs(x - bounds.left) <= SNAP_DIST) {
          finalW = Math.min(bounds.width, finalW + (x - bounds.left));
          x = bounds.left;
        }
        if (snapDirs.includes("e") && Math.abs(x + finalW - bounds.right) <= SNAP_DIST) {
          finalW = Math.min(bounds.width, bounds.right - x);
        }
        if (snapDirs.includes("n") && Math.abs(y - bounds.top) <= SNAP_DIST) {
          finalH = Math.min(bounds.height, finalH + (y - bounds.top));
          y = bounds.top;
        }
        if (snapDirs.includes("s") && Math.abs(y + finalH - bounds.bottom) <= SNAP_DIST) {
          finalH = Math.min(bounds.height, bounds.bottom - y);
        }
        pos.w = finalW;
        pos.h = finalH;
      }
      pos.relX = x - bounds.stageLeft;
      pos.relY = y - bounds.stageTop;
    }

    pos.x = x;
    pos.y = y;
    pos.effW = finalW;
    pos.effH = finalH;

    shell.style.left = `${Math.round(pos.x)}px`;
    shell.style.top = `${Math.round(pos.y)}px`;
    shell.style.width = `${Math.round(pos.effW)}px`;
    shell.style.height = `${Math.round(pos.effH)}px`;
    syncCompactClass(pos.effW, pos.effH);
  }

  function updateMaxButton() {
    btnMax.title = maximized ? "还原浮窗尺寸" : "最大化铺满主区";
    btnMax.setAttribute("aria-label", btnMax.title);
    btnMax.innerHTML = icon(maximized ? "restore" : "maximize");
  }

  function toggleMaximize() {
    if (mode !== "floating") return;
    if (!maximized) {
      preMax = { relX: pos.relX, relY: pos.relY, w: pos.w, h: pos.h };
      maximized = true;
      shell.classList.add("is-maximized");
      setResizeHandlesVisible(false);
    } else {
      maximized = false;
      shell.classList.remove("is-maximized");
      if (preMax) {
        pos.relX = preMax.relX;
        pos.relY = preMax.relY;
        pos.w = preMax.w;
        pos.h = preMax.h;
      }
      setResizeHandlesVisible(true);
    }
    updateMaxButton();
    clampAndApply();
    notifyResizeNow();
  }

  function setFloating({ persist = true } = {}) {
    if (MQ_MOBILE.matches) return;
    mode = "floating";
    shell.classList.remove("is-docked");
    shell.classList.add("is-floating");
    shell.hidden = false;
    trayBtn.remove();
    btnMin.hidden = false;
    btnMax.hidden = false;
    setResizeHandlesVisible(!maximized);
    btnToggle.title = "停靠回主工作区";
    btnToggle.setAttribute("aria-label", "停靠回主工作区");
    btnToggle.innerHTML = icon("dock");
    updateMaxButton();
    updatePoppedHost(true);
    floatHost.appendChild(shell);
    bringToFront(rec);
    clampAndApply({ avoidCollision: persist });
    if (persist) persistState();
    if (typeof onModeChange === "function") onModeChange(mode);
    notifyResizeNow();
  }

  function setDocked({ persist = true } = {}) {
    mode = "docked";
    maximized = false;
    preMax = null;
    removeFromOrder(rec);
    shell.classList.remove("is-floating", "is-maximized", "is-compact");
    shell.classList.add("is-docked");
    shell.hidden = false;
    trayBtn.remove();
    btnMin.hidden = true;
    btnMax.hidden = true;
    setResizeHandlesVisible(false);
    shell.style.left = "";
    shell.style.top = "";
    shell.style.width = "";
    shell.style.height = "";
    shell.style.zIndex = "";
    btnToggle.title = "弹出为可拖拽/缩放画中画";
    btnToggle.setAttribute("aria-label", "弹出为可拖拽/缩放画中画");
    btnToggle.innerHTML = icon("popout");
    updatePoppedHost(false);
    dockHost.appendChild(shell);
    if (persist) persistState();
    if (typeof onModeChange === "function") onModeChange(mode);
    notifyResizeNow();
  }

  function setMinimized({ persist = true } = {}) {
    if (MQ_MOBILE.matches) return;
    mode = "minimized";
    removeFromOrder(rec);
    shell.classList.remove("is-docked");
    shell.classList.add("is-floating");
    shell.hidden = true;
    floatHost.appendChild(shell);
    updatePoppedHost(true);
    const tray = document.getElementById("wb-float-tray");
    if (tray && !trayBtn.isConnected) {
      tray.appendChild(trayBtn);
    }
    if (persist) persistState();
    if (typeof onModeChange === "function") onModeChange(mode);
    notifyResizeNow();
  }

  // 点击任意区域置顶
  shell.addEventListener("pointerdown", () => {
    if (mode === "floating") bringToFront(rec);
  });

  btnToggle.addEventListener("click", () => {
    if (mode === "docked") setFloating();
    else setDocked();
  });
  btnMin.addEventListener("click", () => setMinimized());
  btnMax.addEventListener("click", toggleMaximize);

  // 双击标题栏最大化/还原
  head.addEventListener("dblclick", (e) => {
    if (mode !== "floating" || e.target.closest("button")) return;
    e.preventDefault();
    toggleMaximize();
  });

  // 标题栏拖拽移动（仅弹出且非最大化）
  head.addEventListener("pointerdown", (e) => {
    if (mode !== "floating" || maximized || e.button !== 0 || e.target.closest("button")) return;
    e.preventDefault();
    bringToFront(rec);
    head.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const origRelX = pos.relX ?? 0;
    const origRelY = pos.relY ?? 0;
    let moved = false;

    const onMove = (ev) => {
      const dx = ev.clientX - startX;
      const dy = ev.clientY - startY;
      if (!moved && Math.hypot(dx, dy) < 3) return;
      moved = true;
      pos.relX = origRelX + dx;
      pos.relY = origRelY + dy;
      clampAndApply({ snap: false });
    };
    const onUp = () => {
      head.removeEventListener("pointermove", onMove);
      head.removeEventListener("pointerup", onUp);
      head.removeEventListener("pointercancel", onUp);
      if (moved) {
        clampAndApply({ snap: true });
        persistState();
      }
    };
    head.addEventListener("pointermove", onMove);
    head.addEventListener("pointerup", onUp);
    head.addEventListener("pointercancel", onUp);
  });

  // 八向缩放（四边 + 四角）
  resizeHandles.forEach((handle) => {
    const dir = handle.dataset.resizeDir;
    handle.addEventListener("pointerdown", (e) => {
      if (mode !== "floating" || maximized || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      bringToFront(rec);
      handle.setPointerCapture(e.pointerId);

      const bounds = getStageBounds();
      const startX = e.clientX;
      const startY = e.clientY;
      const origX = pos.x;
      const origY = pos.y;
      const origW = pos.effW || pos.w;
      const origH = pos.effH || pos.h;

      const onMove = (ev) => {
        const dx = ev.clientX - startX;
        const dy = ev.clientY - startY;
        let nextX = origX;
        let nextY = origY;
        let nextW = origW;
        let nextH = origH;

        if (dir.includes("e")) {
          nextW = clamp(origW + dx, minW, bounds.right - origX);
        }
        if (dir.includes("s")) {
          nextH = clamp(origH + dy, minH, bounds.bottom - origY);
        }
        if (dir.includes("w")) {
          const maxLeft = origX + origW - minW;
          nextX = clamp(origX + dx, bounds.left, maxLeft);
          nextW = origX + origW - nextX;
        }
        if (dir.includes("n")) {
          const maxTop = origY + origH - minH;
          nextY = clamp(origY + dy, bounds.top, maxTop);
          nextH = origY + origH - nextY;
        }

        pos.w = nextW;
        pos.h = nextH;
        pos.relX = nextX - bounds.stageLeft;
        pos.relY = nextY - bounds.stageTop;
        clampAndApply({ snap: false });
        notifyResizeThrottled();
      };

      const onUp = () => {
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", onUp);
        handle.removeEventListener("pointercancel", onUp);
        clampAndApply({ snap: true, snapDirs: dir });
        persistState();
        notifyResizeNow();
      };

      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onUp);
      handle.addEventListener("pointercancel", onUp);
    });
  });

  // 键盘操作：标题栏聚焦时方向键移动 / Shift+方向键调大小；浮窗内 Esc 停靠
  head.addEventListener("keydown", (e) => {
    if (mode !== "floating" || maximized) return;
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    const step = 10;
    if (e.shiftKey) {
      if (e.key === "ArrowRight") pos.w += step;
      if (e.key === "ArrowLeft") pos.w -= step;
      if (e.key === "ArrowDown") pos.h += step;
      if (e.key === "ArrowUp") pos.h -= step;
      clampAndApply();
      persistState();
      notifyResizeThrottled();
    } else {
      if (e.key === "ArrowRight") pos.relX = (pos.relX ?? 0) + step;
      if (e.key === "ArrowLeft") pos.relX = (pos.relX ?? 0) - step;
      if (e.key === "ArrowDown") pos.relY = (pos.relY ?? 0) + step;
      if (e.key === "ArrowUp") pos.relY = (pos.relY ?? 0) - step;
      clampAndApply();
      persistState();
    }
  });

  shell.addEventListener("keydown", (e) => {
    if (mode !== "floating") return;
    if (e.key === "Escape") {
      if (document.querySelector(".modal-mask, .wb-popover")) return;
      e.preventDefault();
      e.stopPropagation();
      setDocked();
    }
  });

  // 监听主区尺寸变化（侧栏开合/拖宽、窗口缩放）重新夹紧
  let stageRo = null;
  if (typeof ResizeObserver !== "undefined" && stageEl) {
    stageRo = new ResizeObserver(() => {
      if (mode === "floating") {
        clampAndApply();
        notifyResizeThrottled();
      }
    });
    stageRo.observe(stageEl);
  }

  const onWinResize = () => {
    if (mode === "floating") clampAndApply();
  };
  window.addEventListener("resize", onWinResize);

  // <768px 禁用弹出，强制停靠
  function syncMobileGuard() {
    if (MQ_MOBILE.matches) {
      btnToggle.hidden = true;
      if (mode !== "docked") setDocked({ persist: false });
    } else {
      btnToggle.hidden = false;
    }
  }
  MQ_MOBILE.addEventListener("change", syncMobileGuard);
  syncMobileGuard();

  // 从 localStorage 恢复上次模式/位置/尺寸
  if (!MQ_MOBILE.matches) {
    const saved = readSaved(id);
    if (saved) {
      if (Number.isFinite(saved.w)) pos.w = saved.w;
      if (Number.isFinite(saved.h)) pos.h = saved.h;
      if (Number.isFinite(saved.x)) pos.relX = saved.x;
      if (Number.isFinite(saved.y)) pos.relY = saved.y;
      if (saved.mode === "floating") {
        setFloating({ persist: false });
      } else if (saved.mode === "minimized") {
        setMinimized({ persist: false });
      }
    }
  }

  const api = {
    setFloating,
    setDocked,
    setMinimized,
    toggleMaximize,
    getMode: () => mode,
    isMaximized: () => maximized,
    destroy() {
      if (resizeRafId) cancelAnimationFrame(resizeRafId);
      if (stageRo) stageRo.disconnect();
      window.removeEventListener("resize", onWinResize);
      MQ_MOBILE.removeEventListener("change", syncMobileGuard);
      removeFromOrder(rec);
      updatePoppedHost(false);
      trayBtn.remove();
      shell.remove();
      activeWidgets.delete(id);
    },
  };
  activeWidgets.set(id, api);
  return api;
}
