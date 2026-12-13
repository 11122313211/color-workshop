/* 工作区 ②：分色与 K-流形（TAC/GCR 约束分色 · 交互式 1D 同色异谱 K-流形 · CxF3 专色核验 · 实测验证闭环） */

import { apiGet, apiPost, apiPostRaw } from "../api.js";
import { drawKManifoldChart } from "../charts.js";
import { emptyState, esc, labToCss, observeRedraw, statusBadge, toast } from "../components.js";
import { icon } from "../icons.js";
import { getActiveProcess, state, subscribe, updateProbeLab } from "../state.js";

const PRESETS = [
  { label: "中性灰 L50", lab: [50.0, 0.0, 0.0] },
  { label: "暖肤色", lab: [68.0, 14.0, 18.0] },
  { label: "深暖褐", lab: [38.0, 12.0, 15.0] },
  { label: "品牌红", lab: [48.0, 56.0, 34.0] },
  { label: "森林绿", lab: [45.0, -32.0, 20.0] },
];

export async function renderSeparationView(stage, leftPanel, ctx) {
  let form = {
    label: "中性灰 L50",
    L: 50.0,
    a: 0.0,
    b: 0.0,
    tac_limit: 280,
    gcr_strategy: "medium",
    tolerance: 1.5,
    method: "cie2000",
  };
  let lastRecipe = null;
  let lastManifold = null;
  let selectedManifoldIdx = -1;
  let lastSpot = null;
  let history = [];
  let disposeChartRedraw = null;

  function renderLeft() {
    leftPanel.innerHTML = `
      <div class="sec-title">目标色（D50 CIELAB）</div>
      <div class="row-wrap">
        ${PRESETS.map(
          (p, i) => `<button class="btn btn-sm" type="button" data-preset="${i}">${esc(p.label)}</button>`
        ).join("")}
      </div>
      <div class="field">
        <label>色样名称</label>
        <input class="input" id="sep-label" value="${esc(form.label)}">
      </div>
      <div class="grid-3">
        <div class="field"><label>L*</label><input class="input" type="number" step="0.5" min="0" max="100" id="sep-L" value="${form.L}"></div>
        <div class="field"><label>a*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-a" value="${form.a}"></div>
        <div class="field"><label>b*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-b" value="${form.b}"></div>
      </div>

      <div class="sec-title">印刷分色约束（CMYK）</div>
      <div class="field">
        <label><span>总墨量上限 TAC</span><span class="mono" id="sep-tac-val">${form.tac_limit}%</span></label>
        <input type="range" id="sep-tac" min="180" max="400" step="10" value="${form.tac_limit}">
      </div>
      <div class="field">
        <label>GCR 灰成分替代策略</label>
        <select class="input" id="sep-gcr">
          <option value="none" ${form.gcr_strategy === "none" ? "selected" : ""}>none · 最小 K（优先彩墨）</option>
          <option value="light" ${form.gcr_strategy === "light" ? "selected" : ""}>light · 轻度 GCR（25%）</option>
          <option value="medium" ${form.gcr_strategy === "medium" ? "selected" : ""}>medium · 中度 GCR（50%）</option>
          <option value="heavy" ${form.gcr_strategy === "heavy" ? "selected" : ""}>heavy · 重度 GCR（75%）</option>
          <option value="max_k" ${form.gcr_strategy === "max_k" ? "selected" : ""}>max_k · 最大黑版（最省墨）</option>
          <option value="min_sensitivity" ${form.gcr_strategy === "min_sensitivity" ? "selected" : ""}>min_sensitivity · 最抗机台漂移</option>
        </select>
      </div>
      <div class="grid-2">
        <div class="field"><label>容差 ΔE</label><input class="input" type="number" step="0.1" min="0.2" max="10" id="sep-tol" value="${form.tolerance}"></div>
        <div class="field">
          <label>色差公式</label>
          <select class="input" id="sep-method">
            <option value="cie2000" ${form.method === "cie2000" ? "selected" : ""}>CIEDE2000</option>
            <option value="cie1976" ${form.method === "cie1976" ? "selected" : ""}>CIE76</option>
            <option value="cmc" ${form.method === "cmc" ? "selected" : ""}>CMC</option>
          </select>
        </div>
      </div>

      <button class="btn btn-primary btn-block" id="sep-solve" type="button">
        ${icon("sliders")}<span>求解约束分色 &amp; 扫描 K-流形</span>
      </button>

      <div class="sec-title">专色 / CxF3 批量色域核验</div>
      <div class="dropzone" id="sep-cxf-drop">
        <div style="font-size:12px;font-weight:500">上传 ISO 17972 CxF3 (.cxf/.xml) 或 CSV</div>
        <div style="font-size:11px;margin-top:2px">核验四色可达 ΔE00 与光源偏移</div>
        <input type="file" id="sep-cxf-file" accept=".cxf,.xml,.csv,.tsv" hidden>
      </div>
    `;

    leftPanel.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = PRESETS[Number(btn.dataset.preset)];
        form.label = p.label;
        [form.L, form.a, form.b] = p.lab;
        renderLeft();
        runSolve();
      });
    });
    leftPanel.querySelector("#sep-label").addEventListener("input", (e) => { form.label = e.target.value; });
    leftPanel.querySelector("#sep-L").addEventListener("change", (e) => { form.L = Number(e.target.value) || 0; });
    leftPanel.querySelector("#sep-a").addEventListener("change", (e) => { form.a = Number(e.target.value) || 0; });
    leftPanel.querySelector("#sep-b").addEventListener("change", (e) => { form.b = Number(e.target.value) || 0; });
    leftPanel.querySelector("#sep-tac").addEventListener("input", (e) => {
      form.tac_limit = Number(e.target.value);
      leftPanel.querySelector("#sep-tac-val").textContent = `${form.tac_limit}%`;
    });
    leftPanel.querySelector("#sep-gcr").addEventListener("change", (e) => { form.gcr_strategy = e.target.value; });
    leftPanel.querySelector("#sep-tol").addEventListener("change", (e) => { form.tolerance = Number(e.target.value) || 1.5; });
    leftPanel.querySelector("#sep-method").addEventListener("change", (e) => { form.method = e.target.value; });
    leftPanel.querySelector("#sep-solve").addEventListener("click", runSolve);

    const drop = leftPanel.querySelector("#sep-cxf-drop");
    const finp = leftPanel.querySelector("#sep-cxf-file");
    drop.addEventListener("click", () => finp.click());
    finp.addEventListener("change", async () => {
      const f = finp.files?.[0];
      if (!f) return;
      const proc = getActiveProcess();
      if (!proc) return toast("请先选择目标工艺", "warn");
      try {
        const bytes = await f.arrayBuffer();
        lastSpot = await apiPostRaw(
          "/api/files/spot-check/cxf",
          { process_id: proc.id, filename: f.name, tolerance: form.tolerance },
          bytes,
          { signal: ctx.signal }
        );
        toast(`已核验 ${lastSpot.items?.length || 0} 个专色`, "ok");
        renderStage();
      } catch (e) {
        if (e.name !== "AbortError") toast(e.message || "CxF 核验失败", "err");
      }
    });
  }

  async function loadHistory() {
    const proc = getActiveProcess();
    if (!proc) { history = []; return; }
    try {
      const list = await apiGet(`/api/recipes?process_id=${encodeURIComponent(proc.id)}`, { signal: ctx.signal });
      history = Array.isArray(list) ? list.slice(0, 8) : [];
    } catch (_) { history = []; }
  }

  async function runSolve() {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先在「设备与光谱实验室」导入工艺 ICC", "warn");
      renderStage();
      return;
    }
    const isCmyk = proc.icc_meta?.device_space === "CMYK";
    updateProbeLab([form.L, form.a, form.b], form.label);

    const btn = leftPanel.querySelector("#sep-solve");
    if (btn) btn.disabled = true;
    try {
      const predReq = {
        process_id: proc.id,
        targets: [{ label: form.label, lab: [form.L, form.a, form.b] }],
        tolerance: form.tolerance,
        method: form.method,
      };
      if (isCmyk) {
        predReq.tac_limit = form.tac_limit;
        predReq.gcr_strategy = form.gcr_strategy;
      }
      const [predRes, manRes] = await Promise.all([
        apiPost("/api/recipes/predict", predReq, { signal: ctx.signal }),
        isCmyk
          ? apiPost(
              "/api/recipes/k-manifold",
              {
                process_id: proc.id,
                lab: [form.L, form.a, form.b],
                tac_limit: form.tac_limit,
                tolerance: form.tolerance,
                method: form.method,
              },
              { signal: ctx.signal }
            )
          : Promise.resolve(null),
      ]);
      lastRecipe = predRes.results?.[0] || null;
      lastManifold = manRes;
      if (lastManifold && lastRecipe?.recipe?.K != null) {
        let bestI = 0;
        let bestD = Infinity;
        lastManifold.points.forEach((p, i) => {
          const d = Math.abs(p.k_pct - lastRecipe.recipe.K);
          if (d < bestD) { bestD = d; bestI = i; }
        });
        selectedManifoldIdx = bestI;
      } else {
        selectedManifoldIdx = -1;
      }
      await loadHistory();
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "分色求解失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderStage() {
    if (disposeChartRedraw) { disposeChartRedraw(); disposeChartRedraw = null; }
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "sliders",
        title: "尚未配置目标印刷工艺",
        desc: "请先在「设备与光谱实验室」导入 CMYK 或 RGB ICC 工艺，即可使用 TAC/GCR 分色与 K-流形分析。",
        action: `<a class="btn btn-primary" href="#/lab">前往导入 ICC</a>`,
      });
      return;
    }

    const activePt = selectedManifoldIdx >= 0 && lastManifold?.points?.[selectedManifoldIdx]
      ? lastManifold.points[selectedManifoldIdx]
      : null;
    const shownRecipe = activePt ? activePt.recipe : lastRecipe?.recipe;
    const shownLab = activePt ? activePt.predicted_lab : lastRecipe?.predicted_lab;
    const shownDe = activePt ? activePt.delta_e : lastRecipe?.delta_e;
    const shownTac = shownRecipe
      ? Object.values(shownRecipe).reduce((s, v) => s + Number(v || 0), 0)
      : 0;
    const cMeta = lastRecipe?.constraints;

    const barsHtml = shownRecipe
      ? Object.entries(shownRecipe)
          .map(
            ([ch, val]) => `
          <div class="ink-bar-row">
            <strong class="mono">${esc(ch)}</strong>
            <div class="ink-track"><div class="ink-fill ink-${esc(ch)}" style="width:${Math.min(100, Math.max(0, Number(val)))}%"></div></div>
            <span class="mono" style="text-align:right">${Number(val).toFixed(1)}%</span>
          </div>
        `
          )
          .join("")
      : `<div style="color:var(--label-2);font-size:12px">点击左侧「求解约束分色 &amp; 扫描 K-流形」开始计算。</div>`;

    stage.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("target")}分色配方（设备通道值）</div>
              <div class="card-sub">
                ${lastRecipe?.flywheel?.applied ? `<strong style="color:var(--green)">飞轮 v${lastRecipe.flywheel.version} 实时驱动</strong>` : "M1 float64 ICC 引擎"}
                ${activePt ? ` · 已手动锁定 K=${activePt.k_pct}%` : ""}
              </div>
            </div>
            ${shownDe != null ? statusBadge(shownDe, form.tolerance) : ""}
          </div>
          <div class="row" style="margin-bottom:10px">
            <div class="swatch" style="background:${labToCss([form.L, form.a, form.b])}" title="目标色"></div>
            <div class="swatch" style="background:${shownLab ? labToCss(shownLab) : "var(--surface-3)"}" title="预测色"></div>
            <div style="font-size:12px;color:var(--label-2)">
              <div>目标 Lab：<span class="mono">[${form.L.toFixed(1)}, ${form.a.toFixed(1)}, ${form.b.toFixed(1)}]</span></div>
              <div>预测 Lab：<span class="mono">${shownLab ? `[${shownLab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"}</span></div>
            </div>
          </div>
          <div class="ink-bars">${barsHtml}</div>
          ${
            shownRecipe
              ? `
            <div class="row-wrap" style="margin-top:10px;justify-content:space-between">
              <span class="pill ${shownTac <= form.tac_limit + 0.5 ? "pill-green" : "pill-red"}">总墨量 TAC ${shownTac.toFixed(1)}%</span>
              ${
                activePt || cMeta
                  ? `<span class="pill pill-blue">漂移灵敏度 ${(activePt?.sensitivity_per_1pct ?? cMeta?.sensitivity_per_1pct ?? "—")} ΔE/1%</span>`
                  : ""
              }
              ${
                lastRecipe?.recipe_id
                  ? `<a class="btn btn-sm" href="/api/recipes/${encodeURIComponent(lastRecipe.recipe_id)}/export?format=md" target="_blank">导出配方单</a>`
                  : ""
              }
            </div>
          `
              : ""
          }
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("check")}打样实测回填闭环</div>
              <div class="card-sub">输入分光光度计实测 Lab，自动计算模型误差修正配方</div>
            </div>
          </div>
          <div class="grid-3" style="margin-bottom:8px">
            <div class="field"><label>实测 L*</label><input class="input" type="number" step="0.1" id="ver-L" value="${shownLab ? shownLab[0] : form.L}"></div>
            <div class="field"><label>实测 a*</label><input class="input" type="number" step="0.1" id="ver-a" value="${shownLab ? shownLab[1] : form.a}"></div>
            <div class="field"><label>实测 b*</label><input class="input" type="number" step="0.1" id="ver-b" value="${shownLab ? shownLab[2] : form.b}"></div>
          </div>
          <button class="btn btn-block" id="ver-submit" type="button" ${lastRecipe?.recipe_id ? "" : "disabled"}>提交实测并生成修正配方</button>
          <div id="ver-out" style="margin-top:8px;font-size:12px;color:var(--label-2)"></div>
        </div>
      </div>

      ${
        lastManifold
          ? `
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("chart")}一维同色异谱 K-流形（点击任意 K 点即时锁定配方）</div>
              <div class="card-sub">
                可行黑版区间：<strong>${lastManifold.feasible_k_range ? `${lastManifold.feasible_k_range[0]}% – ${lastManifold.feasible_k_range[1]}%` : "无满足容差区间"}</strong>
                · 最大省墨潜力 <strong>${lastManifold.ink_saving_potential_pct}%</strong>
              </div>
            </div>
            <div class="row-wrap">
              <button class="btn btn-sm" id="man-pick-tac" type="button">选最省墨 K</button>
              <button class="btn btn-sm" id="man-pick-sens" type="button">选最抗漂移 K</button>
            </div>
          </div>
          <canvas id="k-manifold-canvas" style="width:100%;height:260px;display:block;cursor:crosshair"></canvas>
        </div>
      `
          : ""
      }

      ${
        lastSpot
          ? `
        <div class="card">
          <div class="card-head">
            <div class="card-title">${icon("target")}CxF3 / 专色核验结果（${esc(lastSpot.palette?.filename || "")}）</div>
            <span class="badge ${lastSpot.verdict === "verified" ? "badge-green" : "badge-orange"}">${esc(lastSpot.verdict)}</span>
          </div>
          <div class="table-wrap">
            <table class="tbl">
              <thead><tr><th>专色名</th><th>目标 Lab</th><th>四色模拟 ΔE00</th><th>判定</th><th>推荐分色</th></tr></thead>
              <tbody>
                ${(lastSpot.items || [])
                  .slice(0, 20)
                  .map(
                    (it) => `
                  <tr>
                    <td>${esc(it.name)}</td>
                    <td class="mono">${(it.target_lab || []).map((v) => Number(v).toFixed(1)).join(", ")}</td>
                    <td class="mono">${it.delta_e ?? "—"}</td>
                    <td>${it.in_gamut ? '<span class="badge badge-green">色域内</span>' : '<span class="badge badge-orange">超色域</span>'}</td>
                    <td class="mono">${it.recipe ? Object.entries(it.recipe).map(([k, v]) => `${k}${v}`).join(" ") : "—"}</td>
                  </tr>
                `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `
          : ""
      }

      <div class="card">
        <div class="card-head"><div class="card-title">最近配方记录</div></div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>名称</th><th>目标 Lab</th><th>分色值</th><th>ΔE</th><th>状态</th></tr></thead>
            <tbody>
              ${
                history.length
                  ? history
                      .map(
                        (r) => `
                    <tr class="clickable" data-hist-lab="${esc((r.target_lab || []).join(","))}">
                      <td>${esc(r.label || "未命名")}</td>
                      <td class="mono">${(r.target_lab || []).map((v) => esc(Number(v).toFixed(1))).join(", ")}</td>
                      <td class="mono">${Object.entries(r.recipe || {}).map(([k, v]) => `${esc(k)}${esc(v)}`).join(" ")}</td>
                      <td class="mono">${esc(r.delta_e)}</td>
                      <td>${statusBadge(Number(r.delta_e), Number(r.tolerance || 2))}</td>
                    </tr>
                  `
                      )
                      .join("")
                  : `<tr><td colspan="5" style="color:var(--label-2)">暂无历史配方记录</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    // 绑定 K-流形 Canvas 绘制与交互点击
    const canvas = stage.querySelector("#k-manifold-canvas");
    if (canvas && lastManifold) {
      let hits = [];
      const redraw = () => {
        hits = drawKManifoldChart(canvas, lastManifold, {
          selectedIdx: selectedManifoldIdx,
          tacLimit: form.tac_limit,
        });
      };
      redraw();
      disposeChartRedraw = observeRedraw(canvas, redraw);
      ctx.onCleanup(() => { if (disposeChartRedraw) disposeChartRedraw(); });

      canvas.addEventListener("click", (e) => {
        const rect = canvas.getBoundingClientRect();
        const x = e.clientX - rect.left;
        let best = -1;
        let minD = Infinity;
        hits.forEach((h) => {
          const d = Math.abs(h.x - x);
          if (d < minD) { minD = d; best = h.idx; }
        });
        if (best >= 0) {
          selectedManifoldIdx = best;
          renderStage();
        }
      });

      stage.querySelector("#man-pick-tac")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_tac?.k_pct;
        const idx = lastManifold.points.findIndex((p) => p.k_pct === recK);
        if (idx >= 0) { selectedManifoldIdx = idx; renderStage(); }
      });
      stage.querySelector("#man-pick-sens")?.addEventListener("click", () => {
        const recK = lastManifold.recommended?.min_sensitivity?.k_pct;
        const idx = lastManifold.points.findIndex((p) => p.k_pct === recK);
        if (idx >= 0) { selectedManifoldIdx = idx; renderStage(); }
      });
    }

    // 实测验证闭环按钮
    stage.querySelector("#ver-submit")?.addEventListener("click", async () => {
      if (!lastRecipe?.recipe_id) return;
      const mLab = [
        Number(stage.querySelector("#ver-L").value) || 0,
        Number(stage.querySelector("#ver-a").value) || 0,
        Number(stage.querySelector("#ver-b").value) || 0,
      ];
      try {
        const v = await apiPost("/api/recipes/verify", {
          recipe_id: lastRecipe.recipe_id,
          measured_lab: mLab,
        });
        const out = stage.querySelector("#ver-out");
        if (out) {
          out.innerHTML = `<div class="issue ${v.improved ? "issue-ok" : "issue-warn"}">
            实测 ΔE ${v.delta_e_measured} → 修正预测 ΔE ${v.delta_e_corrected}；修正配方：
            <span class="mono">${Object.entries(v.corrected_recipe || {}).map(([k, val]) => `${esc(k)}${val}%`).join(" ")}</span>
          </div>`;
        }
        toast("实测闭环修正已生成", "ok");
      } catch (e) {
        toast(e.message || "验证失败", "err");
      }
    });

    // 点击历史记录送入探针
    stage.querySelectorAll("[data-hist-lab]").forEach((row) => {
      row.addEventListener("click", () => {
        const parts = row.dataset.histLab.split(",").map(Number);
        if (parts.length === 3) updateProbeLab(parts, "历史配方目标");
      });
    });
  }

  renderLeft();
  await loadHistory();
  renderStage();
  if (getActiveProcess()) await runSolve();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "flywheel") runSolve();
  });
  return () => {
    unsub();
    if (disposeChartRedraw) disposeChartRedraw();
  };
}
