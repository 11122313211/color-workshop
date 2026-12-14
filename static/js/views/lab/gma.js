/* 色彩实验室 ②：映射算法量化对比 + 2AFC 真图双盲视觉评测（共享工厂当前图像） */

import { apiDelete, apiGet, apiPost, fileToBase64 } from "../../api.js";
import {
  bindDisclosures,
  confirmDanger,
  disclosure,
  emptyState,
  esc,
  popover,
  safeImageUri,
  toast,
} from "../../components.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import { getActiveProcess, setSelection, state, subscribe } from "../../state.js";
import {
  formatGma,
  formatSrcSpace,
  formatViewingCondition,
  getGmaInfo,
  GMA_LIST,
  SRC_SPACE_LIST,
} from "../../terminology.js";
import {
  ensureSoftproofImage,
  resetSoftproofToBuiltIn,
  setSoftproofImage,
  workspaceCache,
} from "../../workspace-cache.js";

const GMA_IDS = GMA_LIST.map((g) => g.id);
const SCENE_LIST = [
  ["portrait", "人像与肤色"],
  ["packaging", "包装与专色"],
  ["landscape", "风光自然色"],
  ["graphic", "矢量海报"],
  ["general", "通用综合"],
];

export async function renderLabGmaView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const spStore = workspaceCache.softproof;
  const labCache = workspaceCache.lab;
  const form = spStore.form;
  ensureSoftproofImage();

  let selectedGmaMethod = null;
  let btRanking = null;
  let blindLoading = false;

  function renderToolbar() {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start">
        <span style="font-size:12px;color:var(--label-2)">当前测试图：<strong>${esc(spStore.imageName)}</strong></span>
      </div>
      <div class="wb-toolbar-center"></div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="gma-go-factory" type="button">${icon("printer")}<span>在工厂软打样中应用</span></button>
        <button class="btn btn-sm" id="bt-more-menu" type="button" aria-expanded="false"><span>更多</span>${icon("chevronD")}</button>
      </div>
    `;
    toolbar.querySelector("#gma-go-factory")?.addEventListener("click", () => navigate("#/factory/softproof"));

    const moreBtn = toolbar.querySelector("#bt-more-menu");
    moreBtn?.addEventListener("click", () => {
      const proc = getActiveProcess();
      const menu = document.createElement("div");
      menu.style.display = "flex";
      menu.style.flexDirection = "column";
      menu.style.gap = "4px";
      menu.innerHTML = `
        <button class="popover-menu-btn danger" id="bt-clear" type="button">
          ${icon("trash")}<span>清空当前工艺双盲投票记录</span>
        </button>
      `;
      const pop = popover(moreBtn, menu, { placement: "bottom-end" });
      if (!pop) return;
      menu.querySelector("#bt-clear")?.addEventListener("click", async () => {
        pop.close({ restoreFocus: false });
        const ok = await confirmDanger({
          title: "清空 2AFC 双盲评测记录？",
          message: "将重置当前工艺下的全部盲评投票与 Bradley–Terry 排名。",
          confirmText: "确认清空",
        });
        if (!ok) return;
        await apiDelete(`/api/qc/preferences/2afc${proc ? `?process_id=${encodeURIComponent(proc.id)}` : ""}`);
        toast("已清空双盲评测记录", "ok");
        await loadRanking();
        renderStage();
      });
    });
  }

  function renderLeftActions() {
    if (!leftActions) return;
    leftActions.hidden = false;
    leftActions.innerHTML = `
      <button class="btn btn-primary btn-block" id="lab-gma-run" type="button">
        ${icon("compare")}<span>运行 4 算法量化对比</span>
      </button>
      <button class="btn btn-block" id="lab-blind-next" type="button">
        ${icon("swap")}<span>生成下一组双盲对比图</span>
      </button>
    `;
    leftActions.querySelector("#lab-gma-run")?.addEventListener("click", runGmaCompare);
    leftActions.querySelector("#lab-blind-next")?.addEventListener("click", () => startNextBlindRound(true));
  }

  function renderLeft() {
    const condHtml = `
      <div class="dropzone" id="gma-drop">
        <div style="font-size:12px;font-weight:600">${esc(spStore.imageName)}</div>
        <div style="font-size:11px;margin-top:3px">与工厂软打样共用测试图，拖入可同步更换</div>
        <input type="file" id="gma-file" accept="image/*" hidden>
      </div>
      ${
        spStore.isBuiltIn
          ? ""
          : `<button class="btn btn-sm btn-block" id="gma-use-sample" type="button">切回内置测试卡</button>`
      }
      <div class="field">
        <label for="gma-src-space">测试源色彩空间</label>
        <select class="input" id="gma-src-space">
          ${SRC_SPACE_LIST.map(
            (s) => `<option value="${esc(s.id)}" ${form.src_space === s.id ? "selected" : ""}>${esc(s.lab)}</option>`
          ).join("")}
        </select>
      </div>
      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="gma-fw" ${form.use_flywheel ? "checked" : ""}>
        <span>启用三层校准模型（若已拟合）</span>
      </label>
    `;

    const blindHtml = `
      <div class="field">
        <label for="bt-scene">图像场景类别</label>
        <select class="input" id="bt-scene">
          ${SCENE_LIST.map(([id, lb]) => `<option value="${id}" ${labCache.btScene === id ? "selected" : ""}>${lb}</option>`).join("")}
        </select>
      </div>
      <div class="field">
        <label for="bt-ma">候选算法池 A</label>
        <select class="input" id="bt-ma">
          ${GMA_LIST.map((g) => `<option value="${g.id}" ${labCache.pairA === g.id ? "selected" : ""}>${esc(g.labLabel)}</option>`).join("")}
        </select>
      </div>
      <div class="field">
        <label for="bt-mb">候选算法池 B</label>
        <select class="input" id="bt-mb">
          ${GMA_LIST.map((g) => `<option value="${g.id}" ${labCache.pairB === g.id ? "selected" : ""}>${esc(g.labLabel)}</option>`).join("")}
        </select>
      </div>
      <div style="font-size:11px;color:var(--label-3)">双盲模式下会自动随机打乱左右顺序并隐藏名称，投票后揭晓。</div>
    `;

    leftPanel.innerHTML =
      disclosure("评测图像与条件", condHtml, true, "lab.gma.cond") +
      disclosure("双盲评测配置（2AFC）", blindHtml, true, "lab.gma.blind");
    bindDisclosures(leftPanel);

    const drop = leftPanel.querySelector("#gma-drop");
    const finp = leftPanel.querySelector("#gma-file");
    const onFile = async (f) => {
      if (!f) return;
      const b64 = await fileToBase64(f);
      setSoftproofImage(b64, f.name);
      renderToolbar();
      renderLeft();
      await startNextBlindRound(false);
    };
    drop.addEventListener("click", () => finp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      onFile(e.dataTransfer?.files?.[0]);
    });
    finp.addEventListener("change", () => onFile(finp.files?.[0]));
    leftPanel.querySelector("#gma-use-sample")?.addEventListener("click", async () => {
      resetSoftproofToBuiltIn();
      renderToolbar();
      renderLeft();
      await startNextBlindRound(false);
    });

    leftPanel.querySelector("#gma-src-space").addEventListener("change", (e) => {
      form.src_space = e.target.value;
      runGmaCompare();
      startNextBlindRound(false);
    });
    leftPanel.querySelector("#gma-fw").addEventListener("change", (e) => {
      form.use_flywheel = e.target.checked;
      runGmaCompare();
      startNextBlindRound(false);
    });
    leftPanel.querySelector("#bt-scene").addEventListener("change", async (e) => {
      labCache.btScene = e.target.value;
      await loadRanking();
      renderStage();
    });
    leftPanel.querySelector("#bt-ma").addEventListener("change", (e) => {
      labCache.pairA = e.target.value;
      startNextBlindRound(false);
    });
    leftPanel.querySelector("#bt-mb").addEventListener("change", (e) => {
      labCache.pairB = e.target.value;
      startNextBlindRound(false);
    });
  }

  async function loadRanking() {
    const proc = getActiveProcess();
    try {
      btRanking = await apiGet(
        `/api/qc/preferences/2afc/ranking?scene_type=${encodeURIComponent(labCache.btScene)}${proc ? `&process_id=${encodeURIComponent(proc.id)}` : ""}`,
        { signal: ctx.signal }
      );
    } catch (_) {
      btRanking = null;
    }
  }

  async function runGmaCompare() {
    const proc = getActiveProcess();
    if (!proc) return;
    const btn = leftActions?.querySelector("#lab-gma-run");
    if (btn) btn.disabled = true;
    try {
      spStore.lastGmaCompare = await apiPost(
        "/api/engine/gma/compare",
        {
          process_id: proc.id,
          probe_space: form.src_space === "pq-rec2020" ? "rec2020" : form.src_space,
          dst_vc: state.dstViewing,
          use_flywheel: form.use_flywheel,
        },
        { signal: ctx.signal }
      );
      spStore.lastGmaProcessId = proc.id;
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "量化对比失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function startNextBlindRound(advancePair = true) {
    const proc = getActiveProcess();
    if (!proc) return;
    if (advancePair) {
      const idxA = GMA_IDS.indexOf(labCache.pairA);
      const idxB = GMA_IDS.indexOf(labCache.pairB);
      let nextB = (idxB + 1) % GMA_IDS.length;
      let nextA = idxA;
      if (nextB === nextA) {
        nextA = (nextA + 1) % GMA_IDS.length;
        nextB = (nextA + 1) % GMA_IDS.length;
      }
      labCache.pairA = GMA_IDS[nextA];
      labCache.pairB = GMA_IDS[nextB];
      renderLeft();
    }
    if (labCache.pairA === labCache.pairB) {
      const alt = GMA_IDS.find((id) => id !== labCache.pairA) || "sgck";
      labCache.pairB = alt;
      renderLeft();
    }

    blindLoading = true;
    renderStage();

    // 随机交换左右展示顺序，确保真正双盲
    const swapped = Math.random() < 0.5;
    const leftMethod = swapped ? labCache.pairB : labCache.pairA;
    const rightMethod = swapped ? labCache.pairA : labCache.pairB;

    const payload = (gma) => ({
      image_b64: spStore.imageB64,
      process_id: proc.id,
      src_space: form.src_space,
      src_vc: form.src_vc,
      dst_vc: state.dstViewing,
      gma,
      grid_size: 9,
      tac_limit: proc.icc_meta?.device_space === "CMYK" ? form.tac_limit : null,
      oog_threshold_ucs: form.oog_threshold_ucs,
      use_flywheel: form.use_flywheel,
    });

    try {
      const [resL, resR] = await Promise.all([
        apiPost("/api/engine/softproof", payload(leftMethod), { signal: ctx.signal }),
        apiPost("/api/engine/softproof", payload(rightMethod), { signal: ctx.signal }),
      ]);
      if (!ctx.isActive()) return;
      labCache.blindRound = {
        processId: proc.id,
        leftMethod,
        rightMethod,
        leftUri: safeImageUri(resL?.preview_b64 || ""),
        rightUri: safeImageUri(resR?.preview_b64 || ""),
        leftMeanDe: resL?.gamut_warning?.mean_de_ucs ?? "—",
        rightMeanDe: resR?.gamut_warning?.mean_de_ucs ?? "—",
        revealed: false,
        votedChoice: null,
      };
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "双盲对比图渲染失败", "err");
    } finally {
      blindLoading = false;
      if (ctx.isActive()) renderStage();
    }
  }

  async function submitBlindVote(choice) {
    const proc = getActiveProcess();
    const round = labCache.blindRound;
    if (!round || round.revealed) return;
    const winner = choice === "left" ? "a" : choice === "right" ? "b" : "tie";
    try {
      const res = await apiPost("/api/qc/preferences/2afc", {
        method_a: round.leftMethod,
        method_b: round.rightMethod,
        winner,
        scene_type: labCache.btScene,
        observer: "色彩工程师",
        process_id: proc?.id || "",
      });
      btRanking = res.ranking;
      round.revealed = true;
      round.votedChoice = choice;
      toast("投票已记录并揭晓算法", "ok");
      renderStage();
    } catch (e) {
      toast(e.message || "投票提交失败", "err");
    }
  }

  function renderStage() {
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "compare",
        title: "尚未配置目标印刷工艺",
        desc: "请先导入印刷机 ICC 特性文件，再运行 4 种 GMA 量化对比与双盲视觉评测。",
        action: `<a class="btn btn-primary" href="#/lab/gamut">前往导入 ICC</a>`,
      });
      return;
    }

    const gmaCompare = spStore.lastGmaCompare;
    const gmaMethods = gmaCompare ? Object.values(gmaCompare.methods || {}) : [];
    const round = labCache.blindRound;
    const rankingList = btRanking?.ranking || [];

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}四种感知 GMA 量化对比（非凸 CAM16-UCS SMGBD）</div>
            <div class="card-sub">
              ${esc(formatSrcSpace(form.src_space, "lab"))} → ${esc(proc.name)}（${esc(formatViewingCondition(state.dstViewing, "lab"))}）· 点击行在右侧查看详情，可一键同步至工厂软打样
            </div>
          </div>
          <button class="btn btn-sm" id="lab-gma-refresh" type="button">刷新评测</button>
        </div>
        ${
          gmaMethods.length
            ? `
          <div class="table-wrap">
            <table class="tbl">
              <thead>
                <tr><th>算法</th><th>ΔE_UCS</th><th>ΔE00</th><th>域内漂移</th><th>最大色相偏移</th><th>彩度保留</th><th>边界合规</th><th>操作</th></tr>
              </thead>
              <tbody>
                ${gmaMethods
                  .map((m) => {
                    const info = getGmaInfo(m.method);
                    return `
                      <tr class="clickable ${m.method === form.gma ? "is-best" : ""} ${selectedGmaMethod === m.method ? "is-selected" : ""}" data-gma-row="${esc(m.method)}">
                        <td class="wrap-cell">
                          <strong>${esc(info.labLabel)}</strong>
                          <div style="font-size:11px;color:var(--label-2)">${esc(info.labDesc)}</div>
                        </td>
                        <td class="mono">${m.mean_de_ucs}</td>
                        <td class="mono">${m.mean_de00}</td>
                        <td class="mono">${m.in_gamut_drift_de_ucs}</td>
                        <td class="mono">${m.hue_shift_max_deg}°</td>
                        <td class="mono">${(m.chroma_retention_oog * 100).toFixed(1)}%</td>
                        <td>${m.all_inside_gamut ? '<span class="badge badge-green">100% 入域</span>' : '<span class="badge badge-red">越界</span>'}</td>
                        <td><button class="btn btn-sm" type="button" data-use-gma="${esc(m.method)}">${m.method === form.gma ? "当前选用" : "设为工厂意图"}</button></td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `
            : `<div style="color:var(--label-2);font-size:12px">正在计算 4 种映射算法的非凸色域评测…</div>`
        }
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("eye")}2AFC 真图双盲视觉评测（${esc(btRanking?.scene_label || "场景偏好")}）</div>
            <div class="card-sub">使用当前测试图实时渲染左右两张隐藏算法名的软打样图；判断哪张观感更自然，投票后揭晓并更新 Bradley–Terry 排名</div>
          </div>
          <span class="badge badge-green">当前场景推荐：${esc(formatGma(btRanking?.recommended_gma || "cam16_ucs", "lab"))}</span>
        </div>

        ${
          blindLoading
            ? `<div style="padding:26px 0;text-align:center"><div class="spinner"></div><div style="font-size:12px;color:var(--label-2)">正在实时渲染双盲对比软打样图…</div></div>`
            : round
            ? `
          <div class="afc-pair-grid">
            <div class="afc-slot">
              <div class="row" style="justify-content:space-between">
                <span class="badge badge-blue">候选图 1</span>
                <span style="font-size:11.5px;color:var(--label-2)">
                  ${round.revealed ? `<strong>${esc(formatGma(round.leftMethod, "lab"))}</strong>` : "算法已隐藏（投票后揭晓）"}
                </span>
              </div>
              <div class="afc-img-box">
                <img src="${round.leftUri}" alt="候选软打样图 1">
              </div>
              ${
                round.revealed
                  ? `<div class="mono" style="font-size:11px;color:var(--label-2)">视觉均值 ΔE_UCS：${round.leftMeanDe} · ${esc(getGmaInfo(round.leftMethod).labDesc)}</div>`
                  : `<div style="font-size:11px;color:var(--label-3)">观察肤色自然度、高饱和层次与暗部细节</div>`
              }
            </div>

            <div class="afc-slot">
              <div class="row" style="justify-content:space-between">
                <span class="badge badge-blue">候选图 2</span>
                <span style="font-size:11.5px;color:var(--label-2)">
                  ${round.revealed ? `<strong>${esc(formatGma(round.rightMethod, "lab"))}</strong>` : "算法已隐藏（投票后揭晓）"}
                </span>
              </div>
              <div class="afc-img-box">
                <img src="${round.rightUri}" alt="候选软打样图 2">
              </div>
              ${
                round.revealed
                  ? `<div class="mono" style="font-size:11px;color:var(--label-2)">视觉均值 ΔE_UCS：${round.rightMeanDe} · ${esc(getGmaInfo(round.rightMethod).labDesc)}</div>`
                  : `<div style="font-size:11px;color:var(--label-3)">与图 1 并排对比，凭第一眼视觉自然度选择</div>`
              }
            </div>
          </div>

          <div class="afc-vote-bar">
            ${
              round.revealed
                ? `<button class="btn btn-primary" id="bt-next-round" type="button">${icon("swap")}<span>进入下一组双盲对比</span></button>`
                : `
              <button class="btn btn-primary" id="vote-left" type="button">图 1 更自然</button>
              <button class="btn" id="vote-tie" type="button">两者接近（持平）</button>
              <button class="btn btn-primary" id="vote-right" type="button">图 2 更自然</button>
            `
            }
          </div>
        `
            : `<div style="padding:18px;text-align:center;color:var(--label-2)">
                <button class="btn btn-primary" id="bt-start-first" type="button">生成本轮双盲对比图</button>
              </div>`
        }
      </div>

      <div class="card">
        <div class="card-head">
          <div class="card-title">Bradley–Terry 主观偏好排名（累计 ${btRanking?.total_trials ?? 0} 轮有效盲评）</div>
          <span class="pill pill-blue">第 1 名对第 2 名胜率 ${btRanking ? `${(btRanking.top_vs_second_prob * 100).toFixed(1)}%` : "—"}</span>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr><th>排名</th><th>映射算法</th><th>偏好分</th><th>95% 置信区间</th><th>偏好强度</th><th>胜场 / 总场次</th></tr></thead>
            <tbody>
              ${rankingList
                .map(
                  (r, i) => `
                <tr class="clickable ${i === 0 && (btRanking?.total_trials || 0) > 0 ? "is-best" : ""}" data-bt-idx="${i}">
                  <td>#${i + 1}</td>
                  <td><strong>${esc(formatGma(r.method, "lab"))}</strong></td>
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

    stage.querySelector("#lab-gma-refresh")?.addEventListener("click", runGmaCompare);
    stage.querySelector("#bt-start-first")?.addEventListener("click", () => startNextBlindRound(false));
    stage.querySelector("#bt-next-round")?.addEventListener("click", () => startNextBlindRound(true));
    stage.querySelector("#vote-left")?.addEventListener("click", () => submitBlindVote("left"));
    stage.querySelector("#vote-tie")?.addEventListener("click", () => submitBlindVote("tie"));
    stage.querySelector("#vote-right")?.addEventListener("click", () => submitBlindVote("right"));

    stage.querySelectorAll("[data-use-gma]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        form.gma = btn.dataset.useGma;
        spStore.lastProof = null;
        toast(`已将「${formatGma(form.gma, "factory")}」设为工厂软打样意图`, "ok");
        renderStage();
      });
    });

    stage.querySelectorAll("tr[data-gma-row]").forEach((row) => {
      row.addEventListener("click", () => {
        const key = row.dataset.gmaRow;
        const m = spStore.lastGmaCompare?.methods?.[key];
        if (!m) return;
        const info = getGmaInfo(key);
        selectedGmaMethod = key;
        stage.querySelectorAll("tr[data-gma-row]").forEach((tr) =>
          tr.classList.toggle("is-selected", tr.dataset.gmaRow === key)
        );
        setSelection({
          title: info.labLabel,
          rows: [
            ["算法说明", info.labDesc],
            ["均值 ΔE_UCS", String(m.mean_de_ucs ?? "—")],
            ["均值 ΔE00", String(m.mean_de00 ?? "—")],
            ["域内漂移 ΔE_UCS", String(m.in_gamut_drift_de_ucs ?? "—")],
            ["最大色相偏移", `${m.hue_shift_max_deg ?? "—"}°`],
            ["域外彩度保留", `${((m.chroma_retention_oog || 0) * 100).toFixed(1)}%`],
            ["边界合规", m.all_inside_gamut ? "100% 入域" : "存在越界"],
          ],
        });
      });
    });

    stage.querySelectorAll("tr[data-bt-idx]").forEach((tr) => {
      tr.addEventListener("click", () => {
        const r = rankingList[Number(tr.dataset.btIdx)];
        if (!r) return;
        const info = getGmaInfo(r.method);
        stage.querySelectorAll("tr[data-bt-idx]").forEach((row) =>
          row.classList.toggle("is-selected", row === tr)
        );
        setSelection({
          title: `2AFC 排名 · ${info.labLabel}`,
          rows: [
            ["算法说明", info.labDesc],
            ["Bradley–Terry 分", String(r.bt_score)],
            ["95% 置信区间", `[${r.ci95[0]}, ${r.ci95[1]}]`],
            ["偏好强度 π", `${(r.strength * 100).toFixed(1)}%`],
            ["胜场 / 场次", `${r.wins} / ${r.trials}`],
          ],
        });
      });
    });
  }

  renderToolbar();
  renderLeftActions();
  renderLeft();
  await loadRanking();
  renderStage();

  const proc = getActiveProcess();
  if (proc) {
    const tasks = [];
    if (!spStore.lastGmaCompare || spStore.lastGmaProcessId !== proc.id) {
      tasks.push(runGmaCompare());
    }
    if (!labCache.blindRound || labCache.blindRound.processId !== proc.id) {
      tasks.push(startNextBlindRound(false));
    }
    if (tasks.length) Promise.all(tasks);
  }

  const unsub = subscribe(async (topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "viewing" || topic === "flywheel") {
      await loadRanking();
      await Promise.all([runGmaCompare(), startNextBlindRound(false)]);
    }
  });
  return () => { unsub(); };
}
