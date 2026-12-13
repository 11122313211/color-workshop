/* 工作区 ④：设备与光谱实验室
 * 4 个专业子台：
 * 1) 工艺 ICC 库与 3D 非凸色域（CIE xy / u'v' + 可弹出画中画 Three.js SMGBD + ICC 剖检器）
 * 2) 显示器校色与漂移预测（全色块 RGB→XYZ 建模 + 导出校色 .cube 3D LUT + 时间序列预测）
 * 3) 光谱与 CIE 15:2018 LED 照明体（D50 / D65 / A / FL11 / LED-B1..B5 / LED-RGB1）
 * 4) 2AFC 主观盲评台（Bradley–Terry 场景自适应 GMA 偏好学习）
 */

import { apiDelete, apiGet, apiPost, apiPostRaw, apiUploadICC, fileToArrayBuffer } from "../api.js";
import { drawChromaticityChart, drawSpdChart } from "../charts.js";
import { downloadText, esc, fetchSpectrum, observeRedraw, toast } from "../components.js";
import { createDockableWidget } from "../float-widget.js";
import { createGamutView } from "../gamut-view.js";
import { openProcessIccInspectModal } from "../icc-inspector.js";
import { icon } from "../icons.js";
import { getActiveProcess, refreshDisplays, refreshProcesses, setActiveProcess, state, subscribe } from "../state.js";

const GMA_LIST = ["cam16_ucs", "sgck", "cusp", "hpmin_de"];
const SCENE_LIST = [
  ["portrait", "人像与肤色"],
  ["packaging", "包装与专色"],
  ["landscape", "风光自然色"],
  ["graphic", "矢量海报"],
  ["general", "通用综合"],
];

export async function renderLabView(stage, leftPanel, ctx) {
  let activeSub = ctx.query?.tab || "icc"; // "icc" | "display" | "spectral" | "2afc"
  let gamutMode = "uv"; // "uv" | "xy"
  let gamutCache = new Map();
  let spectrumCache = null;
  let dispCharMap = new Map();
  let spectralInfo = null;
  let btScene = "portrait";
  let btRanking = null;
  let pairA = "cam16_ucs";
  let pairB = "sgck";

  const cleanups = [];
  function runSubCleanups() {
    while (cleanups.length) {
      try { cleanups.pop()(); } catch (_) {}
    }
  }

  function renderLeft() {
    leftPanel.innerHTML = `
      <div class="sec-title">实验室模块</div>
      <div class="subtabs">
        <button class="subtab-btn ${activeSub === "icc" ? "active" : ""}" data-sub="icc" type="button">${icon("cube")}<span>工艺 ICC 库与 3D 色域</span></button>
        <button class="subtab-btn ${activeSub === "display" ? "active" : ""}" data-sub="display" type="button">${icon("monitor")}<span>显示器校色与漂移预测</span></button>
        <button class="subtab-btn ${activeSub === "spectral" ? "active" : ""}" data-sub="spectral" type="button">${icon("sun")}<span>光谱与 LED 照明体</span></button>
        <button class="subtab-btn ${activeSub === "2afc" ? "active" : ""}" data-sub="2afc" type="button">${icon("compare")}<span>2AFC 主观盲评台</span></button>
      </div>
      <div id="lab-left-extra" style="display:flex;flex-direction:column;gap:10px;margin-top:8px"></div>
    `;
    leftPanel.querySelectorAll("[data-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSub = btn.dataset.sub;
        renderLeft();
        renderSub();
      });
    });
  }

  async function renderSub() {
    runSubCleanups();
    const extra = leftPanel.querySelector("#lab-left-extra");
    if (extra) extra.innerHTML = "";
    if (activeSub === "icc") await renderIccSub(extra);
    else if (activeSub === "display") await renderDisplaySub(extra);
    else if (activeSub === "spectral") await renderSpectralSub(extra);
    else await render2afcSub(extra);
  }

  /* ---------- 子台 1：工艺 ICC 库 + CIE xy/u'v' + 可弹出 3D SMGBD ---------- */
  async function renderIccSub(extra) {
    if (extra) {
      extra.innerHTML = `
        <div class="sec-title">导入印刷 / 显示 ICC</div>
        <div class="field"><label>工艺名称</label><input class="input" id="icc-name" placeholder="如 ISO Coated v2 铜版纸"></div>
        <div class="grid-2">
          <div class="field"><label>纸张</label><input class="input" id="icc-paper" placeholder="铜版纸"></div>
          <div class="field">
            <label>测量条件</label>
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
      const drop = extra.querySelector("#icc-drop");
      const finp = extra.querySelector("#icc-file");
      const doUpload = async (file) => {
        try {
          const bytes = await fileToArrayBuffer(file);
          const name = extra.querySelector("#icc-name").value.trim() || file.name.replace(/\.(icc|icm)$/i, "");
          const paper = extra.querySelector("#icc-paper").value.trim();
          const mc = extra.querySelector("#icc-cond").value;
          const created = await apiUploadICC(bytes, { name, paper, measurement_condition: mc, filename: file.name });
          toast(`已导入工艺「${created.name}」`, "ok");
          await refreshProcesses();
          await setActiveProcess(created.id);
          renderSub();
        } catch (e) {
          toast(e.message || "ICC 上传失败", "err");
        }
      };
      drop.addEventListener("click", () => finp.click());
      drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
      drop.addEventListener("drop", (e) => {
        e.preventDefault();
        drop.classList.remove("drag");
        if (e.dataTransfer?.files?.[0]) doUpload(e.dataTransfer.files[0]);
      });
      finp.addEventListener("change", () => { if (finp.files?.[0]) doUpload(finp.files[0]); });
    }

    const proc = getActiveProcess();
    let gamutData = null;
    if (proc) {
      if (!gamutCache.has(proc.id)) {
        try {
          const g = await apiGet(`/api/processes/${encodeURIComponent(proc.id)}/gamut?levels=7`, { signal: ctx.signal });
          gamutCache.set(proc.id, g);
        } catch (_) {}
      }
      gamutData = gamutCache.get(proc.id) || null;
      if (!spectrumCache) {
        try { spectrumCache = await fetchSpectrum(); } catch (_) {}
      }
    }
    if (!ctx.isActive()) return;

    const cov = gamutMode === "uv" ? gamutData?.coverages_uv : gamutData?.coverages;
    stage.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}色度图（${gamutMode === "uv" ? "CIE 1976 u'v'" : "CIE 1931 xy"}）</div>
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
              <button class="btn btn-sm ${gamutMode === "uv" ? "btn-primary" : ""}" data-gm="uv" type="button">u'v'</button>
              <button class="btn btn-sm ${gamutMode === "xy" ? "btn-primary" : ""}" data-gm="xy" type="button">xy</button>
            </div>
          </div>
          <canvas id="lab-cie-canvas" style="width:100%;height:290px;display:block"></canvas>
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
          ${proc ? `<button class="btn btn-sm" id="lab-inspect-icc" type="button">${icon("search")}剖检当前 ICC 结构</button>` : ""}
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
                    <tr class="${p.id === proc?.id ? "is-best" : ""}">
                      <td><strong>${esc(p.name)}</strong><div class="mono" style="font-size:10.5px;color:var(--label-3)">${esc(p.icc_sha256)}</div></td>
                      <td><span class="proc-chip">${esc(p.icc_meta?.device_space)}</span></td>
                      <td>${esc(p.icc_meta?.version || "—")} · ${esc(p.paper || "未填纸张")} ${p.measurement_condition ? `· ${esc(p.measurement_condition)}` : ""}</td>
                      <td>${p.is_archived ? '<span class="badge badge-muted">已归档</span>' : '<span class="badge badge-green">活跃</span>'}</td>
                      <td class="row">
                        ${!p.is_archived ? `<button class="btn btn-sm" data-sel-proc="${esc(p.id)}" type="button">设为当前</button>` : ""}
                        <button class="btn btn-sm" data-insp-proc="${esc(p.id)}" type="button">剖检</button>
                        <button class="btn btn-sm" data-arch-proc="${esc(p.id)}" data-archived="${p.is_archived ? "1" : "0"}" type="button">${p.is_archived ? "恢复" : "归档"}</button>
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

    // 2D CIE xy / u'v'
    const c2d = stage.querySelector("#lab-cie-canvas");
    if (c2d && spectrumCache) {
      const draw = () => drawChromaticityChart(c2d, gamutData, spectrumCache, { mode: gamutMode });
      draw();
      cleanups.push(observeRedraw(c2d, draw));
    }
    stage.querySelectorAll("[data-gm]").forEach((b) => {
      b.addEventListener("click", () => { gamutMode = b.dataset.gm; renderIccSub(null); });
    });

    // 3D 非凸 SMGBD 视口（默认停靠，支持一键弹出为可拖拽/缩放画中画！）
    const dockHost = stage.querySelector("#lab-3d-dock-host");
    if (dockHost) {
      const body3d = document.createElement("div");
      if (gamutData && proc) {
        body3d.style.minHeight = "300px";
        let gView = null;
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: `3D 非凸 SMGBD 色域 · ${proc.name}`,
          dockHost,
          bodyEl: body3d,
          defaultWidth: 440,
          defaultHeight: 390,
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
        });
        if (gView?.setMode) gView.setMode("3d");
        if (gView?.destroy) cleanups.push(() => gView.destroy());
      } else {
        body3d.innerHTML = `<div class="empty"><div class="empty-desc">导入 ICC 后展示真 3D 非凸色域网格</div></div>`;
        const widget = createDockableWidget({
          id: "gamut-3d-viewport",
          title: "3D 非凸 SMGBD 色域",
          dockHost,
          bodyEl: body3d,
        });
        if (widget) cleanups.push(() => widget.destroy());
      }
    }

    // 绑定工艺行操作
    stage.querySelector("#lab-inspect-icc")?.addEventListener("click", () => {
      if (proc) openProcessIccInspectModal(proc);
    });
    stage.querySelectorAll("[data-sel-proc]").forEach((b) => {
      b.addEventListener("click", async () => {
        await setActiveProcess(b.dataset.selProc);
        renderSub();
      });
    });
    stage.querySelectorAll("[data-insp-proc]").forEach((b) => {
      b.addEventListener("click", () => {
        const p = state.processes.find((x) => x.id === b.dataset.inspProc);
        if (p) openProcessIccInspectModal(p);
      });
    });
    stage.querySelectorAll("[data-arch-proc]").forEach((b) => {
      b.addEventListener("click", async () => {
        const pid = b.dataset.archProc;
        const isArch = b.dataset.archived === "1";
        try {
          await apiPost(`/api/processes/${encodeURIComponent(pid)}/${isArch ? "restore" : "archive"}`, {});
          await refreshProcesses();
          toast(isArch ? "已恢复工艺" : "已归档工艺", "ok");
          renderSub();
        } catch (e) {
          toast(e.message || "操作失败", "err");
        }
      });
    });
  }

  /* ---------- 子台 2：显示器全色块校准、.cube 导出与漂移预测 ---------- */
  async function renderDisplaySub(extra) {
    await refreshDisplays();
    if (extra) {
      extra.innerHTML = `
        <div class="sec-title">新增显示器档案</div>
        <div class="field"><label>显示器名称</label><input class="input" id="disp-name" placeholder="如 EIZO CG2700S"></div>
        <div class="grid-2">
          <div class="field">
            <label>目标白点</label>
            <select class="input" id="disp-wp"><option value="D50">D50</option><option value="D65" selected>D65</option><option value="D55">D55</option></select>
          </div>
          <div class="field"><label>目标亮度 cd/m²</label><input class="input" type="number" id="disp-lum" value="120"></div>
        </div>
        <button class="btn btn-primary btn-block" id="disp-add" type="button">${icon("plus")}<span>创建并激活档案</span></button>
      `;
      extra.querySelector("#disp-add").addEventListener("click", async () => {
        const name = extra.querySelector("#disp-name").value.trim();
        if (!name) return toast("请输入显示器名称", "warn");
        try {
          await apiPost("/api/displays", {
            name,
            is_active: true,
            targets: {
              white_point: extra.querySelector("#disp-wp").value,
              luminance_cd_m2: Number(extra.querySelector("#disp-lum").value) || 120,
              contrast_ratio: 1000,
            },
          });
          toast("已创建显示器档案", "ok");
          renderDisplaySub(extra);
        } catch (e) { toast(e.message || "创建失败", "err"); }
      });
    }

    const list = state.displays || [];
    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("monitor")}显示器校色与输入设备特征化（M3）</div>
            <div class="card-sub">上传 ≥6 色块 RGB+XYZ CGATS 测量文件，拟合 Matrix-Gamma+GPR 模型并导出显示器校色 .cube 3D LUT</div>
          </div>
        </div>
        ${
          list.length
            ? `<div style="display:flex;flex-direction:column;gap:12px">
                ${list
                  .map((d) => {
                    const ch = dispCharMap.get(d.id);
                    const st = d.status || {};
                    return `
                      <div class="card" style="background:var(--surface-2)">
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

    stage.querySelectorAll("[data-d-act]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost(`/api/displays/${encodeURIComponent(b.dataset.dAct)}/activate`, {});
        await refreshDisplays();
        renderDisplaySub(null);
      });
    });
    stage.querySelectorAll("[data-d-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiDelete(`/api/displays/${encodeURIComponent(b.dataset.dDel)}`);
        dispCharMap.delete(b.dataset.dDel);
        await refreshDisplays();
        renderDisplaySub(null);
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
          renderDisplaySub(null);
        } catch (e) { toast(e.message || "导入失败", "err"); }
      });
    });
    stage.querySelectorAll("[data-d-char]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const ch = await apiGet(`/api/displays/${encodeURIComponent(b.dataset.dChar)}/characterization?target_space=srgb`);
          dispCharMap.set(b.dataset.dChar, ch);
          renderDisplaySub(null);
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
  const selectedSpds = new Set(["D50", "D65", "FL11", "LED-B3", "LED-RGB1"]);
  async function renderSpectralSub(extra) {
    if (!spectralInfo) {
      try { spectralInfo = await apiGet("/api/spectral/conditions?include_spd=true", { signal: ctx.signal }); } catch (_) {}
    }
    const conds = spectralInfo?.conditions || [];

    if (extra) {
      extra.innerHTML = `
        <div class="sec-title">勾选叠加对比的光源 SPD</div>
        <div style="display:flex;flex-direction:column;gap:5px">
          ${conds
            .map(
              (c) => `<label class="row" style="font-size:12px;cursor:pointer">
                <input type="checkbox" data-spd-chk="${esc(c.id)}" ${selectedSpds.has(c.id) ? "checked" : ""}>
                <span class="mono">${esc(c.id)}</span>
                <span style="color:var(--label-3);font-size:11px">${esc(c.category)}</span>
              </label>`
            )
            .join("")}
        </div>
      `;
      extra.querySelectorAll("[data-spd-chk]").forEach((chk) => {
        chk.addEventListener("change", () => {
          if (chk.checked) selectedSpds.add(chk.dataset.spdChk);
          else selectedSpds.delete(chk.dataset.spdChk);
          renderSpectralSub(null);
        });
      });
    }

    const activeSeries = conds.filter((c) => selectedSpds.has(c.id) && Array.isArray(c.values));
    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("sun")}CIE 15:2018 照明体归一化 SPD 对比（380–730 nm · 5nm）</div>
            <div class="card-sub">M1 原生 1nm CMF × 5nm SPD 公共网格梯形积分，精确捕捉 FL11 与 LED 窄带尖峰</div>
          </div>
        </div>
        <canvas id="lab-spd-canvas" style="width:100%;height:260px;display:block"></canvas>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">CIE 15:2018 标准照明体目录（${conds.length} 种）</div></div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>照明体</th><th>名称与色温</th><th>类别</th><th>积分采样</th></tr></thead>
            <tbody>
              ${conds
                .map(
                  (c) => `
                <tr>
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
    if (cSpd && activeSeries.length) {
      const draw = () => drawSpdChart(cSpd, activeSeries);
      draw();
      cleanups.push(observeRedraw(cSpd, draw));
    }
  }

  /* ---------- 子台 4：2AFC 主观盲评与 Bradley–Terry 偏好学习 ---------- */
  async function render2afcSub(extra) {
    const proc = getActiveProcess();
    try {
      btRanking = await apiGet(
        `/api/qc/preferences/2afc/ranking?scene_type=${encodeURIComponent(btScene)}${proc ? `&process_id=${encodeURIComponent(proc.id)}` : ""}`,
        { signal: ctx.signal }
      );
    } catch (_) { btRanking = null; }

    if (extra) {
      extra.innerHTML = `
        <div class="sec-title">盲评场景选择</div>
        <div class="field">
          <label>图像场景类别</label>
          <select class="input" id="bt-scene">
            ${SCENE_LIST.map(([id, lb]) => `<option value="${id}" ${btScene === id ? "selected" : ""}>${lb}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>对比算法 A</label>
          <select class="input" id="bt-ma">
            ${GMA_LIST.map((m) => `<option value="${m}" ${pairA === m ? "selected" : ""}>${m}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>对比算法 B</label>
          <select class="input" id="bt-mb">
            ${GMA_LIST.map((m) => `<option value="${m}" ${pairB === m ? "selected" : ""}>${m}</option>`).join("")}
          </select>
        </div>
        <button class="btn btn-sm btn-danger btn-block" id="bt-clear" type="button">清空当前工艺 2AFC 记录</button>
      `;
      extra.querySelector("#bt-scene").addEventListener("change", (e) => { btScene = e.target.value; render2afcSub(extra); });
      extra.querySelector("#bt-ma").addEventListener("change", (e) => { pairA = e.target.value; render2afcSub(null); });
      extra.querySelector("#bt-mb").addEventListener("change", (e) => { pairB = e.target.value; render2afcSub(null); });
      extra.querySelector("#bt-clear").addEventListener("click", async () => {
        await apiDelete(`/api/qc/preferences/2afc${proc ? `?process_id=${encodeURIComponent(proc.id)}` : ""}`);
        toast("已清空 2AFC 盲评记录", "ok");
        render2afcSub(extra);
      });
    }

    const vote = async (winner) => {
      if (pairA === pairB) return toast("请选择两个不同的 GMA 算法进行对比", "warn");
      try {
        const res = await apiPost("/api/qc/preferences/2afc", {
          method_a: pairA,
          method_b: pairB,
          winner,
          scene_type: btScene,
          observer: "工程师",
          process_id: proc?.id || "",
        });
        btRanking = res.ranking;
        // 自动轮换下一对盲评组合
        const nextIdx = (GMA_LIST.indexOf(pairB) + 1) % GMA_LIST.length;
        pairB = GMA_LIST[nextIdx] === pairA ? GMA_LIST[(nextIdx + 1) % GMA_LIST.length] : GMA_LIST[nextIdx];
        toast("已记录主观盲评投票", "ok");
        render2afcSub(leftPanel.querySelector("#lab-left-extra"));
      } catch (e) { toast(e.message || "提交失败", "err"); }
    };

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}2AFC 盲评两两投票（${esc(btRanking?.scene_label || btScene)}）</div>
            <div class="card-sub">无需绝对打分，仅需判断 A 与 B 哪张视觉映射更自然，自动经 Bradley–Terry MLE 沉淀场景最优 GMA</div>
          </div>
          <span class="badge badge-green">场景推荐：${esc(btRanking?.recommended_gma || "cam16_ucs")}</span>
        </div>

        <div class="grid-3" style="margin-top:8px">
          <button class="btn btn-primary" id="vote-a" type="button">A 更佳（${esc(pairA)}）</button>
          <button class="btn" id="vote-tie" type="button">两者接近（持平）</button>
          <button class="btn btn-primary" id="vote-b" type="button">B 更佳（${esc(pairB)}）</button>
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
              ${(btRanking?.ranking || [])
                .map(
                  (r, i) => `
                <tr class="${i === 0 && (btRanking?.total_trials || 0) > 0 ? "is-best" : ""}">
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
  }

  renderLeft();
  await renderSub();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" && (activeSub === "icc" || activeSub === "2afc")) renderSub();
  });
  return () => { unsub(); runSubCleanups(); };
}
