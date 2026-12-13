/* 工作区 ①：输入↔输出映射（跨媒介 CAM16-UCS 软打样 · 4-GMA 量化对比 · Adobe .cube 3D LUT 导出） */

import { apiPost, downloadDataUri, fileToBase64 } from "../api.js";
import { downloadText, emptyState, esc, safeImageUri, toast } from "../components.js";
import { icon } from "../icons.js";
import { getActiveProcess, state, subscribe, updateProbeLab } from "../state.js";

/** 生成内置宽色域测试卡（渐变+肤色+灰阶+高饱和原色），零上传即可体验跨媒介软打样 */
function makeBuiltInTestChartB64() {
  const c = document.createElement("canvas");
  c.width = 480;
  c.height = 300;
  const ctx = c.getContext("2d");

  // 背景中性灰渐变
  const bg = ctx.createLinearGradient(0, 0, 480, 0);
  bg.addColorStop(0, "#141414");
  bg.addColorStop(0.5, "#808080");
  bg.addColorStop(1, "#f5f5f5");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, 480, 64);

  // 高饱和彩虹条（测试 OOG 与 GMA 连续性）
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

  // 经典印刷测试色块（含肤色、品牌红、深蓝、绿叶、冷暖灰）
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

export async function renderBridgeView(stage, leftPanel, ctx) {
  let imageB64 = makeBuiltInTestChartB64();
  let imageName = "内置广色域色彩工程测试卡.png";
  let lastProof = null;
  let lastGmaCompare = null;
  let viewMode = "split"; // "split" | "proof" | "oog"
  let splitPct = 50;

  let form = {
    src_space: "dci-p3",
    src_vc: state.srcViewing || "display_srgb_d65",
    gma: "cam16_ucs",
    grid_size: 17,
    tac_limit: 300,
    oog_threshold_ucs: 3.0,
    use_flywheel: true,
    cube_mode: "softproof_rgb",
  };

  function renderLeft() {
    leftPanel.innerHTML = `
      <div class="sec-title">输入图像 / 色彩源</div>
      <div class="dropzone" id="br-drop">
        <div style="font-weight:600;font-size:12px">${esc(imageName)}</div>
        <div style="font-size:11px;margin-top:3px">拖入 PNG/JPG/TIFF 或点击更换</div>
        <input type="file" id="br-file" accept="image/*" hidden>
      </div>
      <button class="btn btn-sm btn-block" id="br-use-sample" type="button">载入内置测试卡</button>

      <div class="field">
        <label>输入色彩空间</label>
        <select class="input" id="br-src-space">
          <option value="srgb" ${form.src_space === "srgb" ? "selected" : ""}>sRGB（标准显示）</option>
          <option value="dci-p3" ${form.src_space === "dci-p3" ? "selected" : ""}>Display P3（广色域）</option>
          <option value="adobe-rgb" ${form.src_space === "adobe-rgb" ? "selected" : ""}>Adobe RGB (1998)</option>
          <option value="rec2020" ${form.src_space === "rec2020" ? "selected" : ""}>ITU-R BT.2020</option>
          <option value="pq-rec2020" ${form.src_space === "pq-rec2020" ? "selected" : ""}>HDR PQ Rec.2020（JzAzBz 滚降）</option>
        </select>
      </div>

      <div class="field">
        <label>源观察条件（输入端）</label>
        <select class="input" id="br-src-vc">
          <option value="display_srgb_d65" ${form.src_vc === "display_srgb_d65" ? "selected" : ""}>设计显示器 D65 · Dim</option>
          <option value="display_proof_d50" ${form.src_vc === "display_proof_d50" ? "selected" : ""}>软打样屏 D50 · Dim</option>
          <option value="office_d65" ${form.src_vc === "office_d65" ? "selected" : ""}>办公光 D65 · Average</option>
          <option value="dark_cinema" ${form.src_vc === "dark_cinema" ? "selected" : ""}>暗室审片 D65 · Dark</option>
        </select>
      </div>

      <div class="sec-title">感知色域映射（CAM16-UCS）</div>
      <div class="field">
        <label>GMA 算法</label>
        <select class="input" id="br-gma">
          <option value="cam16_ucs" ${form.gma === "cam16_ucs" ? "selected" : ""}>CAM16-UCS 印刷感知（推荐）</option>
          <option value="sgck" ${form.gma === "sgck" ? "selected" : ""}>SGCK（CIE TC8-03）</option>
          <option value="cusp" ${form.gma === "cusp" ? "selected" : ""}>CUSP 尖点焦心压缩</option>
          <option value="hpmin_de" ${form.gma === "hpmin_de" ? "selected" : ""}>HPMINDE 最小 ΔE 裁切</option>
        </select>
      </div>

      <div class="field">
        <label><span>总墨量上限 TAC</span><span class="mono" id="br-tac-val">${form.tac_limit}%</span></label>
        <input type="range" id="br-tac" min="200" max="400" step="10" value="${form.tac_limit}">
      </div>

      <div class="field">
        <label><span>越界警告阈值 ΔE_UCS</span><span class="mono" id="br-oog-val">${form.oog_threshold_ucs}</span></label>
        <input type="range" id="br-oog" min="1" max="10" step="0.5" value="${form.oog_threshold_ucs}">
      </div>

      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="br-fw" ${form.use_flywheel ? "checked" : ""}>
        <span>启用已激活的 M3 飞轮校准模型</span>
      </label>

      <button class="btn btn-primary btn-block" id="br-run-proof" type="button">
        ${icon("eye")}<span>执行跨媒介软打样与分色</span>
      </button>
      <button class="btn btn-block" id="br-run-gma" type="button">
        ${icon("compare")}<span>4 种 GMA 横向量化对比</span>
      </button>

      <div class="sec-title">导出工业 3D LUT（.cube）</div>
      <div class="grid-2">
        <div class="field">
          <label>网格尺寸</label>
          <select class="input" id="br-cube-size">
            <option value="17" ${form.grid_size === 17 ? "selected" : ""}>17³ (4,913)</option>
            <option value="33" ${form.grid_size === 33 ? "selected" : ""}>33³ (35,937)</option>
            <option value="9" ${form.grid_size === 9 ? "selected" : ""}>9³ (快速)</option>
          </select>
        </div>
        <div class="field">
          <label>模式</label>
          <select class="input" id="br-cube-mode">
            <option value="softproof_rgb" ${form.cube_mode === "softproof_rgb" ? "selected" : ""}>软打样往返</option>
            <option value="gma_pcs_rgb" ${form.cube_mode === "gma_pcs_rgb" ? "selected" : ""}>纯 GMA</option>
          </select>
        </div>
      </div>
      <button class="btn btn-block" id="br-export-cube" type="button">
        ${icon("download")}<span>导出 Adobe .cube LUT</span>
      </button>
    `;

    const drop = leftPanel.querySelector("#br-drop");
    const fileInp = leftPanel.querySelector("#br-file");
    drop.addEventListener("click", () => fileInp.click());
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("drag"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
    drop.addEventListener("drop", async (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
      const f = e.dataTransfer?.files?.[0];
      if (f) await loadFile(f);
    });
    fileInp.addEventListener("change", async () => {
      const f = fileInp.files?.[0];
      if (f) await loadFile(f);
    });
    leftPanel.querySelector("#br-use-sample").addEventListener("click", () => {
      imageB64 = makeBuiltInTestChartB64();
      imageName = "内置广色域色彩工程测试卡.png";
      renderLeft();
      runSoftproof();
    });

    leftPanel.querySelector("#br-src-space").addEventListener("change", (e) => { form.src_space = e.target.value; });
    leftPanel.querySelector("#br-src-vc").addEventListener("change", (e) => { form.src_vc = e.target.value; });
    leftPanel.querySelector("#br-gma").addEventListener("change", (e) => { form.gma = e.target.value; });
    leftPanel.querySelector("#br-tac").addEventListener("input", (e) => {
      form.tac_limit = Number(e.target.value);
      leftPanel.querySelector("#br-tac-val").textContent = `${form.tac_limit}%`;
    });
    leftPanel.querySelector("#br-oog").addEventListener("input", (e) => {
      form.oog_threshold_ucs = Number(e.target.value);
      leftPanel.querySelector("#br-oog-val").textContent = `${form.oog_threshold_ucs}`;
    });
    leftPanel.querySelector("#br-fw").addEventListener("change", (e) => { form.use_flywheel = e.target.checked; });
    leftPanel.querySelector("#br-cube-size").addEventListener("change", (e) => { form.grid_size = Number(e.target.value); });
    leftPanel.querySelector("#br-cube-mode").addEventListener("change", (e) => { form.cube_mode = e.target.value; });

    leftPanel.querySelector("#br-run-proof").addEventListener("click", runSoftproof);
    leftPanel.querySelector("#br-run-gma").addEventListener("click", runGmaCompare);
    leftPanel.querySelector("#br-export-cube").addEventListener("click", exportCube);
  }

  async function loadFile(f) {
    try {
      imageB64 = await fileToBase64(f);
      imageName = f.name;
      renderLeft();
      await runSoftproof();
    } catch (e) {
      toast(e.message || "图像读取失败", "err");
    }
  }

  async function runSoftproof() {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先在「设备与光谱实验室」上传一个印刷工艺 ICC", "warn");
      renderStage();
      return;
    }
    const btn = leftPanel.querySelector("#br-run-proof");
    if (btn) btn.disabled = true;
    try {
      lastProof = await apiPost(
        "/api/engine/softproof",
        {
          image_b64: imageB64,
          process_id: proc.id,
          src_space: form.src_space,
          src_vc: form.src_vc,
          dst_vc: state.dstViewing,
          gma: form.gma,
          grid_size: Math.min(form.grid_size, 17),
          tac_limit: proc.icc_meta?.device_space === "CMYK" ? form.tac_limit : null,
          oog_threshold_ucs: form.oog_threshold_ucs,
          use_flywheel: form.use_flywheel,
        },
        { signal: ctx.signal }
      );
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "软打样执行失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function runGmaCompare() {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先选择目标印刷工艺 ICC", "warn");
      return;
    }
    const btn = leftPanel.querySelector("#br-run-gma");
    if (btn) btn.disabled = true;
    try {
      lastGmaCompare = await apiPost(
        "/api/engine/gma/compare",
        {
          process_id: proc.id,
          probe_space: form.src_space === "pq-rec2020" ? "rec2020" : form.src_space,
          dst_vc: state.dstViewing,
          use_flywheel: form.use_flywheel,
        },
        { signal: ctx.signal }
      );
      if (ctx.isActive()) renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "GMA 对比失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function exportCube() {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先选择目标印刷工艺 ICC", "warn");
      return;
    }
    const btn = leftPanel.querySelector("#br-export-cube");
    if (btn) btn.disabled = true;
    try {
      const res = await apiPost(
        "/api/engine/devicelink/cube",
        {
          process_id: proc.id,
          src_space: form.src_space,
          src_vc: form.src_vc,
          dst_vc: state.dstViewing,
          gma: form.gma,
          grid_size: form.grid_size,
          mode: form.cube_mode,
          tac_limit: proc.icc_meta?.device_space === "CMYK" ? form.tac_limit : null,
          use_flywheel: form.use_flywheel,
          download: false,
        },
        { signal: ctx.signal }
      );
      downloadText(res.cube_text, res.filename || "devicelink.cube");
      toast(`已导出 ${res.filename}（均值 ΔE_UCS ${res.stats?.mean_de_ucs ?? "—"}）`, "ok");
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || ".cube 导出失败", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function renderStage() {
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "compare",
        title: "尚未配置目标印刷工艺",
        desc: "请先在「设备与光谱实验室」上传 CMYK / RGB ICC 特性文件，再执行输入↔输出跨媒介映射。",
        action: `<a class="btn btn-primary" href="#/lab">前往导入 ICC</a>`,
      });
      return;
    }

    const gw = lastProof?.gamut_warning;
    const stats = lastProof?.lut_stats;
    const proofUri = safeImageUri(lastProof?.preview_b64 || "");
    const oogUri = safeImageUri(gw?.mask_b64 || "");
    const origUri = safeImageUri(imageB64);

    let canvasHtml = "";
    if (!lastProof) {
      canvasHtml = `<div class="compare-wrap"><img src="${origUri}" alt="源图像"></div>`;
    } else if (viewMode === "split") {
      canvasHtml = `
        <div class="compare-wrap" id="br-compare-wrap">
          <img src="${proofUri}" alt="跨媒介软打样">
          <div class="compare-overlay" id="br-split-ov" style="clip-path:inset(0 ${100 - splitPct}% 0 0)">
            <img src="${origUri}" alt="源图像">
          </div>
          <div class="compare-divider" id="br-split-div" style="left:${splitPct}%"></div>
          <span class="compare-tag left">源输入 · ${esc(form.src_space.toUpperCase())}</span>
          <span class="compare-tag right">跨媒介打样 · ${esc(lastProof.gma)}</span>
        </div>
      `;
    } else if (viewMode === "proof") {
      canvasHtml = `<div class="compare-wrap"><img src="${proofUri}" alt="跨媒介软打样"><span class="compare-tag right">跨媒介软打样（CAM16-UCS）</span></div>`;
    } else {
      canvasHtml = `<div class="compare-wrap"><img src="${oogUri}" alt="色域越界热图"><span class="compare-tag right">OOG 越界热图（ΔE_UCS &gt; ${gw?.threshold_de_ucs ?? 3}）</span></div>`;
    }

    const gmaRows = lastGmaCompare
      ? Object.values(lastGmaCompare.methods || {})
          .map(
            (m) => `
          <tr class="${m.method === form.gma ? "is-best" : ""}">
            <td class="wrap-cell"><strong>${esc(m.method)}</strong><div style="font-size:11px;color:var(--label-2)">${esc(m.label)}</div></td>
            <td class="mono">${m.mean_de_ucs}</td>
            <td class="mono">${m.mean_de00}</td>
            <td class="mono">${m.in_gamut_drift_de_ucs}</td>
            <td class="mono">${m.hue_shift_max_deg}°</td>
            <td class="mono">${(m.chroma_retention_oog * 100).toFixed(1)}%</td>
            <td>${m.all_inside_gamut ? '<span class="badge badge-green">100% 入域</span>' : '<span class="badge badge-red">越界</span>'}</td>
          </tr>
        `
          )
          .join("")
      : "";

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}跨媒介输入 ↔ 输出软打样画布</div>
            <div class="card-sub">
              ${esc(form.src_space.toUpperCase())}（${esc(form.src_vc)}）→ ${esc(proc.name)}（${esc(state.dstViewing)}）
              ${stats?.flywheel_applied ? `· <strong style="color:var(--green)">飞轮 v${stats.flywheel_version} 已生效</strong>` : "· 纯 ICC 基线"}
            </div>
          </div>
          <div class="row-wrap">
            <button class="btn btn-sm ${viewMode === "split" ? "btn-primary" : ""}" data-vm="split" type="button">分屏拉杆</button>
            <button class="btn btn-sm ${viewMode === "proof" ? "btn-primary" : ""}" data-vm="proof" type="button">软打样图</button>
            <button class="btn btn-sm ${viewMode === "oog" ? "btn-primary" : ""}" data-vm="oog" type="button">OOG 越界热图</button>
            ${
              lastProof?.file_b64
                ? `<button class="btn btn-sm" id="br-dl-file" type="button">${icon("download")}下载 ${esc(lastProof.output_mode)} ${esc(lastProof.file_format)}</button>`
                : ""
            }
          </div>
        </div>

        <div class="compare-stage">${canvasHtml}</div>
        ${
          lastProof && viewMode === "split"
            ? `<div class="row" style="margin-top:8px"><span style="font-size:11px;color:var(--label-2)">分屏位置</span><input type="range" id="br-split-range" min="0" max="100" value="${splitPct}" style="flex:1"><span class="mono" id="br-split-num">${splitPct}%</span></div>`
            : ""
        }

        ${
          gw
            ? `
          <div class="grid-4" style="margin-top:12px">
            <div class="kpi"><div class="kpi-label">像素越界率（OOG）</div><div class="kpi-val">${(gw.out_of_gamut_ratio * 100).toFixed(1)}%</div><div class="kpi-sub">${gw.out_of_gamut_pixels} / ${gw.total_pixels} px</div></div>
            <div class="kpi"><div class="kpi-label">CAM16-UCS 均值 / P95</div><div class="kpi-val">${gw.mean_de_ucs} / ${gw.p95_de_ucs}</div><div class="kpi-sub">最大 ΔE_UCS ${gw.max_de_ucs}</div></div>
            <div class="kpi"><div class="kpi-label">分色往返精度 ΔE00</div><div class="kpi-val">${stats?.separation_roundtrip_mean_de00 ?? "—"}</div><div class="kpi-sub">LUT ${stats?.grid_size ?? 17}³ 节点</div></div>
            <div class="kpi"><div class="kpi-label">实图最大总墨量 TAC</div><div class="kpi-val">${lastProof.max_image_tac != null ? `${lastProof.max_image_tac}%` : "N/A"}</div><div class="kpi-sub">约束上限 ${stats?.tac_limit != null ? `${stats.tac_limit}%` : "无"}</div></div>
          </div>
        `
            : ""
        }
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("chart")}四种感知 GMA 量化对比（非凸 CAM16-UCS SMGBD）</div>
            <div class="card-sub">验证域内零漂移、恒色相线性度与域外彩度保留率的权衡</div>
          </div>
          <button class="btn btn-sm" id="br-stage-gma" type="button">刷新对比</button>
        </div>
        ${
          lastGmaCompare
            ? `
          <div class="table-wrap">
            <table class="tbl">
              <thead>
                <tr><th>算法</th><th>ΔE_UCS</th><th>ΔE00</th><th>域内漂移</th><th>色相偏移</th><th>彩度保留</th><th>边界合规</th></tr>
              </thead>
              <tbody>${gmaRows}</tbody>
            </table>
          </div>
        `
            : `<div style="font-size:12px;color:var(--label-2)">点击左侧或右上角「4 种 GMA 横向量化对比」运行真实非凸色域评测。</div>`
        }
      </div>
    `;

    stage.querySelectorAll("[data-vm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        viewMode = btn.dataset.vm;
        renderStage();
      });
    });
    const splitRange = stage.querySelector("#br-split-range");
    if (splitRange) {
      splitRange.addEventListener("input", (e) => {
        splitPct = Number(e.target.value);
        const ov = stage.querySelector("#br-split-ov");
        const dv = stage.querySelector("#br-split-div");
        const nm = stage.querySelector("#br-split-num");
        if (ov) ov.style.clipPath = `inset(0 ${100 - splitPct}% 0 0)`;
        if (dv) dv.style.left = `${splitPct}%`;
        if (nm) nm.textContent = `${splitPct}%`;
      });
    }
    const dlBtn = stage.querySelector("#br-dl-file");
    if (dlBtn && lastProof?.file_b64) {
      dlBtn.addEventListener("click", () => {
        const ext = (lastProof.file_format || "tiff").toLowerCase();
        downloadDataUri(lastProof.file_b64, `converted-${lastProof.gma}.${ext}`);
      });
    }
    stage.querySelector("#br-stage-gma")?.addEventListener("click", runGmaCompare);
    // 点击测试图样可快速把示范红/肤色送入右侧探针
    stage.querySelector(".compare-wrap")?.addEventListener("click", () => {
      updateProbeLab([62.0, 22.0, 20.0], "画布采样参考色");
    });
  }

  renderLeft();
  renderStage();
  if (getActiveProcess()) {
    await Promise.all([runSoftproof(), runGmaCompare()]);
  }

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "viewing" || topic === "flywheel") {
      runSoftproof();
      runGmaCompare();
    }
  });
  return () => unsub();
}
