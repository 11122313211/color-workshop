/* 工作区 ④：设备与光谱实验室
 * 工具条 4 子台 Tab（?tab=icc|display|spectral|2afc）：
 * 1) 工艺 ICC 库与 3D 非凸色域（CIE xy / u'v' + 可弹出画中画 Three.js SMGBD，弹出后色度图铺满 + ICC 剖检器）
 * 2) 显示器校色与漂移预测（全色块 RGB→XYZ 建模 + 导出校色 .cube 3D LUT + 时间序列预测）
 * 3) 光谱与 CIE 15:2018 LED 照明体（D50 / D65 / A / FL11 / LED-B1..B5 / LED-RGB1）
 * 4) 2AFC 主观盲评台（Bradley–Terry 场景自适应 GMA 偏好学习）
 */

import { apiDelete, apiGet, apiPost, apiPostRaw, apiUploadICC, fileToArrayBuffer } from "../api.js";
import { drawChromaticityChart, drawSpdChart } from "../charts.js";
import {
  bindDisclosures,
  confirmDanger,
  disclosure,
  downloadText,
  esc,
  fetchSpectrum,
  observeRedraw,
  popover,
  segmented,
  toast,
} from "../components.js";
import { createDockableWidget } from "../float-widget.js";
import { createGamutView } from "../gamut-view.js";
import { openProcessIccInspectModal } from "../icc-inspector.js";
import { icon } from "../icons.js";
import { navigate } from "../router.js";
import {
  getActiveProcess,
  refreshDisplays,
  refreshProcesses,
  setActiveProcess,
  setSelection,
  state,
  subscribe,
} from "../state.js";

const GMA_LIST = ["cam16_ucs", "sgck", "cusp", "hpmin_de"];
const GMA_DESC = {
  cam16_ucs: "CAM16-UCS 印刷感知（黑点滚降 + 肤色保护软膝）",
  sgck: "SGCK（CIE TC8-03 S 型明度压缩 + 尖点焦心）",
  cusp: "CUSP（沿恒色相平面向尖点焦心线性压缩）",
  hpmin_de: "HPMINDE（恒色相最小 ΔE 边界裁切，域内零漂移）",
};
const SCENE_LIST = [
  ["portrait", "人像与肤色"],
  ["packaging", "包装与专色"],
  ["landscape", "风光自然色"],
  ["graphic", "矢量海报"],
  ["general", "通用综合"],
];

const DEFAULT_SPDS = ["D50", "D65", "FL11", "LED-B3", "LED-RGB1"];

// 模块级缓存，子台切换时保留已拉取的光谱/色域/显示器特征化数据
const labCache = {
  gamutMode: "xy",
  gamutCache: new Map(),
  spectrumCache: null,
  dispCharMap: new Map(),
  spectralInfo: null,
  selectedSpds: new Set(DEFAULT_SPDS),
  btScene: "portrait",
  pairA: "cam16_ucs",
  pairB: "sgck",
};

export async function renderLabView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;

  const validTabs = new Set(["icc", "display", "spectral", "2afc"]);
  const activeSub = validTabs.has(ctx.query?.tab) ? ctx.query.tab : "icc";

  let btRanking = null;
  let selectedProcId = null;
  let selectedDispId = null;

  const cleanups = [];
  function runSubCleanups() {
    while (cleanups.length) {
      try { cleanups.pop()(); } catch (_) {}
    }
  }

  function renderToolbar(endHtml = "", bindEnd = null) {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="lab-tab-slot"></span></div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">${endHtml}</div>
    `;
    const seg = segmented(
      [
        { value: "icc", label: "ICC 库与 3D 色域", iconName: "cube" },
        { value: "display", label: "显示器校色", iconName: "monitor" },
        { value: "spectral", label: "光谱照明体", iconName: "sun" },
        { value: "2afc", label: "2AFC 盲评", iconName: "compare" },
      ],
      activeSub,
      (nextTab) => {
        if (nextTab === activeSub) return;
        navigate(`#/lab?tab=${nextTab}`);
      }
    );
    toolbar.querySelector("#lab-tab-slot").replaceWith(seg);
    if (typeof bindEnd === "function") bindEnd(toolbar.querySelector(".wb-toolbar-end"));
  }

  function publishProcessSelection(p) {
    if (!p) return;
    const meta = p.icc_meta || {};
    const wp = Array.isArray(meta.media_white_point)
      ? `[${meta.media_white_point.map((v) => Number(v).toFixed(4)).join(", ")}]`
      : meta.white_point || "D50 PCS";
    setSelection({
      title: p.name,
      rows: [
        ["设备空间", meta.device_space || "—"],
        ["通道数", meta.channels != null ? String(meta.channels) : "—"],
        ["ICC 版本", meta.version || "—"],
        ["白点", String(wp)],
        ["纸张", p.paper || "未填"],
        ["测量条件", p.measurement_condition || "未登记"],
        ["状态", p.is_archived ? "已归档" : "活跃"],
        ["SHA-256", p.icc_sha256 || "—"],
      ],
    });
  }

  function publishDisplaySelection(d) {
    if (!d) return;
    const st = d.status || {};
    const ch = labCache.dispCharMap.get(d.id);
    const df = ch?.drift_forecast;
    const rows = [
      ["校准状态", st.status_label || (st.calibrated ? "校准有效" : "未校准")],
      ["目标白点", d.targets?.white_point || "D50"],
      ["目标亮度", `${d.targets?.luminance_cd_m2 ?? 120} cd/m²`],
      ["实测色块", d.measurement ? `${d.measurement.xyz_patches} 块（${d.measurement.filename}）` : "未导入"],
      ["对比度", d.measurement?.contrast_ratio != null ? `${d.measurement.contrast_ratio}:1` : "—"],
    ];
    if (ch) {
      rows.push(
        ["未校准色准 ΔE00", `${ch.native_accuracy?.mean_de00 ?? "—"}（P95 ${ch.native_accuracy?.p95_de00 ?? "—"}）`],
        ["拟合 Gamma (RGB)", (ch.fitted_gamma || []).join(" / ") || "—"],
        ["模型拟合残差 ΔE", String(ch.model_fit_accuracy?.mean_de00 ?? "—")],
        [
          "亮度漂移预测",
          df?.available ? `${df.luminance_drift_per_30d} nit/月` : df?.message || "样本不足",
        ]
      );
      if (df?.recommended_recalibrate_by) {
        rows.push(["建议复校日期", df.recommended_recalibrate_by]);
      }
    }
    setSelection({ title: `显示器 · ${d.name}`, rows });
  }

  /* ---------- 子台 1：工艺 ICC 库 + CIE xy/u'v' + 可弹出 3D SMGBD ---------- */
  async function renderIccSub(rebuildLeft = true) {
    runSubCleanups();
    const proc = getActiveProcess();

    renderToolbar(
      proc
        ? `<button class="btn btn-sm" id="lab-inspect-icc" type="button">${icon("search")}<span>剖检当前 ICC</span></button>`
        : "",
      (endEl) => {
        endEl.querySelector("#lab-inspect-icc")?.addEventListener("click", () => {
          if (proc) openProcessIccInspectModal(proc);
        });
      }
    );

    if (rebuildLeft) {
      const importHtml = `
        <div class="field"><label for="icc-name">工艺名称</label><input class="input" id="icc-name" placeholder="如 ISO Coated v2 铜版纸"></div>
        <div class="grid-2">
          <div class="field"><label for="icc-paper">纸张</label><input class="input" id="icc-paper" placeholder="铜版纸"></div>
          <div class="field">
            <label for="icc-cond">测量条件</label>
            <select class="input" id="icc-cond">
              <option value="M1">M1 (D50)</option>
              <option value="M0">M0</option>
              <option value="M2">M2 (除UV)</option>
              <option value="">未登记</option>
            </select>
          </div>
        </div>
        <div class="dropzone" id="icc-drop">
          <div style="font-size:12px;font-weight:500">选择或拖入 .icc / .icm 文件</div>
          <input type="file" id="icc-file" accept=".icc,.icm" hidden>
        </div>
      `;
      leftPanel.innerHTML = disclosure("导入印刷 / 显示 ICC", importHtml, true, "lab.iccImport");
      bindDisclosures(leftPanel);

      if (leftActions) {
        leftActions.hidden = false;
        leftActions.innerHTML = `
          <button class="btn btn-primary btn-block" id="icc-pick-btn" type="button">
            ${icon("upload")}<span>选择 ICC 文件</span>
          </button>
        `;
      }

      const drop = leftPanel.querySelector("#icc-drop");
      const finp = leftPanel.querySelector("#icc-file");
      const doUpload = async (file) => {
        try {
          const bytes = await fileToArrayBuffer(file);
          const name = leftPanel.querySelector("#icc-name").value.trim() || file.name.replace(/\.(icc|icm)$/i, "");
          const paper = leftPanel.querySelector("#icc-paper").value.trim();
          const mc = leftPanel.querySelector("#icc-cond").value;
          const created = await apiUploadICC(bytes, { name, paper, measurement_condition: mc, filename: file.name });
          toast(`已导入工艺「${created.name}」`, "ok");
          await refreshProcesses();
          await setActiveProcess(created.id);
          renderIccSub(true);
        } catch (e) {
          toast(e.message || "ICC 上传失败", "err");
        }
      };
      drop.addEventListener("click", () => finp.click());
      leftActions?.querySelector("#icc-pick-btn")?.addEventListener("click", () => finp.click());
      drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
      drop.addEventListener("drop", (e) => {
        e.preventDefault();
        drop.classList.remove("drag");
        if (e.dataTransfer?.files?.[0]) doUpload(e.dataTransfer.files[0]);
      });
      finp.addEventListener("change", () => { if (finp.files?.[0]) doUpload(finp.files[0]); });
    }

    let gamutData = null;
    if (proc) {
      if (!labCache.gamutCache.has(proc.id)) {
        try {
          const g = await apiGet(`/api/processes/${encodeURIComponent(proc.id)}/gamut?levels=7`, { signal: ctx.signal });
          labCache.gamutCache.set(proc.id, g);
        } catch (_) {}
      }
      gamutData = labCache.gamutCache.get(proc.id) || null;
      if (!labCache.spectrumCache) {
        try { labCache.spectrumCache = await fetchSpectrum(); } catch (_) {}
      }
    }
    if (!ctx.isActive()) return;

    const cov = labCache.gamutMode === "uv" ? gamutData?.coverages_uv : gamutData?.coverages;
    stage.innerHTML = `
      <div class="grid-2 lab-gamut-grid">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}色度图（${labCache.gamutMode === "uv" ? "CIE 1976 u'v'" : "CIE 1931 xy"}）</div>
              <div class="card-sub">
                ${
                  gamutData
                    ? `非凸真实体积 <strong>${Math.round(gamutData.volume_lab_nonconvex || gamutData.volume || 0).toLocaleString()} Lab³</strong>
                       ${gamutData.convex_overestimate_ratio ? `（凸包虚高 +${(gamutData.convex_overestimate_ratio * 100).toFixed(1)}%）` : ""}`
                    : "请选择或上传工艺 ICC"
                }
              </div>
            </div>
            <div class="row">
              <button class="btn btn-sm ${labCache.gamutMode === "xy" ? "btn-primary" : ""}" data-gm="xy" type="button" title="CIE 1931 xy 色度图">xy</button>
              <button class="btn btn-sm ${labCache.gamutMode === "uv" ? "btn-primary" : ""}" data-gm="uv" type="button" title="CIE 1976 u'v' 均匀色度图">u'v'</button>
            </div>
          </div>
          <div class="chart-stage-rel">
            <canvas id="lab-cie-canvas" style="width:100%;height:360px;display:block;cursor:crosshair"></canvas>
            <div class="chart-hover-tip" id="lab-cie-tip" hidden></div>
          </div>
          ${
            cov
              ? `<div class="row-wrap" style="margin-top:8px">
                  <span class="proc-chip">sRGB ${(cov.srgb * 100).toFixed(1)}%</span>
                  <span class="proc-chip">P3 ${(cov["dci-p3"] * 100).toFixed(1)}%</span>
                  <span class="proc-chip">Adobe ${(cov["adobe-rgb"] * 100).toFixed(1)}%</span>
                  <span class="proc-chip">BT.2020 ${(cov.rec2020 * 100).toFixed(1)}%</span>
                </div>`
              : ""
          }
        </div>

        <div id="lab-3d-dock-host"></div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="card-title">${icon("stack")}已注册工艺 ICC 列表（${state.processes.length}）</div>
          <span class="card-sub">点击行在右侧查看 ICC 头信息</span>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>工艺名称</th><th>空间</th><th>版本 / 纸张</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>
              ${
                state.processes.length
                  ? state.processes
                      .map(
                        (p) => `
                    <tr class="clickable ${p.id === proc?.id ? "is-best" : ""} ${selectedProcId === p.id ? "is-selected" : ""}" data-proc-row="${esc(p.id)}">
                      <td><strong>${esc(p.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--label-3)">${esc(p.icc_sha256)}</div></td>
                      <td><span class="proc-chip">${esc(p.icc_meta?.device_space)}</span></td>
                      <td>${esc(p.icc_meta?.version || "—")} · ${esc(p.paper || "未填纸张")} ${p.measurement_condition ? `· ${esc(p.measurement_condition)}` : ""}</td>
                      <td>${p.is_archived ? '<span class="badge badge-muted">已归档</span>' : '<span class="badge badge-green">活跃</span>'}</td>
                      <td>
                        <div class="row" style="gap:4px">
                          ${!p.is_archived ? `<button class="btn btn-sm" data-sel-proc="${esc(p.id)}" type="button">设为当前</button>` : ""}
                          <button class="icon-btn icon-btn-sm" data-proc-menu="${esc(p.id)}" type="button" title="更多操作" aria-label="更多操作" aria-expanded="false">${icon("more")}</button>
                        </div>
                      </td>
                    </tr>
                  `
                      )
                      .join("")
                  : `<tr><td colspan="5" style="color:var(--label-2)">尚未上传任何 ICC，请从左侧导入。</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    // 2D CIE xy / u'v'（严格 1:1 等比 + 实时悬停色度/波长读数）
    const c2d = stage.querySelector("#lab-cie-canvas");
    const c2dTip = stage.querySelector("#lab-cie-tip");
    if (c2d && labCache.spectrumCache) {
      let cieApi = null;
      const draw = () => {
        cieApi = drawChromaticityChart(c2d, gamutData, labCache.spectrumCache, { mode: labCache.gamutMode });
      };
      draw();
      cleanups.push(observeRedraw(c2d, draw));

      if (c2dTip) {
        c2d.addEventListener("pointermove", (e) => {
          if (!cieApi) return;
          const rect = c2d.getBoundingClientRect();
          const px = e.clientX - rect.left;
          const py = e.clientY - rect.top;
          const hit = cieApi.hitTest(px, py, 10);
          if (!hit) {
            c2dTip.hidden = true;
            return;
          }
          const isUv = cieApi.mode === "uv";
          const coordLabel = isUv
            ? `u' ${hit.cx.toFixed(4)} · v' ${hit.cy.toFixed(4)}`
            : `x ${hit.cx.toFixed(4)} · y ${hit.cy.toFixed(4)}`;
          c2dTip.innerHTML =
            hit.kind === "spectrum"
              ? `<b>${hit.wl} nm</b> · ${coordLabel}`
              : hit.lab
              ? `<b>Lab [${hit.lab.map((v) => Number(v).toFixed(1)).join(", ")}]</b> · ${coordLabel}`
              : coordLabel;
          c2dTip.hidden = false;
          const tw = c2dTip.offsetWidth || 160;
          const th = c2dTip.offsetHeight || 24;
          const left = Math.min(Math.max(6, px + 12), Math.max(6, rect.width - tw - 6));
          const top = Math.max(6, py - th - 10);
          c2dTip.style.left = `${left}px`;
          c2dTip.style.top = `${top}px`;
        });
        c2d.addEventListener("pointerleave", () => {
          c2dTip.hidden = true;
        });
      }
    }
    stage.querySelectorAll("[data-gm]").forEach((b) => {
      b.addEventListener("click", () => {
        labCache.gamutMode = b.dataset.gm;
        renderIccSub(false);
      });
    });

    // 3D 非凸 SMGBD 视口（弹出后自动添加 .has-popped，左侧色度图铺满整行；停靠态隐藏冗余 2D 切换）
    const dockHost = stage.querySelector("#lab-3d-dock-host");
    if (dockHost) {
      const body3d = document.createElement("div");
      body3d.style.minHeight = "360px";
      if (gamutData && proc) {
        let gView = null;
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: `3D 非凸 SMGBD 色域 · ${proc.name}`,
          dockHost,
          bodyEl: body3d,
          defaultWidth: 520,
          defaultHeight: 460,
          onResize: () => gView && gView.redraw && gView.redraw(),
        });
        if (widget) cleanups.push(() => widget.destroy());
        gView = createGamutView(body3d, {
          getData: async (intent = "relative") => {
            const safeIntent = intent === "absolute" ? "absolute" : "relative";
            if (safeIntent === "relative" && gamutData) return gamutData;
            return apiGet(`/api/processes/${encodeURIComponent(proc.id)}/gamut?levels=7&intent=${encodeURIComponent(safeIntent)}`);
          },
          levels: 7,
          intents: true,
          initialMode: "3d",
          hide2dToggle: true,
        });
        if (gView?.destroy) cleanups.push(() => gView.destroy());
      } else {
        body3d.innerHTML = `<div class="empty"><div class="empty-desc">导入 ICC 后展示真 3D 非凸色域网格</div></div>`;
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: "3D 非凸 SMGBD 色域",
          dockHost,
          bodyEl: body3d,
          defaultWidth: 480,
          defaultHeight: 420,
        });
        if (widget) cleanups.push(() => widget.destroy());
      }
    }

    // 绑定工艺行点击（详情）与行内操作（设为当前 + ⋯ 菜单：剖检 / 归档 / 恢复）
    stage.querySelectorAll("tr[data-proc-row]").forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        const pid = row.dataset.procRow;
        const p = state.processes.find((x) => x.id === pid);
        if (!p) return;
        selectedProcId = pid;
        stage.querySelectorAll("tr[data-proc-row]").forEach((tr) =>
          tr.classList.toggle("is-selected", tr.dataset.procRow === pid)
        );
        publishProcessSelection(p);
      });
    });

    stage.querySelectorAll("[data-sel-proc]").forEach((b) => {
      b.addEventListener("click", async () => {
        await setActiveProcess(b.dataset.selProc);
        renderIccSub(false);
      });
    });

    stage.querySelectorAll("[data-proc-menu]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.procMenu;
        const p = state.processes.find((x) => x.id === pid);
        if (!p) return;
        const isArch = Boolean(p.is_archived);
        const menu = document.createElement("div");
        menu.style.display = "flex";
        menu.style.flexDirection = "column";
        menu.style.gap = "4px";
        menu.innerHTML = `
          <button class="popover-menu-btn" type="button" data-pm-act="inspect">
            ${icon("search")}<span>剖检 ICC 结构</span>
          </button>
          <button class="popover-menu-btn ${isArch ? "" : "danger"}" type="button" data-pm-act="archive">
            ${icon(isArch ? "refresh" : "trash")}<span>${isArch ? "恢复" : "归档"}</span>
          </button>
        `;
        const pop = popover(btn, menu, { placement: "bottom-end" });
        if (!pop) return;
        menu.querySelector('[data-pm-act="inspect"]')?.addEventListener("click", () => {
          pop.close({ restoreFocus: false });
          openProcessIccInspectModal(p);
        });
        menu.querySelector('[data-pm-act="archive"]')?.addEventListener("click", async () => {
          pop.close({ restoreFocus: false });
          try {
            await apiPost(`/api/processes/${encodeURIComponent(pid)}/${isArch ? "restore" : "archive"}`, {});
            await refreshProcesses();
            toast(isArch ? "已恢复工艺" : "已归档工艺", "ok");
            renderIccSub(false);
          } catch (e) {
            toast(e.message || "操作失败", "err");
          }
        });
      });
    });
  }

  /* ---------- 子台 2：显示器全色块校准、.cube 导出与漂移预测 ---------- */
  async function renderDisplaySub(rebuildLeft = true) {
    runSubCleanups();
    renderToolbar();
    await refreshDisplays();
    if (!ctx.isActive()) return;

    if (rebuildLeft) {
      const formHtml = `
        <div class="field"><label for="disp-name">显示器名称</label><input class="input" id="disp-name" placeholder="如 EIZO CG2700S"></div>
        <div class="grid-2">
          <div class="field">
            <label for="disp-wp">目标白点</label>
            <select class="input" id="disp-wp"><option value="D50">D50</option><option value="D65" selected>D65</option><option value="D55">D55</option></select>
          </div>
          <div class="field"><label for="disp-lum">目标亮度 cd/m²</label><input class="input" type="number" id="disp-lum" value="120"></div>
        </div>
      `;
      leftPanel.innerHTML = disclosure("新增显示器档案", formHtml, true, "lab.dispAdd");
      bindDisclosures(leftPanel);

      if (leftActions) {
        leftActions.hidden = false;
        leftActions.innerHTML = `
          <button class="btn btn-primary btn-block" id="disp-add" type="button">
            ${icon("plus")}<span>创建并激活档案</span>
          </button>
        `;
        leftActions.querySelector("#disp-add").addEventListener("click", async () => {
          const name = leftPanel.querySelector("#disp-name").value.trim();
          if (!name) return toast("请输入显示器名称", "warn");
          try {
            await apiPost("/api/displays", {
              name,
              is_active: true,
              targets: {
                white_point: leftPanel.querySelector("#disp-wp").value,
                luminance_cd_m2: Number(leftPanel.querySelector("#disp-lum").value) || 120,
                contrast_ratio: 1000,
              },
            });
            toast("已创建显示器档案", "ok");
            leftPanel.querySelector("#disp-name").value = "";
            renderDisplaySub(false);
          } catch (e) { toast(e.message || "创建失败", "err"); }
        });
      }
    }

    const list = state.displays || [];
    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("monitor")}显示器校色与输入设备特征化（M3）</div>
            <div class="card-sub">上传 ≥6 色块 RGB+XYZ CGATS 测量文件，拟合 Matrix-Gamma+GPR 模型并导出显示器校色 .cube 3D LUT（点击卡片在右侧查看漂移预测）</div>
          </div>
        </div>
        ${
          list.length
            ? `<div style="display:flex;flex-direction:column;gap:12px">
                ${list
                  .map((d) => {
                    const ch = labCache.dispCharMap.get(d.id);
                    const st = d.status || {};
                    return `
                      <div class="card lab-disp-card ${selectedDispId === d.id ? "is-selected" : ""}" data-disp-card="${esc(d.id)}">
                        <div class="row" style="justify-content:space-between;flex-wrap:wrap;margin-bottom:8px">
                          <div class="row">
                            <strong>${esc(d.name)}</strong>
                            ${d.is_active ? '<span class="badge badge-blue">当前激活</span>' : ""}
                            <span class="badge ${st.calibrated ? "badge-green" : "badge-orange"}">${esc(st.status_label || "未校准")}</span>
                          </div>
                          <div class="row-wrap">
                            ${!d.is_active ? `<button class="btn btn-sm" data-d-act="${esc(d.id)}" type="button">设为当前</button>` : ""}
                            <label class="btn btn-sm" style="cursor:pointer">
                              ${icon("upload")}导入 RGB+XYZ 测量
                              <input type="file" data-d-meas="${esc(d.id)}" accept=".txt,.cgats,.tsv" hidden>
                            </label>
                            <button class="btn btn-sm" data-d-char="${esc(d.id)}" type="button" ${d.measurement ? "" : "disabled"}>分析色准与漂移</button>
                            <button class="btn btn-sm btn-primary" data-d-cube="${esc(d.id)}" type="button" ${d.measurement ? "" : "disabled"}>导出校色 .cube</button>
                            <button class="btn btn-sm btn-danger" data-d-del="${esc(d.id)}" type="button">删除</button>
                          </div>
                        </div>
                        <div style="font-size:11.5px;color:var(--label-2)">
                          目标：${esc(d.targets?.white_point || "D50")} · ${d.targets?.luminance_cd_m2 ?? 120} cd/m²
                          ${d.measurement ? ` · 已导入测量 ${esc(d.measurement.filename)}（${d.measurement.xyz_patches} 块，对比度 ${d.measurement.contrast_ratio ?? "—"}:1）` : " · 尚未导入屏幕测量"}
                        </div>
                        ${
                          ch
                            ? `<div class="grid-4" style="margin-top:10px">
                                <div class="kpi"><div class="kpi-label">未校准色准 ΔE00</div><div class="kpi-val">${ch.native_accuracy?.mean_de00}</div><div class="kpi-sub">P95 ${ch.native_accuracy?.p95_de00}</div></div>
                                <div class="kpi"><div class="kpi-label">拟合 Gamma (RGB)</div><div class="kpi-val mono">${(ch.fitted_gamma || []).join("/")}</div><div class="kpi-sub">GPR 残差 ${ch.gpr_residual_enabled ? "启用" : "关闭"}</div></div>
                                <div class="kpi"><div class="kpi-label">模型拟合残差</div><div class="kpi-val" style="color:var(--green)">ΔE ${ch.model_fit_accuracy?.mean_de00}</div><div class="kpi-sub">${ch.n_patches} 色块</div></div>
                                <div class="kpi"><div class="kpi-label">时间序列漂移预测</div><div class="kpi-val">${ch.drift_forecast?.available ? `${ch.drift_forecast.luminance_drift_per_30d} nit/月` : "样本不足"}</div><div class="kpi-sub">${esc(ch.drift_forecast?.recommended_recalibrate_by ? `建议复校 ${ch.drift_forecast.recommended_recalibrate_by}` : ch.drift_forecast?.message || "")}</div></div>
                              </div>`
                            : ""
                        }
                      </div>
                    `;
                  })
                  .join("")}
              </div>`
            : `<div style="color:var(--label-2);font-size:12px">暂无显示器档案，请在左侧创建一台设计/软打样显示器。</div>`
        }
      </div>
    `;

    stage.querySelectorAll("[data-disp-card]").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button, label, input")) return;
        const did = card.dataset.dispCard;
        const d = list.find((x) => x.id === did);
        if (!d) return;
        selectedDispId = did;
        stage.querySelectorAll("[data-disp-card]").forEach((el) =>
          el.classList.toggle("is-selected", el.dataset.dispCard === did)
        );
        publishDisplaySelection(d);
      });
    });

    stage.querySelectorAll("[data-d-act]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost(`/api/displays/${encodeURIComponent(b.dataset.dAct)}/activate`, {});
        await refreshDisplays();
        renderDisplaySub(false);
      });
    });
    stage.querySelectorAll("[data-d-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        const ok = await confirmDanger({
          title: "删除显示器档案？",
          message: "删除后该显示器的测量与校准记录将无法恢复。",
          confirmText: "确认删除",
        });
        if (!ok) return;
        await apiDelete(`/api/displays/${encodeURIComponent(b.dataset.dDel)}`);
        labCache.dispCharMap.delete(b.dataset.dDel);
        await refreshDisplays();
        renderDisplaySub(false);
      });
    });
    stage.querySelectorAll("[data-d-meas]").forEach((inp) => {
      inp.addEventListener("change", async () => {
        const f = inp.files?.[0];
        if (!f) return;
        try {
          const bytes = await f.arrayBuffer();
          await apiPostRaw(`/api/displays/${encodeURIComponent(inp.dataset.dMeas)}/measurements`, { filename: f.name }, bytes);
          toast("已导入屏幕测量文件", "ok");
          await refreshDisplays();
          renderDisplaySub(false);
        } catch (e) { toast(e.message || "导入失败", "err"); }
      });
    });
    stage.querySelectorAll("[data-d-char]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const did = b.dataset.dChar;
          const ch = await apiGet(`/api/displays/${encodeURIComponent(did)}/characterization?target_space=srgb`);
          labCache.dispCharMap.set(did, ch);
          selectedDispId = did;
          const d = (state.displays || []).find((x) => x.id === did);
          if (d) publishDisplaySelection(d);
          renderDisplaySub(false);
        } catch (e) { toast(e.message || "特征化失败", "err"); }
      });
    });
    stage.querySelectorAll("[data-d-cube]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const out = await apiPost(`/api/displays/${encodeURIComponent(b.dataset.dCube)}/calibration-cube?target_space=srgb&grid_size=17&download=false`, {});
          downloadText(out.cube_text, out.filename);
          toast(`校色 LUT 已导出（ΔE00 ${out.stats.pre_cal_mean_de00} → ${out.stats.post_cal_mean_de00}）`, "ok");
        } catch (e) { toast(e.message || "导出失败", "err"); }
      });
    });
  }

  /* ---------- 子台 3：光谱与 CIE 15:2018 LED 照明体 ---------- */
  async function renderSpectralSub(rebuildLeft = true) {
    runSubCleanups();
    renderToolbar();
    if (!labCache.spectralInfo) {
      try { labCache.spectralInfo = await apiGet("/api/spectral/conditions?include_spd=true", { signal: ctx.signal }); } catch (_) {}
    }
    if (!ctx.isActive()) return;
    const conds = labCache.spectralInfo?.conditions || [];

    if (rebuildLeft) {
      const spdHtml = `
        <div style="display:flex;flex-direction:column;gap:6px">
          ${conds
            .map(
              (c) => `<label class="row" style="font-size:12px;cursor:pointer">
                <input type="checkbox" data-spd-chk="${esc(c.id)}" ${labCache.selectedSpds.has(c.id) ? "checked" : ""}>
                <span class="mono">${esc(c.id)}</span>
                <span style="color:var(--label-3);font-size:11px">${esc(c.category)}</span>
              </label>`
            )
            .join("")}
        </div>
      `;
      leftPanel.innerHTML = disclosure("勾选叠加对比的光源 SPD", spdHtml, true, "lab.spdSelect");
      bindDisclosures(leftPanel);

      if (leftActions) {
        leftActions.hidden = false;
        leftActions.innerHTML = `
          <button class="btn btn-primary btn-block" id="spd-reset" type="button">
            ${icon("refresh")}<span>恢复默认光源组</span>
          </button>
        `;
        leftActions.querySelector("#spd-reset").addEventListener("click", () => {
          labCache.selectedSpds.clear();
          DEFAULT_SPDS.forEach((id) => labCache.selectedSpds.add(id));
          renderSpectralSub(true);
        });
      }

      leftPanel.querySelectorAll("[data-spd-chk]").forEach((chk) => {
        chk.addEventListener("change", () => {
          if (chk.checked) labCache.selectedSpds.add(chk.dataset.spdChk);
          else labCache.selectedSpds.delete(chk.dataset.spdChk);
          renderSpectralSub(false);
        });
      });
    }

    const activeSeries = conds.filter((c) => labCache.selectedSpds.has(c.id) && Array.isArray(c.values));
    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("sun")}CIE 15:2018 照明体归一化 SPD 对比（380–730 nm · 5nm）</div>
            <div class="card-sub">M1 原生 1nm CMF × 5nm SPD 公共网格梯形积分，精确捕捉 FL11 与 LED 窄带尖峰</div>
          </div>
        </div>
        <div class="chart-stage-rel">
          <canvas id="lab-spd-canvas" style="width:100%;height:320px;display:block;cursor:crosshair"></canvas>
          <div class="chart-hover-tip" id="lab-spd-tip" hidden></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">CIE 15:2018 标准照明体目录（${conds.length} 种）</div></div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>照明体</th><th>名称与色温</th><th>类别</th><th>积分采样</th></tr></thead>
            <tbody>
              ${conds
                .map(
                  (c, idx) => `
                <tr class="clickable" data-spd-row="${idx}">
                  <td class="mono"><strong>${esc(c.id)}</strong></td>
                  <td>${esc(c.label || "")}</td>
                  <td><span class="proc-chip">${esc(c.category || "")}</span></td>
                  <td class="mono">${Array.isArray(c.wavelengths) ? `${c.wavelengths.length} 点 (5nm)` : "—"}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    const cSpd = stage.querySelector("#lab-spd-canvas");
    const cSpdTip = stage.querySelector("#lab-spd-tip");
    if (cSpd && activeSeries.length) {
      let spdApi = null;
      const draw = () => {
        spdApi = drawSpdChart(cSpd, activeSeries);
      };
      draw();
      cleanups.push(observeRedraw(cSpd, draw));

      if (cSpdTip) {
        cSpd.addEventListener("pointermove", (e) => {
          if (!spdApi) return;
          const rect = cSpd.getBoundingClientRect();
          const px = e.clientX - rect.left;
          const py = e.clientY - rect.top;
          const wl = spdApi.wlFromX(px);
          if (wl == null) {
            cSpdTip.hidden = true;
            return;
          }
          const rows = spdApi.series
            .slice(0, 6)
            .map((s) => {
              const idx = (s.wavelengths || []).indexOf(wl);
              const v = idx >= 0 ? Number(s.values[idx]).toFixed(3) : "—";
              return `<span style="color:${s._color}">●</span> ${esc(s.id)} ${v}`;
            })
            .join(" · ");
          cSpdTip.innerHTML = `<b>${wl} nm</b> &nbsp;${rows}`;
          cSpdTip.hidden = false;
          const tw = cSpdTip.offsetWidth || 180;
          const th = cSpdTip.offsetHeight || 24;
          cSpdTip.style.left = `${Math.min(Math.max(6, px + 12), Math.max(6, rect.width - tw - 6))}px`;
          cSpdTip.style.top = `${Math.max(6, py - th - 10)}px`;
        });
        cSpd.addEventListener("pointerleave", () => {
          cSpdTip.hidden = true;
        });
      }
    }

    stage.querySelectorAll("tr[data-spd-row]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const c = conds[Number(tr.dataset.spdRow)];
        if (!c) return;
        stage.querySelectorAll("tr[data-spd-row]").forEach((r) =>
          r.classList.toggle("is-selected", r === tr)
        );
        setSelection({
          title: `照明体 · ${c.id}`,
          rows: [
            ["名称与色温", c.label || "—"],
            ["类别", c.category || "—"],
            ["波段范围", Array.isArray(c.wavelengths) && c.wavelengths.length ? `${c.wavelengths[0]}–${c.wavelengths[c.wavelengths.length - 1]} nm` : "—"],
            ["采样点数", Array.isArray(c.wavelengths) ? String(c.wavelengths.length) : "—"],
          ],
        });
      });
    });
  }

  /* ---------- 子台 4：2AFC 主观盲评与 Bradley–Terry 偏好学习 ---------- */
  async function render2afcSub(rebuildLeft = true) {
    runSubCleanups();
    const proc = getActiveProcess();

    renderToolbar(
      `<button class="btn btn-sm" id="bt-more-menu" type="button" aria-expanded="false"><span>更多</span>${icon("chevronD")}</button>`,
      (endEl) => {
        const moreBtn = endEl.querySelector("#bt-more-menu");
        moreBtn?.addEventListener("click", () => {
          const menu = document.createElement("div");
          menu.style.display = "flex";
          menu.style.flexDirection = "column";
          menu.style.gap = "4px";
          menu.innerHTML = `
            <button class="popover-menu-btn danger" id="bt-clear" type="button">
              ${icon("trash")}<span>清空当前工艺 2AFC 记录</span>
            </button>
          `;
          const pop = popover(moreBtn, menu, { placement: "bottom-end" });
          if (!pop) return;
          menu.querySelector("#bt-clear")?.addEventListener("click", async () => {
            pop.close({ restoreFocus: false });
            const ok = await confirmDanger({
              title: "清空 2AFC 主观盲评记录？",
              message: "将重置当前工艺下的全部盲评投票与 Bradley–Terry 排名。",
              confirmText: "确认清空",
            });
            if (!ok) return;
            await apiDelete(`/api/qc/preferences/2afc${proc ? `?process_id=${encodeURIComponent(proc.id)}` : ""}`);
            toast("已清空 2AFC 盲评记录", "ok");
            render2afcSub(false);
          });
        });
      }
    );

    try {
      btRanking = await apiGet(
        `/api/qc/preferences/2afc/ranking?scene_type=${encodeURIComponent(labCache.btScene)}${proc ? `&process_id=${encodeURIComponent(proc.id)}` : ""}`,
        { signal: ctx.signal }
      );
    } catch (_) { btRanking = null; }
    if (!ctx.isActive()) return;

    if (rebuildLeft) {
      const afcHtml = `
        <div class="field">
          <label for="bt-scene">图像场景类别</label>
          <select class="input" id="bt-scene">
            ${SCENE_LIST.map(([id, lb]) => `<option value="${id}" ${labCache.btScene === id ? "selected" : ""}>${lb}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="bt-ma">对比算法 A</label>
          <select class="input" id="bt-ma">
            ${GMA_LIST.map((m) => `<option value="${m}" ${labCache.pairA === m ? "selected" : ""}>${m}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="bt-mb">对比算法 B</label>
          <select class="input" id="bt-mb">
            ${GMA_LIST.map((m) => `<option value="${m}" ${labCache.pairB === m ? "selected" : ""}>${m}</option>`).join("")}
          </select>
        </div>
      `;
      leftPanel.innerHTML = disclosure("盲评场景与算法对", afcHtml, true, "lab.2afc");
      bindDisclosures(leftPanel);

      if (leftActions) {
        leftActions.hidden = false;
        leftActions.innerHTML = `
          <button class="btn btn-primary btn-block" id="bt-next-pair" type="button">
            ${icon("swap")}<span>换一组对比组合</span>
          </button>
        `;
        leftActions.querySelector("#bt-next-pair").addEventListener("click", () => {
          const idxA = GMA_LIST.indexOf(labCache.pairA);
          const idxB = GMA_LIST.indexOf(labCache.pairB);
          let nextB = (idxB + 1) % GMA_LIST.length;
          let nextA = idxA;
          if (nextB === nextA) {
            nextA = (nextA + 1) % GMA_LIST.length;
            nextB = (nextA + 1) % GMA_LIST.length;
          }
          labCache.pairA = GMA_LIST[nextA];
          labCache.pairB = GMA_LIST[nextB];
          render2afcSub(true);
        });
      }

      leftPanel.querySelector("#bt-scene").addEventListener("change", (e) => { labCache.btScene = e.target.value; render2afcSub(false); });
      leftPanel.querySelector("#bt-ma").addEventListener("change", (e) => { labCache.pairA = e.target.value; render2afcSub(false); });
      leftPanel.querySelector("#bt-mb").addEventListener("change", (e) => { labCache.pairB = e.target.value; render2afcSub(false); });
    }

    const vote = async (winner) => {
      if (labCache.pairA === labCache.pairB) return toast("请选择两个不同的 GMA 算法进行对比", "warn");
      try {
        const res = await apiPost("/api/qc/preferences/2afc", {
          method_a: labCache.pairA,
          method_b: labCache.pairB,
          winner,
          scene_type: labCache.btScene,
          observer: "工程师",
          process_id: proc?.id || "",
        });
        btRanking = res.ranking;
        const nextIdx = (GMA_LIST.indexOf(labCache.pairB) + 1) % GMA_LIST.length;
        labCache.pairB = GMA_LIST[nextIdx] === labCache.pairA ? GMA_LIST[(nextIdx + 1) % GMA_LIST.length] : GMA_LIST[nextIdx];
        toast("已记录主观盲评投票", "ok");
        render2afcSub(true);
      } catch (e) { toast(e.message || "提交失败", "err"); }
    };

    const rankingList = btRanking?.ranking || [];
    const statOf = (method) => rankingList.find((r) => r.method === method);
    const statA = statOf(labCache.pairA);
    const statB = statOf(labCache.pairB);

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}2AFC 盲评两两投票（${esc(btRanking?.scene_label || labCache.btScene)}）</div>
            <div class="card-sub">无需绝对打分，仅需判断 A 与 B 哪张视觉映射更自然，自动经 Bradley–Terry MLE 沉淀场景最优 GMA</div>
          </div>
          <span class="badge badge-green">场景推荐：${esc(btRanking?.recommended_gma || "cam16_ucs")}</span>
        </div>

        <div class="afc-pair-grid">
          <div class="afc-slot">
            <div>
              <div class="row" style="justify-content:space-between;margin-bottom:6px">
                <span class="badge badge-blue">候选 A</span>
                <span class="mono" style="font-size:11px;color:var(--label-2)">${statA ? `胜 ${statA.wins}/${statA.trials}` : "—"}</span>
              </div>
              <div style="font-size:15px;font-weight:700;margin-bottom:4px">${esc(labCache.pairA)}</div>
              <div style="font-size:12px;color:var(--label-2)">${esc(GMA_DESC[labCache.pairA] || "")}</div>
            </div>
            <div class="mono" style="font-size:11px;color:var(--label-3);margin-top:10px">
              BT 偏好分：${statA ? statA.bt_score : "—"} · 强度 ${statA ? `${(statA.strength * 100).toFixed(1)}%` : "—"}
            </div>
          </div>

          <div class="afc-slot">
            <div>
              <div class="row" style="justify-content:space-between;margin-bottom:6px">
                <span class="badge badge-blue">候选 B</span>
                <span class="mono" style="font-size:11px;color:var(--label-2)">${statB ? `胜 ${statB.wins}/${statB.trials}` : "—"}</span>
              </div>
              <div style="font-size:15px;font-weight:700;margin-bottom:4px">${esc(labCache.pairB)}</div>
              <div style="font-size:12px;color:var(--label-2)">${esc(GMA_DESC[labCache.pairB] || "")}</div>
            </div>
            <div class="mono" style="font-size:11px;color:var(--label-3);margin-top:10px">
              BT 偏好分：${statB ? statB.bt_score : "—"} · 强度 ${statB ? `${(statB.strength * 100).toFixed(1)}%` : "—"}
            </div>
          </div>
        </div>

        <div class="afc-vote-bar">
          <button class="btn btn-primary" id="vote-a" type="button">A 更佳（${esc(labCache.pairA)}）</button>
          <button class="btn" id="vote-tie" type="button">两者接近（持平）</button>
          <button class="btn btn-primary" id="vote-b" type="button">B 更佳（${esc(labCache.pairB)}）</button>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="card-title">Bradley–Terry 偏好排名（总投票 ${btRanking?.total_trials ?? 0} 次）</div>
          <span class="pill pill-blue">第 1 名对第 2 名胜率 ${btRanking ? `${(btRanking.top_vs_second_prob * 100).toFixed(1)}%` : "—"}</span>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>排名</th><th>GMA 算法</th><th>BT 偏好分</th><th>95% 置信区间</th><th>偏好强度 π</th><th>胜场 / 场次</th></tr></thead>
            <tbody>
              ${rankingList
                .map(
                  (r, i) => `
                <tr class="clickable ${i === 0 && (btRanking?.total_trials || 0) > 0 ? "is-best" : ""}" data-bt-idx="${i}">
                  <td>#${i + 1}</td>
                  <td><strong>${esc(r.method)}</strong></td>
                  <td class="mono">${r.bt_score}</td>
                  <td class="mono">[${r.ci95[0]}, ${r.ci95[1]}]</td>
                  <td class="mono">${(r.strength * 100).toFixed(1)}%</td>
                  <td class="mono">${r.wins} / ${r.trials}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    stage.querySelector("#vote-a")?.addEventListener("click", () => vote("a"));
    stage.querySelector("#vote-tie")?.addEventListener("click", () => vote("tie"));
    stage.querySelector("#vote-b")?.addEventListener("click", () => vote("b"));
    stage.querySelectorAll("tr[data-bt-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const r = rankingList[Number(tr.dataset.btIdx)];
        if (!r) return;
        stage.querySelectorAll("tr[data-bt-idx]").forEach((row) =>
          row.classList.toggle("is-selected", row === tr)
        );
        setSelection({
          title: `2AFC · ${r.method}`,
          rows: [
            ["算法说明", GMA_DESC[r.method] || "—"],
            ["BT 偏好分", String(r.bt_score)],
            ["95% 置信区间", `[${r.ci95[0]}, ${r.ci95[1]}]`],
            ["偏好强度 π", `${(r.strength * 100).toFixed(1)}%`],
            ["胜场 / 场次", `${r.wins} / ${r.trials}`],
          ],
        });
      });
    });
  }

  async function renderCurrentSub(rebuildLeft = true) {
    if (activeSub === "icc") await renderIccSub(rebuildLeft);
    else if (activeSub === "display") await renderDisplaySub(rebuildLeft);
    else if (activeSub === "spectral") await renderSpectralSub(rebuildLeft);
    else await render2afcSub(rebuildLeft);
  }

  await renderCurrentSub(true);

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" && (activeSub === "icc" || activeSub === "2afc")) {
      renderCurrentSub(false);
    }
  });
  return () => { unsub(); runSubCleanups(); };
}
