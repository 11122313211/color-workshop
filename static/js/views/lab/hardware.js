/* 色彩实验室 ④：光源与显示器特征化（CIE 15:2018 光源 SPD 对比 + 显示器校色 .cube 与亮度漂移预测） */

import { apiDelete, apiGet, apiPost, apiPostRaw } from "../../api.js";
import { drawSpdChart } from "../../charts.js";
import {
  bindDisclosures,
  confirmDanger,
  disclosure,
  downloadText,
  esc,
  observeRedraw,
  segmented,
  toast,
} from "../../components.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import { refreshDisplays, setSelection, state } from "../../state.js";
import { resetDefaultSpds, workspaceCache } from "../../workspace-cache.js";

export async function renderLabHardwareView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const labCache = workspaceCache.lab;

  const activeSub = ctx.query?.tab === "display" ? "display" : "spectral";
  let selectedDispId = null;

  const cleanups = [];
  function runSubCleanups() {
    while (cleanups.length) {
      try { cleanups.pop()(); } catch (_) {}
    }
  }

  function renderToolbar() {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="lab-hw-slot"></span></div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end"></div>
    `;
    const seg = segmented(
      [
        { value: "spectral", label: "CIE 15 光源光谱", iconName: "sun" },
        { value: "display", label: "显示器校色与漂移", iconName: "monitor" },
      ],
      activeSub,
      (nextTab) => {
        if (nextTab === activeSub) return;
        navigate(`#/lab/hardware?tab=${nextTab}`);
      }
    );
    toolbar.querySelector("#lab-hw-slot").replaceWith(seg);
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
        ["亮度漂移预测", df?.available ? `${df.luminance_drift_per_30d} nit/月` : df?.message || "样本不足"]
      );
      if (df?.recommended_recalibrate_by) rows.push(["建议复校日期", df.recommended_recalibrate_by]);
    }
    setSelection({ title: `显示器 · ${d.name}`, rows });
  }

  async function renderSpectralSub(rebuildLeft = true) {
    runSubCleanups();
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
      leftPanel.innerHTML = disclosure("勾选叠加对比的光源 SPD", spdHtml, true, "lab.hw.spd");
      bindDisclosures(leftPanel);

      if (leftActions) {
        leftActions.hidden = false;
        leftActions.innerHTML = `
          <button class="btn btn-primary btn-block" id="spd-reset" type="button">
            ${icon("refresh")}<span>恢复默认光源组</span>
          </button>
        `;
        leftActions.querySelector("#spd-reset").addEventListener("click", () => {
          resetDefaultSpds();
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
            <div class="card-title">${icon("sun")}CIE 15:2018 标准照明体归一化 SPD 对比（380–730 nm · 5nm）</div>
            <div class="card-sub">基于 1nm 色匹配函数 × 5nm 光谱功率分布梯形积分，悬停画布查看各波长相对能量</div>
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
      const draw = () => { spdApi = drawSpdChart(cSpd, activeSeries); };
      draw();
      cleanups.push(observeRedraw(cSpd, draw));

      if (cSpdTip) {
        cSpd.addEventListener("pointermove", (e) => {
          if (!spdApi) return;
          const rect = cSpd.getBoundingClientRect();
          const px = e.clientX - rect.left;
          const py = e.clientY - rect.top;
          const wl = spdApi.wlFromX(px);
          if (wl == null) { cSpdTip.hidden = true; return; }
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
        cSpd.addEventListener("pointerleave", () => { cSpdTip.hidden = true; });
      }
    }

    stage.querySelectorAll("tr[data-spd-row]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const c = conds[Number(tr.dataset.spdRow)];
        if (!c) return;
        stage.querySelectorAll("tr[data-spd-row]").forEach((r) => r.classList.toggle("is-selected", r === tr));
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

  async function renderDisplaySub(rebuildLeft = true) {
    runSubCleanups();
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
      leftPanel.innerHTML = disclosure("新增显示器档案", formHtml, true, "lab.hw.dispAdd");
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
            <div class="card-title">${icon("monitor")}显示器校色建模与亮度漂移预测</div>
            <div class="card-sub">导入 ≥6 色块 RGB+XYZ 屏幕测量文件，拟合 Matrix-Gamma + GPR 模型并导出校色 3D LUT（.cube）</div>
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
                          ${d.measurement ? ` · 已导入 ${esc(d.measurement.filename)}（${d.measurement.xyz_patches} 块，对比度 ${d.measurement.contrast_ratio ?? "—"}:1）` : " · 尚未导入屏幕实测文件"}
                        </div>
                        ${
                          ch
                            ? `<div class="grid-4" style="margin-top:10px">
                                <div class="kpi"><div class="kpi-label">未校准色准 ΔE00</div><div class="kpi-val">${ch.native_accuracy?.mean_de00}</div><div class="kpi-sub">P95 ${ch.native_accuracy?.p95_de00}</div></div>
                                <div class="kpi"><div class="kpi-label">拟合 Gamma (RGB)</div><div class="kpi-val mono">${(ch.fitted_gamma || []).join("/")}</div><div class="kpi-sub">GPR 残差 ${ch.gpr_residual_enabled ? "启用" : "关闭"}</div></div>
                                <div class="kpi"><div class="kpi-label">模型拟合残差</div><div class="kpi-val" style="color:var(--green)">ΔE ${ch.model_fit_accuracy?.mean_de00}</div><div class="kpi-sub">${ch.n_patches} 色块</div></div>
                                <div class="kpi"><div class="kpi-label">亮度漂移预测</div><div class="kpi-val">${ch.drift_forecast?.available ? `${ch.drift_forecast.luminance_drift_per_30d} nit/月` : "样本不足"}</div><div class="kpi-sub">${esc(ch.drift_forecast?.recommended_recalibrate_by ? `建议复校 ${ch.drift_forecast.recommended_recalibrate_by}` : ch.drift_forecast?.message || "")}</div></div>
                              </div>`
                            : ""
                        }
                      </div>
                    `;
                  })
                  .join("")}
              </div>`
            : `<div style="color:var(--label-2);font-size:12px">暂无显示器档案，请在左侧创建一台设计或软打样显示器。</div>`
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

  renderToolbar();
  if (activeSub === "display") await renderDisplaySub(true);
  else await renderSpectralSub(true);

  return () => { runSubCleanups(); };
}
