/* 工厂生产 ②：分色与专色（单色 CMYK 配方计算 / 专色表批量核验 · 打样实测纠偏） */

import { apiGet, apiPost, apiPostRaw } from "../../api.js";
import {
  bindDisclosures,
  disclosure,
  emptyState,
  esc,
  labToCss,
  segmented,
  statusBadge,
  toast,
} from "../../components.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import { getActiveProcess, setSelection, subscribe, updateProbeLab } from "../../state.js";
import { formatVerdict, GCR_LIST } from "../../terminology.js";
import { workspaceCache } from "../../workspace-cache.js";

const PRESETS = [
  { label: "中性灰 L50", lab: [50.0, 0.0, 0.0] },
  { label: "暖肤色", lab: [68.0, 14.0, 18.0] },
  { label: "深暖褐", lab: [38.0, 12.0, 15.0] },
  { label: "品牌红", lab: [48.0, 56.0, 34.0] },
  { label: "森林绿", lab: [45.0, -32.0, 20.0] },
];

export async function renderFactorySeparationView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const store = workspaceCache.separation;
  const form = store.form;

  const qMode = ctx.query?.mode;
  if (qMode !== "spot" && qMode !== "single") {
    const saved = localStorage.getItem("cw.sep.mode") === "spot" ? "spot" : "single";
    location.replace(`#/factory/separation?mode=${saved}`);
    return;
  }
  const mode = qMode;
  try { localStorage.setItem("cw.sep.mode", mode); } catch (_) {}

  let selectedSpotIdx = -1;
  let history = [];

  function renderToolbar() {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="sep-mode-slot"></span></div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">
        ${
          mode === "single"
            ? `<button class="btn btn-sm" id="sep-go-lab-k" type="button">${icon("chart")}<span>实验室黑版曲线</span></button>`
            : ""
        }
      </div>
    `;
    const seg = segmented(
      [
        { value: "single", label: "单色算配方", iconName: "sliders" },
        { value: "spot", label: "专色批量核验", iconName: "target" },
      ],
      mode,
      (nextMode) => {
        if (nextMode === mode) return;
        try { localStorage.setItem("cw.sep.mode", nextMode); } catch (_) {}
        navigate(`#/factory/separation?mode=${nextMode}`);
      }
    );
    toolbar.querySelector("#sep-mode-slot").replaceWith(seg);
    toolbar.querySelector("#sep-go-lab-k")?.addEventListener("click", () => navigate("#/lab/diagnostics"));
  }

  function renderLeftActions() {
    if (!leftActions) return;
    leftActions.hidden = false;
    if (mode === "single") {
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="sep-solve" type="button">
          ${icon("sliders")}<span>计算 CMYK 配方</span>
        </button>
      `;
      leftActions.querySelector("#sep-solve").addEventListener("click", runSolve);
    } else {
      leftActions.innerHTML = `
        <button class="btn btn-primary btn-block" id="sep-spot-run" type="button">
          ${icon("target")}<span>开始核验专色表</span>
        </button>
      `;
      leftActions.querySelector("#sep-spot-run").addEventListener("click", () => {
        if (store.lastSpotFile) {
          runSpotVerify(store.lastSpotFile.name, store.lastSpotFile.bytes);
        } else {
          leftPanel.querySelector("#sep-cxf-file")?.click();
        }
      });
    }
  }

  function renderLeft() {
    if (mode === "single") {
      const targetHtml = `
        <div class="row-wrap">
          ${PRESETS.map(
            (p, i) => `<button class="btn btn-sm" type="button" data-preset="${i}">${esc(p.label)}</button>`
          ).join("")}
        </div>
        <div class="field">
          <label for="sep-label">色样名称</label>
          <input class="input" id="sep-label" value="${esc(form.label)}">
        </div>
        <div class="grid-3">
          <div class="field"><label for="sep-L">L*</label><input class="input" type="number" step="0.5" min="0" max="100" id="sep-L" value="${form.L}"></div>
          <div class="field"><label for="sep-a">a*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-a" value="${form.a}"></div>
          <div class="field"><label for="sep-b">b*</label><input class="input" type="number" step="0.5" min="-128" max="128" id="sep-b" value="${form.b}"></div>
        </div>
      `;

      const constraintHtml = `
        <div class="field">
          <label><span>总墨量上限 TAC</span><span class="mono" id="sep-tac-val">${form.tac_limit}%</span></label>
          <input type="range" id="sep-tac" min="180" max="400" step="10" value="${form.tac_limit}">
        </div>
        <div class="field">
          <label for="sep-gcr">黑版替代策略（GCR）</label>
          <select class="input" id="sep-gcr">
            ${GCR_LIST.map(
              (g) => `<option value="${esc(g.id)}" ${form.gcr_strategy === g.id ? "selected" : ""}>${esc(g.factory)}</option>`
            ).join("")}
          </select>
        </div>
        <div class="grid-2">
          <div class="field"><label for="sep-tol">容差 ΔE</label><input class="input" type="number" step="0.1" min="0.2" max="10" id="sep-tol" value="${form.tolerance}"></div>
          <div class="field">
            <label for="sep-method">色差公式</label>
            <select class="input" id="sep-method">
              <option value="cie2000" ${form.method === "cie2000" ? "selected" : ""}>CIEDE2000</option>
              <option value="cie1976" ${form.method === "cie1976" ? "selected" : ""}>CIE76</option>
              <option value="cmc" ${form.method === "cmc" ? "selected" : ""}>CMC</option>
            </select>
          </div>
        </div>
      `;

      leftPanel.innerHTML =
        disclosure("目标颜色", targetHtml, true, "factory.sep.target") +
        disclosure("印前分色约束", constraintHtml, true, "factory.sep.constraints");
      bindDisclosures(leftPanel);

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
    } else {
      const stagedName = store.lastSpotFile?.name || "";
      const spotFormHtml = `
        <div class="dropzone" id="sep-cxf-drop">
          <div style="font-size:12px;font-weight:600">${esc(stagedName || "上传专色表（.cxf / .xml / .csv）")}</div>
          <div style="font-size:11px;margin-top:3px">批量判断哪些专色可用四色模拟、哪些必须开专色版</div>
          <input type="file" id="sep-cxf-file" accept=".cxf,.xml,.csv,.tsv" hidden>
        </div>
        <div class="field">
          <label for="sep-spot-tol">四色可达容差（ΔE00）</label>
          <input class="input" type="number" step="0.1" min="0.2" max="20" id="sep-spot-tol" value="${form.tolerance}">
        </div>
      `;
      leftPanel.innerHTML = disclosure("客户专色表", spotFormHtml, true, "factory.sep.spot");
      bindDisclosures(leftPanel);

      const drop = leftPanel.querySelector("#sep-cxf-drop");
      const finp = leftPanel.querySelector("#sep-cxf-file");
      const handleFile = async (f) => {
        if (!f) return;
        const bytes = await f.arrayBuffer();
        store.lastSpotFile = { name: f.name, bytes };
        renderLeft();
        await runSpotVerify(f.name, bytes);
      };
      drop.addEventListener("click", () => finp.click());
      drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
      drop.addEventListener("drop", async (e) => {
        e.preventDefault();
        drop.classList.remove("drag");
        await handleFile(e.dataTransfer?.files?.[0]);
      });
      finp.addEventListener("change", async () => {
        await handleFile(finp.files?.[0]);
      });
      leftPanel.querySelector("#sep-spot-tol").addEventListener("change", (e) => {
        form.tolerance = Number(e.target.value) || 2.0;
      });
    }
  }

  async function runSpotVerify(filename, bytes) {
    const proc = getActiveProcess();
    if (!proc) return toast("请先选择目标印刷工艺", "warn");
    const btn = leftActions?.querySelector("#sep-spot-run");
    if (btn) btn.disabled = true;
    try {
      store.lastSpot = await apiPostRaw(
        "/api/files/spot-check/cxf",
        { process_id: proc.id, filename, tolerance: form.tolerance },
        bytes,
        { signal: ctx.signal }
      );
      selectedSpotIdx = -1;
      toast(`已核验 ${store.lastSpot.items?.length || 0} 个专色`, "ok");
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "专色核验失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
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
      toast("请先在「工艺库」导入印刷工艺 ICC", "warn");
      renderStage();
      return;
    }
    const isCmyk = proc.icc_meta?.device_space === "CMYK";
    updateProbeLab([form.L, form.a, form.b], form.label);

    const btn = leftActions?.querySelector("#sep-solve");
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
      store.lastRecipe = predRes.results?.[0] || null;
      store.lastManifold = manRes;
      store.selectedManifoldIdx = -1;
      await loadHistory();
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "分色计算失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderSpotStage() {
    const spot = store.lastSpot;
    if (!spot) {
      stage.innerHTML = emptyState({
        iconName: "target",
        title: "专色表批量核验",
        desc: "在左侧上传客户 CxF3（.cxf / .xml）或 CSV 专色表，一键检查哪些专色可用四色模拟、哪些超出当前印刷色域需开专色版。",
        action: `<button class="btn btn-primary" id="sep-spot-empty-btn" type="button">选择专色文件</button>`,
      });
      stage.querySelector("#sep-spot-empty-btn")?.addEventListener("click", () => {
        leftPanel.querySelector("#sep-cxf-file")?.click();
      });
      return;
    }

    const allItems = Array.isArray(spot.items) ? spot.items : [];
    const oogCount = allItems.filter((it) => !it.in_gamut).length;
    const filtered = store.spotOnlyOog ? allItems.filter((it) => !it.in_gamut) : allItems.slice();

    const dir = store.spotSortDir === "asc" ? 1 : -1;
    filtered.sort((a, b) => {
      if (store.spotSortKey === "name") {
        return String(a.name || "").localeCompare(String(b.name || ""), "zh-CN") * dir;
      }
      return (Number(a.delta_e ?? -1) - Number(b.delta_e ?? -1)) * dir;
    });

    const sortArrow = (key) => (store.spotSortKey === key ? (store.spotSortDir === "asc" ? " ▲" : " ▼") : "");
    const verdictLabel = formatVerdict(spot.verdict, "factory");

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("target")}专色核验结果（${esc(spot.palette?.filename || "专色表")}）</div>
            <div class="card-sub">共 ${allItems.length} 个专色 · 需专色油墨（超四色色域）${oogCount} 个</div>
          </div>
          <div class="row-wrap">
            <label class="row" style="font-size:12px;cursor:pointer">
              <input type="checkbox" id="sep-spot-only-oog" ${store.spotOnlyOog ? "checked" : ""}>
              <span>只看超色域（${oogCount}）</span>
            </label>
            <span class="badge ${spot.verdict === "verified" ? "badge-green" : "badge-orange"}">${esc(verdictLabel)}</span>
          </div>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead>
              <tr>
                <th class="sortable" data-sort="name">专色名称${sortArrow("name")}</th>
                <th>色块</th>
                <th>目标 Lab</th>
                <th class="sortable" data-sort="delta_e">四色模拟 ΔE00${sortArrow("delta_e")}</th>
                <th>结论</th>
                <th>推荐四色网点</th>
              </tr>
            </thead>
            <tbody>
              ${
                filtered.length
                  ? filtered
                      .map((it, idx) => {
                        const lab = Array.isArray(it.target_lab) ? it.target_lab : null;
                        return `
                          <tr class="clickable ${selectedSpotIdx === idx ? "is-selected" : ""}" data-spot-idx="${idx}">
                            <td><strong>${esc(it.name)}</strong></td>
                            <td>${lab ? `<span class="swatch" style="display:inline-block;width:18px;height:18px;vertical-align:middle;background:${labToCss(lab)}"></span>` : "—"}</td>
                            <td class="mono">${lab ? lab.map((v) => Number(v).toFixed(1)).join(", ") : "—"}</td>
                            <td class="mono">${it.delta_e ?? "—"}</td>
                            <td>${it.in_gamut ? '<span class="badge badge-green">四色可达</span>' : '<span class="badge badge-orange">需专色油墨</span>'}</td>
                            <td class="mono">${it.recipe ? Object.entries(it.recipe).map(([k, v]) => `${esc(k)}${esc(v)}`).join(" ") : "—"}</td>
                          </tr>
                        `;
                      })
                      .join("")
                  : `<tr><td colspan="6" style="color:var(--label-2)">当前筛选下没有匹配的专色</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    stage.querySelector("#sep-spot-only-oog")?.addEventListener("change", (e) => {
      store.spotOnlyOog = e.target.checked;
      selectedSpotIdx = -1;
      renderSpotStage();
    });

    stage.querySelectorAll("th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sort;
        if (store.spotSortKey === key) {
          store.spotSortDir = store.spotSortDir === "asc" ? "desc" : "asc";
        } else {
          store.spotSortKey = key;
          store.spotSortDir = key === "name" ? "asc" : "desc";
        }
        selectedSpotIdx = -1;
        renderSpotStage();
      });
    });

    stage.querySelectorAll("tr[data-spot-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const idx = Number(tr.dataset.spotIdx);
        const it = filtered[idx];
        if (!it) return;
        selectedSpotIdx = idx;
        stage.querySelectorAll("tr[data-spot-idx]").forEach((r) =>
          r.classList.toggle("is-selected", Number(r.dataset.spotIdx) === idx)
        );
        const lab = Array.isArray(it.target_lab) && it.target_lab.length === 3 ? it.target_lab : null;
        setSelection({
          title: it.name || "专色",
          rows: [
            ["目标 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
            ["四色模拟 ΔE00", String(it.delta_e ?? "—")],
            ["判断结论", it.in_gamut ? "四色可模拟" : "超出四色色域（建议专色油墨）"],
            ["推荐四色网点", it.recipe ? Object.entries(it.recipe).map(([k, v]) => `${k}${v}%`).join(" ") : "—"],
            ...(it.metamerism_max_de != null ? [["跨光源跳色风险 ΔE", String(it.metamerism_max_de)]] : []),
          ],
          lab,
        });
      });
    });
  }

  function renderStage() {
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "sliders",
        title: "尚未导入印刷工艺 ICC",
        desc: "请先在「工艺库」导入印刷机 ICC 文件，再计算 CMYK 分色配方或核验专色表。",
        action: `<a class="btn btn-primary" href="#/factory/processes">前往工艺库导入</a>`,
      });
      return;
    }

    if (mode === "spot") {
      renderSpotStage();
      return;
    }

    const lastRecipe = store.lastRecipe;
    const lastManifold = store.lastManifold;
    const activePt =
      store.selectedManifoldIdx >= 0 && lastManifold?.points?.[store.selectedManifoldIdx]
        ? lastManifold.points[store.selectedManifoldIdx]
        : null;
    const shownRecipe = activePt ? activePt.recipe : lastRecipe?.recipe;
    const shownLab = activePt ? activePt.predicted_lab : lastRecipe?.predicted_lab;
    const shownDe = activePt ? activePt.delta_e : lastRecipe?.delta_e;
    const shownTac = shownRecipe
      ? Object.values(shownRecipe).reduce((s, v) => s + Number(v || 0), 0)
      : 0;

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
      : `<div style="color:var(--label-2);font-size:12px">点击左侧「计算 CMYK 配方」生成分色结果。</div>`;

    const quickKBar = lastManifold
      ? `
        <div class="row-wrap" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--separator);justify-content:space-between">
          <span style="font-size:11.5px;color:var(--label-2)">
            黑版可选范围：${lastManifold.feasible_k_range ? `${lastManifold.feasible_k_range[0]}% – ${lastManifold.feasible_k_range[1]}%` : "无满足容差区间"}
            · 最高可省墨 ${lastManifold.ink_saving_potential_pct}%
          </span>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" id="fsep-pick-tac" type="button">用最省彩墨方案</button>
            <button class="btn btn-sm" id="fsep-pick-sens" type="button">用最稳机台方案</button>
            <button class="btn btn-sm" id="fsep-open-lab" type="button">看完整曲线</button>
          </div>
        </div>
      `
      : "";

    const historyTableHtml = `
      <div class="table-wrap">
        <table class="tbl">
          <thead><tr><th>色样名称</th><th>目标 Lab</th><th>CMYK 网点</th><th>ΔE</th><th>达标</th></tr></thead>
          <tbody>
            ${
              history.length
                ? history
                    .map(
                      (r, i) => `
                  <tr class="clickable" data-hist-idx="${i}">
                    <td>${esc(r.label || "未命名")}</td>
                    <td class="mono">${(r.target_lab || []).map((v) => esc(Number(v).toFixed(1))).join(", ")}</td>
                    <td class="mono">${Object.entries(r.recipe || {}).map(([k, v]) => `${esc(k)}${esc(v)}`).join(" ")}</td>
                    <td class="mono">${esc(r.delta_e)}</td>
                    <td>${statusBadge(Number(r.delta_e), Number(r.tolerance || 2))}</td>
                  </tr>
                `
                    )
                    .join("")
                : `<tr><td colspan="5" style="color:var(--label-2)">暂无历史记录</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;

    stage.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("target")}推荐分色配方（设备网点值）</div>
              <div class="card-sub">
                ${lastRecipe?.flywheel?.applied ? `<strong style="color:var(--green)">已启用机台校准 v${lastRecipe.flywheel.version}</strong>` : "标准 ICC 引擎"}
                ${activePt ? ` · 已切换黑版 K=${activePt.k_pct}%` : ""}
              </div>
            </div>
            ${shownDe != null ? statusBadge(shownDe, form.tolerance) : ""}
          </div>
          <div class="row" style="margin-bottom:10px">
            <div class="swatch" style="background:${labToCss([form.L, form.a, form.b])}" title="目标色"></div>
            <div class="swatch" style="background:${shownLab ? labToCss(shownLab) : "var(--surface-3)"}" title="预测印刷色"></div>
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
                lastRecipe?.recipe_id
                  ? `<a class="btn btn-sm" href="/api/recipes/${encodeURIComponent(lastRecipe.recipe_id)}/export?format=md" target="_blank">导出配方单</a>`
                  : ""
              }
            </div>
          `
              : ""
          }
          ${quickKBar}
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">${icon("check")}打样实测纠偏</div>
              <div class="card-sub">按左侧配方打样后，填入分光光度计实测 Lab 自动修正网点值</div>
            </div>
          </div>
          <div class="grid-3" style="margin-bottom:10px">
            <div class="field"><label for="ver-L">实测 L*</label><input class="input" type="number" step="0.1" id="ver-L" value="${shownLab ? shownLab[0] : form.L}"></div>
            <div class="field"><label for="ver-a">实测 a*</label><input class="input" type="number" step="0.1" id="ver-a" value="${shownLab ? shownLab[1] : form.a}"></div>
            <div class="field"><label for="ver-b">实测 b*</label><input class="input" type="number" step="0.1" id="ver-b" value="${shownLab ? shownLab[2] : form.b}"></div>
          </div>
          <button class="btn btn-block" id="ver-submit" type="button" ${lastRecipe?.recipe_id ? "" : "disabled"}>计算修正后配方</button>
          <div id="ver-out" style="margin-top:8px;font-size:12px;color:var(--label-2)"></div>
        </div>
      </div>

      ${disclosure(`最近配方记录（${history.length}）`, historyTableHtml, false, "factory.sep.history")}
    `;

    bindDisclosures(stage);

    const pickByK = (recK) => {
      if (!lastManifold || recK == null) return;
      const idx = lastManifold.points.findIndex((p) => p.k_pct === recK);
      if (idx < 0) return;
      store.selectedManifoldIdx = idx;
      const pt = lastManifold.points[idx];
      setSelection({
        title: `已选黑版方案（K=${pt.k_pct}%）`,
        rows: [
          ...Object.entries(pt.recipe || {}).map(([ch, v]) => [`通道 ${ch}`, `${Number(v).toFixed(1)}%`]),
          ["总墨量 TAC", `${Number(pt.tac ?? 0).toFixed(1)}%`],
          ["模拟色差 ΔE", String(pt.delta_e ?? "—")],
        ],
        lab: Array.isArray(pt.predicted_lab) ? pt.predicted_lab : null,
      });
      renderStage();
    };

    stage.querySelector("#fsep-pick-tac")?.addEventListener("click", () => {
      pickByK(lastManifold?.recommended?.min_tac?.k_pct);
    });
    stage.querySelector("#fsep-pick-sens")?.addEventListener("click", () => {
      pickByK(lastManifold?.recommended?.min_sensitivity?.k_pct);
    });
    stage.querySelector("#fsep-open-lab")?.addEventListener("click", () => navigate("#/lab/diagnostics"));

    stage.querySelector("#ver-submit")?.addEventListener("click", async () => {
      if (!store.lastRecipe?.recipe_id) return;
      const mLab = [
        Number(stage.querySelector("#ver-L").value) || 0,
        Number(stage.querySelector("#ver-a").value) || 0,
        Number(stage.querySelector("#ver-b").value) || 0,
      ];
      try {
        const v = await apiPost("/api/recipes/verify", {
          recipe_id: store.lastRecipe.recipe_id,
          measured_lab: mLab,
        });
        const out = stage.querySelector("#ver-out");
        if (out) {
          out.innerHTML = `<div class="issue ${v.improved ? "issue-ok" : "issue-warn"}">
            实测色差 ΔE ${v.delta_e_measured} → 修正预测 ΔE ${v.delta_e_corrected}；建议调整为：
            <span class="mono">${Object.entries(v.corrected_recipe || {}).map(([k, val]) => `${esc(k)}${val}%`).join(" ")}</span>
          </div>`;
        }
        toast("已生成修正配方", "ok");
      } catch (e) {
        toast(e.message || "纠偏计算失败", "err");
      }
    });

    stage.querySelectorAll("[data-hist-idx]").forEach((row) => {
      row.addEventListener("click", () => {
        const r = history[Number(row.dataset.histIdx)];
        if (!r) return;
        const lab = Array.isArray(r.target_lab) && r.target_lab.length === 3 ? r.target_lab : null;
        if (lab) updateProbeLab(lab, r.label || "历史配方");
        setSelection({
          title: `历史配方 · ${r.label || "未命名"}`,
          rows: [
            ["目标 Lab", lab ? `[${lab.map((v) => Number(v).toFixed(1)).join(", ")}]` : "—"],
            ["CMYK 网点", Object.entries(r.recipe || {}).map(([k, v]) => `${k}${v}%`).join(" ")],
            ["模拟色差 ΔE", String(r.delta_e ?? "—")],
            ["容差", String(r.tolerance ?? "—")],
          ],
          lab,
        });
      });
    });
  }

  renderToolbar();
  renderLeftActions();
  renderLeft();
  if (mode === "single") {
    await loadHistory();
    renderStage();
    if (getActiveProcess() && !store.lastRecipe) await runSolve();
  } else {
    renderStage();
  }

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "flywheel") {
      if (mode === "single") runSolve();
      else renderStage();
    }
  });

  return () => { unsub(); };
}
