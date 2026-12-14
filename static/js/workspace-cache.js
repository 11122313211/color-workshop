/* 跨域共享工作区缓存：工厂生产 ↔ 色彩实验室无感延续当前测试图、目标色与分析结果 */

const DEFAULT_SPDS = ["D50", "D65", "FL11", "LED-B3", "LED-RGB1"];

/** 生成内置宽色域测试卡（灰阶 + 高饱和彩虹 + 肤色/品牌色），无需上传即可预览软打样 */
export function makeBuiltInTestChartB64() {
  const c = document.createElement("canvas");
  c.width = 480;
  c.height = 300;
  const ctx = c.getContext("2d");

  const bg = ctx.createLinearGradient(0, 0, 480, 0);
  bg.addColorStop(0, "#141414");
  bg.addColorStop(0.5, "#808080");
  bg.addColorStop(1, "#f5f5f5");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, 480, 64);

  const rain = ctx.createLinearGradient(0, 0, 480, 0);
  rain.addColorStop(0, "#ff0000");
  rain.addColorStop(0.18, "#ffff00");
  rain.addColorStop(0.36, "#00ff00");
  rain.addColorStop(0.54, "#00ffff");
  rain.addColorStop(0.72, "#0000ff");
  rain.addColorStop(0.9, "#ff00ff");
  rain.addColorStop(1, "#ff0044");
  ctx.fillStyle = rain;
  ctx.fillRect(0, 64, 480, 92);

  const patches = [
    "#d8a48f", "#c5866f", "#8f5b49", "#e62325", "#ff6b00", "#ffd400",
    "#00a859", "#00a6d6", "#1d4ed8", "#7c3aed", "#374151", "#e5e7eb",
  ];
  const pw = 480 / 6;
  const ph = 72;
  patches.forEach((col, i) => {
    const colIdx = i % 6;
    const rowIdx = Math.floor(i / 6);
    ctx.fillStyle = col;
    ctx.fillRect(colIdx * pw, 156 + rowIdx * ph, pw, ph);
  });
  return c.toDataURL("image/png");
}

let builtInChartCache = "";

export function getDefaultTestChartB64() {
  if (!builtInChartCache && typeof document !== "undefined") {
    builtInChartCache = makeBuiltInTestChartB64();
  }
  return builtInChartCache;
}

export const workspaceCache = {
  /** 软打样与映射算法共用图像与参数 */
  softproof: {
    imageB64: "",
    imageName: "内置印刷测试卡.png",
    isBuiltIn: true,
    viewMode: "split", // "split" | "proof" | "oog"
    splitPct: 50,
    lastProof: null,
    lastProofProcessId: "",
    lastGmaCompare: null,
    lastGmaProcessId: "",
    form: {
      src_space: "dci-p3",
      src_vc: "display_srgb_d65",
      gma: "cam16_ucs",
      grid_size: 17,
      tac_limit: 300,
      oog_threshold_ucs: 3.0,
      use_flywheel: true,
      cube_mode: "softproof_rgb",
    },
  },

  /** 单色分色与黑版诊断共用目标色 + 专色核验会话 */
  separation: {
    form: {
      label: "中性灰 L50",
      L: 50.0,
      a: 0.0,
      b: 0.0,
      tac_limit: 280,
      gcr_strategy: "medium",
      tolerance: 1.5,
      method: "cie2000",
    },
    lastRecipe: null,
    lastManifold: null,
    selectedManifoldIdx: -1,
    lastSpot: null,
    lastSpotFile: null, // { name, bytes }
    spotSortKey: "delta_e",
    spotSortDir: "desc",
    spotOnlyOog: false,
  },

  /** 机台校准与实验室诊断共用校准状态 */
  calibration: {
    cgatsText: "",
    cgatsFilename: "",
    activeRec: null,
    tviMode: "transfer", // "transfer" | "delta"
    form: {
      session_id: "",
      residual_mode: "gpr",
      merge_existing: true,
      n_patches: 12,
      tac_limit: 300,
    },
  },

  /** 实验室专有缓存（色域、光谱、显示器、真图双盲 2AFC） */
  lab: {
    gamutMode: "xy",
    gamutLayout: "split", // "split" | "2d" | "3d"
    cieRefs: ["srgb", "dci-p3", "adobe-rgb", "rec2020"],
    cieView: null,
    gamutCache: new Map(),
    spectrumCache: null,
    dispCharMap: new Map(),
    spectralInfo: null,
    selectedSpds: new Set(DEFAULT_SPDS),
    btScene: "portrait",
    pairA: "cam16_ucs",
    pairB: "sgck",
    /** 真图双盲评测状态：每轮随机交换左右位置，投票后才揭晓算法 */
    blindRound: null,
  },
};

export function ensureSoftproofImage() {
  if (!workspaceCache.softproof.imageB64) {
    workspaceCache.softproof.imageB64 = getDefaultTestChartB64();
    workspaceCache.softproof.imageName = "内置印刷测试卡.png";
    workspaceCache.softproof.isBuiltIn = true;
  }
  return workspaceCache.softproof.imageB64;
}

export function resetSoftproofToBuiltIn() {
  workspaceCache.softproof.imageB64 = getDefaultTestChartB64();
  workspaceCache.softproof.imageName = "内置印刷测试卡.png";
  workspaceCache.softproof.isBuiltIn = true;
  workspaceCache.softproof.lastProof = null;
  workspaceCache.lab.blindRound = null;
}

export function setSoftproofImage(b64, name) {
  workspaceCache.softproof.imageB64 = b64;
  workspaceCache.softproof.imageName = name || "已上传图像";
  workspaceCache.softproof.isBuiltIn = false;
  workspaceCache.softproof.lastProof = null;
  workspaceCache.lab.blindRound = null;
}

export function resetDefaultSpds() {
  workspaceCache.lab.selectedSpds.clear();
  DEFAULT_SPDS.forEach((id) => workspaceCache.lab.selectedSpds.add(id));
}
