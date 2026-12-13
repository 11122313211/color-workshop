/* 可停靠 / 弹出画中画（Pop-out）浮动控件管理器：
 * - 默认停靠（Docked）在卡片普通流中，零遮挡任何表单/图表；
 * - 弹出后以 fixed z-index:45 定位在右下角（初始 340×280），支持：
 *   1) 标题栏指针拖拽（边界自动夹紧，永不跑出视口）；
 *   2) 右下角自由缩放（min 240×200，max 75vw × 75vh，自动触发 onResize 重绘 Canvas/WebGL）；
 *   3) 一键贴边最小化为胶囊（不遮挡工作区）与一键复位停靠。
 */

import { icon } from "./icons.js";
import { esc } from "./components.js";

const activeWidgets = new Map();

export function createDockableWidget({
  id,
  title,
  dockHost,
  bodyEl,
  defaultWidth = 360,
  defaultHeight = 300,
  onResize = null,
}) {
  if (!dockHost || !bodyEl) return null;
  if (activeWidgets.has(id)) {
    try { activeWidgets.get(id).destroy(); } catch (_) {}
  }

  const floatHost = document.getElementById("wb-float-host") || document.body;

  const shell = document.createElement("section");
  shell.className = "dock-widget is-docked";
  shell.dataset.widgetId = id;
  shell.innerHTML = `
    <header class="dock-widget-head">
      <span class="dock-widget-title">${esc(title)}</span>
      <div class="dock-widget-actions">
        <button class="icon-btn icon-btn-sm" type="button" data-act="minimize" title="最小化为贴边胶囊" hidden>${icon("minimize")}</button>
        <button class="icon-btn icon-btn-sm" type="button" data-act="toggle" title="弹出为可拖拽/缩放画中画">${icon("popout")}</button>
      </div>
    </header>
    <div class="dock-widget-body"></div>
    <div class="dock-widget-resizer" data-act="resize" title="拖拽缩放窗口" hidden></div>
  `;

  const head = shell.querySelector(".dock-widget-head");
  const bodySlot = shell.querySelector(".dock-widget-body");
  const btnToggle = shell.querySelector('[data-act="toggle"]');
  const btnMin = shell.querySelector('[data-act="minimize"]');
  const resizer = shell.querySelector('[data-act="resize"]');
  bodySlot.appendChild(bodyEl);
  dockHost.appendChild(shell);

  // 最小化胶囊（仅弹出且最小化时显示）
  const pill = document.createElement("button");
  pill.type = "button";
  pill.className = "float-pill";
  pill.hidden = true;
  pill.innerHTML = `${icon("popout")}<span>${esc(title)}</span>`;
  floatHost.appendChild(pill);

  let mode = "docked"; // "docked" | "floating" | "minimized"
  let pos = { x: null, y: null, w: defaultWidth, h: defaultHeight };

  function notifyResize() {
    if (typeof onResize === "function") {
      requestAnimationFrame(() => onResize());
    }
    window.dispatchEvent(new Event("resize"));
  }

  function clampPosition() {
    const maxW = Math.max(240, Math.floor(window.innerWidth * 0.75));
    const maxH = Math.max(200, Math.floor(window.innerHeight * 0.75));
    pos.w = Math.min(Math.max(240, pos.w), maxW);
    pos.h = Math.min(Math.max(200, pos.h), maxH);
    const maxX = Math.max(8, window.innerWidth - pos.w - 8);
    const maxY = Math.max(58, window.innerHeight - pos.h - 8);
    if (pos.x == null) pos.x = Math.max(8, window.innerWidth - pos.w - 20);
    if (pos.y == null) pos.y = Math.max(58, window.innerHeight - pos.h - 20);
    pos.x = Math.min(Math.max(8, pos.x), maxX);
    pos.y = Math.min(Math.max(58, pos.y), maxY);
    shell.style.left = `${pos.x}px`;
    shell.style.top = `${pos.y}px`;
    shell.style.width = `${pos.w}px`;
    shell.style.height = `${pos.h}px`;
  }

  function setFloating() {
    mode = "floating";
    shell.classList.remove("is-docked");
    shell.classList.add("is-floating");
    shell.hidden = false;
    pill.hidden = true;
    btnMin.hidden = false;
    resizer.hidden = false;
    btnToggle.title = "停靠回主工作区";
    btnToggle.innerHTML = icon("dock");
    floatHost.appendChild(shell);
    clampPosition();
    notifyResize();
  }

  function setDocked() {
    mode = "docked";
    shell.classList.remove("is-floating");
    shell.classList.add("is-docked");
    shell.hidden = false;
    pill.hidden = true;
    btnMin.hidden = true;
    resizer.hidden = true;
    shell.style.left = "";
    shell.style.top = "";
    shell.style.width = "";
    shell.style.height = "";
    btnToggle.title = "弹出为可拖拽/缩放画中画";
    btnToggle.innerHTML = icon("popout");
    dockHost.appendChild(shell);
    notifyResize();
  }

  function setMinimized() {
    if (mode !== "floating") return;
    mode = "minimized";
    shell.hidden = true;
    pill.hidden = false;
  }

  btnToggle.addEventListener("click", () => {
    if (mode === "docked") setFloating();
    else setDocked();
  });
  btnMin.addEventListener("click", setMinimized);
  pill.addEventListener("click", setFloating);

  // 标题栏拖拽移动（仅弹出态）
  head.addEventListener("pointerdown", (e) => {
    if (mode !== "floating" || e.target.closest("button")) return;
    e.preventDefault();
    head.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const origX = pos.x ?? 0;
    const origY = pos.y ?? 58;
    const onMove = (ev) => {
      pos.x = origX + (ev.clientX - startX);
      pos.y = origY + (ev.clientY - startY);
      clampPosition();
    };
    const onUp = () => {
      head.removeEventListener("pointermove", onMove);
      head.removeEventListener("pointerup", onUp);
      head.removeEventListener("pointercancel", onUp);
    };
    head.addEventListener("pointermove", onMove);
    head.addEventListener("pointerup", onUp);
    head.addEventListener("pointercancel", onUp);
  });

  // 右下角自由缩放（仅弹出态）
  resizer.addEventListener("pointerdown", (e) => {
    if (mode !== "floating") return;
    e.preventDefault();
    e.stopPropagation();
    resizer.setPointerCapture(e.pointerId);
    const startX = e.clientX;
    const startY = e.clientY;
    const origW = pos.w;
    const origH = pos.h;
    const onMove = (ev) => {
      pos.w = origW + (ev.clientX - startX);
      pos.h = origH + (ev.clientY - startY);
      clampPosition();
      notifyResize();
    };
    const onUp = () => {
      resizer.removeEventListener("pointermove", onMove);
      resizer.removeEventListener("pointerup", onUp);
      resizer.removeEventListener("pointercancel", onUp);
      notifyResize();
    };
    resizer.addEventListener("pointermove", onMove);
    resizer.addEventListener("pointerup", onUp);
    resizer.addEventListener("pointercancel", onUp);
  });

  const onWinResize = () => {
    if (mode === "floating") clampPosition();
  };
  window.addEventListener("resize", onWinResize);

  const api = {
    setFloating,
    setDocked,
    setMinimized,
    getMode: () => mode,
    destroy() {
      window.removeEventListener("resize", onWinResize);
      shell.remove();
      pill.remove();
      activeWidgets.delete(id);
    },
  };
  activeWidgets.set(id, api);
  return api;
}
