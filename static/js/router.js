/* hash 路由：4 大色彩工程工作区（#/bridge · #/separation · #/flywheel · #/lab）
 * 兼容旧路径自动重定向（#/recipes → #/separation，#/files → #/bridge，#/processes → #/lab，#/monitor → #/flywheel，#/tools → #/lab）
 */

import { closeAllModals, closeAllPopovers } from "./components.js";
import { clearSelection } from "./state.js";

const LEGACY_REDIRECTS = {
  "#/recipes": "#/separation",
  "#/files": "#/bridge",
  "#/processes": "#/lab",
  "#/monitor": "#/flywheel",
  "#/tools": "#/lab",
};

const routes = [];
let navToken = 0;
let activeController = null;
let activeCleanups = [];

function runCleanups() {
  if (activeController) {
    try { activeController.abort(); } catch (_) {}
    activeController = null;
  }
  const fns = activeCleanups;
  activeCleanups = [];
  for (const fn of fns) {
    try { fn(); } catch (_) {}
  }
}

export function register(pattern, renderFn) {
  const keys = [];
  const regex = new RegExp(
    "^" +
      pattern.replace(/:[^/]+/g, (m) => {
        keys.push(m.slice(1));
        return "([^/]+)";
      }) +
      "$"
  );
  routes.push({ regex, keys, renderFn });
}

export function navigate(hash) {
  location.hash = hash;
}

async function resolve() {
  const myToken = ++navToken;
  runCleanups();
  closeAllPopovers();
  closeAllModals();
  clearSelection();

  const raw = location.hash || "#/bridge";
  const [rawHash, queryStr = ""] = raw.split("?");
  const firstSeg = "#/" + (rawHash.split("/")[1] || "bridge");
  if (LEGACY_REDIRECTS[firstSeg]) {
    const suffix = queryStr ? `?${queryStr}` : "";
    location.replace(LEGACY_REDIRECTS[firstSeg] + suffix);
    return;
  }

  const query = Object.fromEntries(new URLSearchParams(queryStr));
  const stageScroll = document.getElementById("wb-stage");
  const stage = document.getElementById("view");
  const leftPanel = document.getElementById("left-panel");
  const toolbar = document.getElementById("wb-toolbar");
  const leftActions = document.getElementById("left-actions");

  if (toolbar) {
    toolbar.innerHTML = "";
    toolbar.hidden = true;
  }
  if (leftActions) {
    leftActions.innerHTML = "";
    leftActions.hidden = true;
  }

  for (const r of routes) {
    const m = rawHash.match(r.regex);
    if (m) {
      const params = {};
      try {
        r.keys.forEach((k, i) => (params[k] = decodeURIComponent(m[i + 1])));
      } catch (_) {
        navigate("#/bridge");
        return;
      }
      const controller = new AbortController();
      activeController = controller;
      const isActive = () => myToken === navToken && !controller.signal.aborted;
      const onCleanup = (fn) => {
        if (typeof fn !== "function") return;
        if (!isActive()) {
          try { fn(); } catch (_) {}
          return;
        }
        activeCleanups.push(fn);
      };
      params.query = query;
      params.route = firstSeg;
      params.signal = controller.signal;
      params.isActive = isActive;
      params.onCleanup = onCleanup;
      params.leftPanel = leftPanel;
      params.toolbar = toolbar;
      params.leftActions = leftActions;

      setActiveNav(firstSeg);
      if (stageScroll) stageScroll.scrollTop = 0;
      else if (stage) stage.scrollTop = 0;
      const maybeDispose = await r.renderFn(stage, leftPanel, params);
      if (typeof maybeDispose === "function") onCleanup(maybeDispose);
      return;
    }
  }
  navigate("#/bridge");
}

function setActiveNav(hash) {
  document.querySelectorAll("[data-route]").forEach((el) => {
    const active = el.dataset.route === hash;
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
}

let routerStarted = false;

export function startRouter() {
  if (!routerStarted) {
    routerStarted = true;
    window.addEventListener("hashchange", resolve);
  }
  return resolve();
}
