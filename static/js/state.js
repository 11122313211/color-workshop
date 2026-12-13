/* 全局工作台上下文状态（工艺、飞轮状态、观察条件、实时色貌探针） */

import { apiGet, apiPost } from "./api.js";

const listeners = new Set();

export const state = {
  processes: [],
  activeProcessId: localStorage.getItem("cw.activeProcessId") || "",
  flywheelStatus: null,
  dstViewing: localStorage.getItem("cw.dstViewing") || "print_booth_d50",
  srcViewing: localStorage.getItem("cw.srcViewing") || "display_srgb_d65",
  displays: [],
  activeDisplayStatus: null,
  capabilities: null,
  doctor: null,
  lastRun: null,
  selection: null,
  /** 焦点色探针：{ label, lab: [L,a,b], appearance: {...} } */
  probe: {
    label: "中性灰 L50",
    lab: [50.0, 0.0, 0.0],
    appearance: null,
  },
};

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

export async function refreshProcesses({ keepSelection = true } = {}) {
  try {
    const list = await apiGet("/api/processes?include_archived=true");
    state.processes = Array.isArray(list) ? list : [];
    const cur = keepSelection
      ? state.processes.find((p) => p.id === state.activeProcessId && !p.is_archived)
      : null;
    if (!cur) {
      const firstActive = state.processes.find((p) => !p.is_archived) || state.processes[0];
      state.activeProcessId = firstActive ? firstActive.id : "";
      if (state.activeProcessId) localStorage.setItem("cw.activeProcessId", state.activeProcessId);
    }
  } catch (_) {
    state.processes = [];
  }
  await refreshFlywheelStatus();
  emit("process");
}

export async function setActiveProcess(pid) {
  if (state.activeProcessId === pid) return;
  state.activeProcessId = pid || "";
  if (pid) localStorage.setItem("cw.activeProcessId", pid);
  await refreshFlywheelStatus();
  emit("process");
}

export async function refreshFlywheelStatus() {
  const proc = getActiveProcess();
  if (!proc) {
    state.flywheelStatus = null;
    emit("flywheel");
    return null;
  }
  try {
    state.flywheelStatus = await apiGet(`/api/engine/flywheel/${encodeURIComponent(proc.id)}`);
  } catch (_) {
    state.flywheelStatus = null;
  }
  emit("flywheel");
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

export async function setDstViewing(vc) {
  state.dstViewing = vc || "print_booth_d50";
  localStorage.setItem("cw.dstViewing", state.dstViewing);
  await updateProbeLab(state.probe.lab, state.probe.label);
  emit("viewing");
}

let probeSeq = 0;
export async function updateProbeLab(lab, label = "") {
  if (!Array.isArray(lab) || lab.length !== 3) return;
  const clean = lab.map((v) => Number(v) || 0);
  state.probe.lab = clean;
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

export async function bootstrapState() {
  await Promise.all([
    refreshProcesses(),
    refreshDisplays(),
    apiGet("/api/engine/viewing-conditions")
      .then((c) => { state.capabilities = c; })
      .catch(() => {}),
    apiGet("/api/doctor")
      .then((d) => { state.doctor = d; })
      .catch(() => {}),
  ]);
  updateProbeLab(state.probe.lab, state.probe.label);
  emit("bootstrap");
}
