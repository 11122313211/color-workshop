/* 双工作域 Hash 路由（工厂生产 #/factory/* · 色彩实验室 #/lab/*）
 * 完整兼容 v0.15 及更早版本旧路径自动重定向。
 */

import { closeAllModals, closeAllPopovers } from "./components.js";
import { clearSelection, rememberRouteForDomain, setDomain } from "./state.js";
import { domainFromRoute } from "./terminology.js";

const DEFAULT_ROUTE = "#/factory/softproof";

function resolveLegacyRedirect(rawHash, queryStr) {
  const params = new URLSearchParams(queryStr);
  const tab = params.get("tab") || "";
  const suffix = queryStr ? `?${queryStr}` : "";

  switch (rawHash) {
    case "#/bridge":
    case "#/files":
      return `#/factory/softproof${suffix}`;
    case "#/separation":
    case "#/recipes":
      return `#/factory/separation${suffix}`;
    case "#/flywheel":
    case "#/monitor":
      return `#/factory/calibration${suffix}`;
    case "#/processes":
      return `#/factory/processes${suffix}`;
    case "#/factory":
      return "#/factory/softproof";
    case "#/lab":
    case "#/tools": {
      if (tab === "display") return "#/lab/hardware?tab=display";
      if (tab === "spectral") return "#/lab/hardware?tab=spectral";
      if (tab === "2afc") return "#/lab/gma";
      return "#/lab/gamut";
    }
    default:
      return null;
  }
}

const routes = [];
let navToken = 0;
let activeController = null;
let activeCleanups = [];
let activeRouteCallback = null;

export function onRouteResolved(cb) {
  activeRouteCallback = cb;
}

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
  if (!hash) return;
  if (location.hash === hash) {
    resolve();
    return;
  }
  location.hash = hash;
}

async function resolve() {
  const myToken = ++navToken;
  runCleanups();
  closeAllPopovers();
  closeAllModals();
  clearSelection();

  const raw = location.hash || DEFAULT_ROUTE;
  const [rawHash, queryStr = ""] = raw.split("?");

  const redirected = resolveLegacyRedirect(rawHash, queryStr);
  if (redirected) {
    location.replace(redirected);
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
        navigate(DEFAULT_ROUTE);
        return;
      }

      const domain = domainFromRoute(rawHash);
      setDomain(domain);
      rememberRouteForDomain(domain, raw);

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
      params.route = rawHash;
      params.domain = domain;
      params.signal = controller.signal;
      params.isActive = isActive;
      params.onCleanup = onCleanup;
      params.leftPanel = leftPanel;
      params.toolbar = toolbar;
      params.leftActions = leftActions;

      if (typeof activeRouteCallback === "function") {
        activeRouteCallback({ route: rawHash, domain, query });
      }
      setActiveNav(rawHash);
      if (stageScroll) stageScroll.scrollTop = 0;
      else if (stage) stage.scrollTop = 0;
      const maybeDispose = await r.renderFn(stage, leftPanel, params);
      if (typeof maybeDispose === "function") onCleanup(maybeDispose);
      return;
    }
  }
  location.replace(DEFAULT_ROUTE);
}

export function setActiveNav(routeHash) {
  document.querySelectorAll("[data-route]").forEach((el) => {
    const active = el.dataset.route === routeHash;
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
