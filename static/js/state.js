/* 全局工作台状态总线（工作域、工艺、机台校准状态、观察条件、实时取色/色貌探针） */

import { apiGet, apiPost } from "./api.js";
import { DOMAIN_META } from "./terminology.js";

const listeners = new Set();

function readStorage(key, fallback = "") {
  try {
    const val = localStorage.getItem(key);
    return val != null && val !== "" ? val : fallback;
  } catch (_) {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch (_) {
    /* 浏览器隐私/受限上下文静默降级 */
  }
}

const initialDomain = readStorage("cw.domain", "factory") === "lab" ? "lab" : "factory";

export const state = {
  domain: initialDomain, // "factory" | "lab"
  lastRouteByDomain: {
    factory: readStorage("cw.lastRoute.factory", DOMAIN_META.factory.defaultRoute),
    lab: readStorage("cw.lastRoute.lab", DOMAIN_META.lab.defaultRoute),
  },
  processes: [],
  activeProcessId: readStorage("cw.activeProcessId", ""),
  flywheelStatus: null,
  dstViewing: readStorage("cw.dstViewing", "print_booth_d50"),
  srcViewing: readStorage("cw.srcViewing", "display_srgb_d65"),
  displays: [],
  activeDisplayStatus: null,
  doctor: null,
  health: null,
  lastRun: null,
  selection: null,
  /** 焦点色探针：{ label, lab: [L,a,b], rgb255: [r,g,b]|null, rgbSpace: string|null, appearance: {...} } */
  probe: {
    label: "中性灰 L50",
    lab: [50.0, 0.0, 0.0],
    rgb255: null,
    rgbSpace: null,
    appearance: null,
  },
};

export function setDomain(nextDomain) {
  const clean = nextDomain === "lab" ? "lab" : "factory";
  if (state.domain === clean) return;
  state.domain = clean;
  writeStorage("cw.domain", clean);
  emit("domain");
}

export function rememberRouteForDomain(domain, fullHash) {
  const clean = domain === "lab" ? "lab" : "factory";
  if (!fullHash || !fullHash.startsWith("#/")) return;
  state.lastRouteByDomain[clean] = fullHash;
  writeStorage(`cw.lastRoute.${clean}`, fullHash);
}

export function getLastRouteForDomain(domain) {
  const clean = domain === "lab" ? "lab" : "factory";
  const saved = state.lastRouteByDomain[clean];
  if (saved && saved.startsWith(clean === "lab" ? "#/lab/" : "#/factory/")) {
    return saved;
  }
  return DOMAIN_META[clean].defaultRoute;
}

export function setLastRun(info) {
  state.lastRun = info || null;
  emit("lastRun");
}

export function setSelection(sel) {
  if (!sel || typeof sel !== "object") {
    clearSelection();
    return;
  }
  state.selection = {
    title: String(sel.title || ""),
    rows: Array.isArray(sel.rows) ? sel.rows : [],
    lab: Array.isArray(sel.lab) && sel.lab.length === 3 ? sel.lab.map((v) => Number(v) || 0) : null,
  };
  emit("selection");
}

export function clearSelection() {
  if (state.selection === null) return;
  state.selection = null;
  emit("selection");
}

if (typeof window !== "undefined") {
  window.addEventListener("cw:lastrun", (e) => {
    if (e.detail && typeof e.detail === "object") {
      setLastRun(e.detail);
    }
  });
}

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emit(topic = "all") {
  for (const fn of listeners) {
    try { fn(topic, state); } catch (_) {}
  }
}

export function getActiveProcess() {
  if (!state.processes.length) return null;
  return (
    state.processes.find((p) => p.id === state.activeProcessId && !p.is_archived) ||
    state.processes.find((p) => !p.is_archived) ||
    state.processes[0] ||
    null
  );
}

export async function refreshProcesses({ keepSelection = true, throwOnError = false, silent = false } = {}) {
  try {
    const list = await apiGet("/api/processes?include_archived=true");
    state.processes = Array.isArray(list) ? list : [];
    const cur = keepSelection
      ? state.processes.find((p) => p.id === state.activeProcessId && !p.is_archived)
      : null;
    if (!cur) {
      const firstActive = state.processes.find((p) => !p.is_archived) || state.processes[0];
      state.activeProcessId = firstActive ? firstActive.id : "";
      if (state.activeProcessId) writeStorage("cw.activeProcessId", state.activeProcessId);
    }
  } catch (err) {
    state.processes = [];
    if (throwOnError) throw err;
  }
  await refreshFlywheelStatus({ silent });
  if (!silent) emit("process");
}

export async function setActiveProcess(pid) {
  if (state.activeProcessId === pid) return;
  state.activeProcessId = pid || "";
  if (pid) writeStorage("cw.activeProcessId", pid);
  await refreshFlywheelStatus();
  emit("process");
}

export async function refreshFlywheelStatus({ silent = false } = {}) {
  const proc = getActiveProcess();
  if (!proc) {
    state.flywheelStatus = null;
    if (!silent) emit("flywheel");
    return null;
  }
  try {
    state.flywheelStatus = await apiGet(`/api/engine/flywheel/${encodeURIComponent(proc.id)}`);
  } catch (_) {
    state.flywheelStatus = null;
  }
  if (!silent) emit("flywheel");
  return state.flywheelStatus;
}

export async function refreshDisplays() {
  try {
    const [list, active] = await Promise.all([
      apiGet("/api/displays"),
      apiGet("/api/displays/active-status"),
    ]);
    state.displays = Array.isArray(list) ? list : [];
    state.activeDisplayStatus = active || null;
  } catch (_) {
    state.displays = [];
    state.activeDisplayStatus = null;
  }
  emit("displays");
}

export async function refreshDoctor() {
  try {
    state.doctor = await apiGet("/api/doctor");
  } catch (_) {
    state.doctor = null;
  }
  emit("doctor");
  return state.doctor;
}

export async function setDstViewing(vc) {
  state.dstViewing = vc || "print_booth_d50";
  writeStorage("cw.dstViewing", state.dstViewing);
  await updateProbeLab(state.probe.lab, state.probe.label);
  emit("viewing");
}

let probeSeq = 0;
export async function updateProbeLab(lab, label = "") {
  if (!Array.isArray(lab) || lab.length !== 3) return;
  const clean = lab.map((v) => Number(v) || 0);
  state.probe.lab = clean;
  state.probe.rgb255 = null;
  state.probe.rgbSpace = null;
  if (label) state.probe.label = label;
  const seq = ++probeSeq;
  try {
    const res = await apiPost("/api/engine/appearance", {
      lab_d50: clean,
      src_vc: state.srcViewing,
      dst_vc: state.dstViewing,
    });
    if (seq === probeSeq) {
      state.probe.appearance = res;
      emit("probe");
    }
  } catch (_) {
    if (seq === probeSeq) emit("probe");
  }
}

export async function updateProbeRgb(rgb01, rgbSpace = "srgb", label = "") {
  if (!Array.isArray(rgb01) || rgb01.length !== 3) return;
  const clean = rgb01.map((v) => Math.min(1, Math.max(0, Number(v) || 0)));
  state.probe.rgb255 = clean.map((v) => Math.round(v * 255));
  state.probe.rgbSpace = rgbSpace || "srgb";
  if (label) state.probe.label = label;
  const seq = ++probeSeq;
  try {
    const res = await apiPost("/api/engine/appearance", {
      rgb: clean,
      rgb_space: rgbSpace || "srgb",
      src_vc: state.srcViewing,
      dst_vc: state.dstViewing,
    });
    if (seq === probeSeq) {
      if (Array.isArray(res?.lab_d50) && res.lab_d50.length === 3) {
        state.probe.lab = res.lab_d50.map((v) => Number(v) || 0);
      }
      state.probe.appearance = res;
      emit("probe");
    }
  } catch (_) {
    if (seq === probeSeq) emit("probe");
  }
}

export async function bootstrapState({ onStage } = {}) {
  const report = (text, pct) => {
    if (typeof onStage === "function") {
      try { onStage(text, pct); } catch (_) {}
    }
  };

  report("连接本地色彩引擎…", 30);
  try {
    const health = await apiGet("/api/health");
    state.health = health || null;
    if (health && health.engine_ready === false) {
      report("正在预热色彩科学引擎…", 52);
    } else {
      report("载入印刷工艺库与观色条件…", 58);
    }
    await refreshProcesses({ throwOnError: true, silent: true });
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err : new Error("无法连接后端服务") };
  }

  refreshDisplays();
  refreshDoctor();
  updateProbeLab(state.probe.lab, state.probe.label);

  report("初始化工作台…", 85);
  emit("bootstrap");
  return { ok: true, error: null };
}
