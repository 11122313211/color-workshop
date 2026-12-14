/* 全站术语字典与双工作域导航配置（工厂生产 vs 色彩实验室）
 * 统一屏蔽后端英文枚举名、内部开发代号（M1/M3）与接口路径。
 */

export const DOMAIN_META = {
  factory: {
    id: "factory",
    label: "工厂生产",
    short: "工厂",
    desc: "标准印前流程：软打样、分色核验、机台校准与工艺库",
    defaultRoute: "#/factory/softproof",
  },
  lab: {
    id: "lab",
    label: "色彩实验室",
    short: "实验室",
    desc: "色彩科学分析：3D 色域、算法对比、黑版诊断与硬件特征化",
    defaultRoute: "#/lab/gamut",
  },
};

export const DOMAIN_TABS = {
  factory: [
    {
      route: "#/factory/softproof",
      label: "软打样",
      icon: "compare",
      title: "软打样预览、超色域警告与导出",
    },
    {
      route: "#/factory/separation",
      label: "分色与专色",
      icon: "sliders",
      title: "单色 CMYK 配方计算与专色表批量核验",
    },
    {
      route: "#/factory/calibration",
      label: "机台校准",
      icon: "activity",
      title: "28 块校准样张实测与一键纠偏",
    },
    {
      route: "#/factory/processes",
      label: "工艺库",
      icon: "stack",
      title: "印刷机与纸张 ICC 工艺档案管理",
    },
  ],
  lab: [
    {
      route: "#/lab/gamut",
      label: "色域与 ICC",
      icon: "cube",
      title: "CIE 色度图、3D 非凸色域与 ICC 标签检验",
    },
    {
      route: "#/lab/gma",
      label: "映射算法对比",
      icon: "compare",
      title: "4 种色域映射量化对照与真图双盲评测",
    },
    {
      route: "#/lab/diagnostics",
      label: "黑版与校准诊断",
      icon: "chart",
      title: "同色异谱黑版曲线（K-流形）、三层收敛与 TVI 诊断",
    },
    {
      route: "#/lab/hardware",
      label: "光源与显示器",
      icon: "sun",
      title: "CIE 15 标准光源光谱与显示器特征化漂移预测",
    },
  ],
};

export const DST_VIEWING_LIST = [
  { id: "print_booth_d50", factory: "标准灯箱 D50 · P1", lab: "ISO 3664 P1 灯箱（D50 · 2000lx）", short: "D50 灯箱 P1" },
  { id: "print_booth_p2", factory: "看样台 D50 · P2", lab: "ISO 3664 P2 灯箱（D50 · 500lx）", short: "D50 灯箱 P2" },
  { id: "office_d65", factory: "室内日光 D65", lab: "室内办公光（D65 · Average）", short: "办公光 D65" },
  { id: "display_proof_d50", factory: "软打样屏 D50", lab: "软打样显示器（D50 · Dim）", short: "打样屏 D50" },
  { id: "display_srgb_d65", factory: "设计显示器 D65", lab: "设计显示器（D65 · Dim）", short: "设计屏 D65" },
];

export const SRC_VIEWING_LIST = [
  { id: "display_srgb_d65", factory: "常规设计屏（D65）", lab: "设计显示器 D65 · Dim" },
  { id: "display_proof_d50", factory: "软打样屏（D50）", lab: "软打样屏 D50 · Dim" },
  { id: "office_d65", factory: "明亮办公光（D65）", lab: "办公环境 D65 · Average" },
  { id: "dark_cinema", factory: "暗室审片（D65）", lab: "暗室审片 D65 · Dark" },
];

export const SRC_SPACE_LIST = [
  { id: "srgb", factory: "sRGB（常见设计图 / 网页）", lab: "sRGB（IEC 61966-2-1）", short: "sRGB" },
  { id: "dci-p3", factory: "Display P3（苹果屏 / 广色域）", lab: "Display P3（D65 广色域）", short: "Display P3" },
  { id: "adobe-rgb", factory: "Adobe RGB（印刷摄影常用）", lab: "Adobe RGB (1998)", short: "Adobe RGB" },
  { id: "rec2020", factory: "Rec.2020（超广色域）", lab: "ITU-R BT.2020", short: "BT.2020" },
  { id: "pq-rec2020", factory: "HDR PQ（高动态广色域）", lab: "HDR PQ Rec.2020（JzAzBz 滚降）", short: "HDR PQ" },
];

export const GMA_LIST = [
  {
    id: "cam16_ucs",
    factoryLabel: "感知优先（推荐）",
    factoryDesc: "自然过渡、保护肤色与暗部层次，适合多数印刷样张",
    labLabel: "CAM16-UCS 感知映射",
    labDesc: "黑点滚降 + 肤色保护软膝，平滑压缩域外彩度",
  },
  {
    id: "sgck",
    factoryLabel: "阶调均衡",
    factoryDesc: "兼顾整体反差与暗调细节，适合风光与明暗跨度大的图",
    labLabel: "SGCK（CIE TC8-03）",
    labDesc: "S 型明度压缩 + 尖点焦心彩度映射",
  },
  {
    id: "cusp",
    factoryLabel: "饱和优先",
    factoryDesc: "尽量保住高饱和品牌色与包装色，层次压缩更直接",
    labLabel: "CUSP 尖点焦心压缩",
    labDesc: "沿恒色相平面向目标色域尖点线性压缩",
  },
  {
    id: "hpmin_de",
    factoryLabel: "色度裁切（域内无偏）",
    factoryDesc: "印刷色域内的颜色零改动，仅裁切超出色域的鲜艳色",
    labLabel: "HPMINDE 恒色相最小 ΔE 裁切",
    labDesc: "恒色相边界裁切，域内零漂移、最大色相偏移 0°",
  },
];

export const GCR_LIST = [
  { id: "none", factory: "最少黑版（彩墨为主）", lab: "none · 最小 K（优先 CMY）" },
  { id: "light", factory: "轻度黑版替代（25%）", lab: "light · 轻度 GCR（25%）" },
  { id: "medium", factory: "标准黑版替代（50% · 推荐）", lab: "medium · 中度 GCR（50%）" },
  { id: "heavy", factory: "重度黑版替代（75%）", lab: "heavy · 重度 GCR（75%）" },
  { id: "max_k", factory: "最大黑版（最省彩墨）", lab: "max_k · 最大黑版（最小 TAC）" },
  { id: "min_sensitivity", factory: "最抗机台波动（推荐打样）", lab: "min_sensitivity · 最小漂移灵敏度" },
];

export const RESIDUAL_MODE_LIST = [
  { id: "gpr", factory: "智能残差修正（推荐）", lab: "Matérn-3/2 GPR 高斯过程（带不确定度）" },
  { id: "tps", factory: "平滑曲面修正", lab: "正则化 TPS 薄板样条" },
  { id: "none", factory: "仅纸白与阶调修正", lab: "仅物理先验（L1 SCCA + L2 1D TVI）" },
];

const VIEWING_MAP = Object.fromEntries(
  [...DST_VIEWING_LIST, ...SRC_VIEWING_LIST].map((v) => [v.id, v])
);
const SRC_SPACE_MAP = Object.fromEntries(SRC_SPACE_LIST.map((v) => [v.id, v]));
const GMA_MAP = Object.fromEntries(GMA_LIST.map((v) => [v.id, v]));
const GCR_MAP = Object.fromEntries(GCR_LIST.map((v) => [v.id, v]));

export function formatViewingCondition(id, domain = "factory") {
  const rec = VIEWING_MAP[id];
  if (!rec) return String(id || "标准灯箱 D50");
  return domain === "lab" ? rec.lab || rec.factory : rec.factory || rec.short;
}

export function formatSrcSpace(id, domain = "factory") {
  const rec = SRC_SPACE_MAP[id];
  if (!rec) return String(id || "sRGB");
  return domain === "lab" ? rec.lab : rec.short;
}

export function formatGma(id, domain = "factory") {
  const rec = GMA_MAP[id];
  if (!rec) return String(id || "感知优先");
  return domain === "lab" ? rec.labLabel : rec.factoryLabel;
}

export function getGmaInfo(id) {
  return GMA_MAP[id] || GMA_LIST[0];
}

export function formatGcr(id, domain = "factory") {
  const rec = GCR_MAP[id];
  if (!rec) return String(id || "标准黑版替代");
  return domain === "lab" ? rec.lab : rec.factory;
}

export function formatVerdict(verdict, domain = "factory") {
  const v = String(verdict || "").toLowerCase();
  if (v === "verified" || v === "pass" || v === "ok") return "全部达标";
  if (v === "partial" || v === "warn" || v === "warning") return "部分超色域";
  if (v === "failed" || v === "out_of_gamut" || v === "fail") {
    return domain === "lab" ? "存在超色域" : "需专色油墨";
  }
  return verdict || "已核验";
}

const RUN_PATH_LABELS = [
  [/softproof/i, "软打样预览"],
  [/gma\/compare/i, "4 算法量化对比"],
  [/devicelink\/cube/i, "导出 3D LUT"],
  [/appearance/i, "色貌取色计算"],
  [/k-manifold/i, "黑版曲线扫描"],
  [/recipes\/predict/i, "分色配方求解"],
  [/recipes\/verify/i, "实测纠偏计算"],
  [/spot-check/i, "专色批量核验"],
  [/flywheel\/fit/i, "机台校准拟合"],
  [/active-patches/i, "补测色块推荐"],
  [/calibration\/form/i, "生成校准样张"],
  [/gamut/i, "色域边界建模"],
  [/icc\/inspect/i, "ICC 标签检验"],
  [/characterization/i, "显示器特征化"],
  [/calibration-cube/i, "导出显示器校色 LUT"],
  [/2afc/i, "双盲偏好排名"],
  [/spectral/i, "光谱照明体加载"],
];

export function formatRunPath(path) {
  const raw = String(path || "");
  for (const [pattern, label] of RUN_PATH_LABELS) {
    if (pattern.test(raw)) return label;
  }
  return "色彩引擎计算";
}

export function formatDuration(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n)) return "";
  return n >= 1000 ? `${(n / 1000).toFixed(2)}s` : `${Math.round(n)}ms`;
}

export function domainFromRoute(route) {
  return String(route || "").startsWith("#/lab") ? "lab" : "factory";
}
