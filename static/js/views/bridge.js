/* 工作区 ①：输入↔输出映射（跨媒介 CAM16-UCS 软打样 · 4-GMA 量化对比 · Adobe .cube 3D LUT 导出） */

import { apiPost, downloadDataUri, fileToBase64 } from "../api.js";
import {
  bindDisclosures,
  disclosure,
  downloadText,
  emptyState,
  esc,
  popover,
  safeImageUri,
  segmented,
  toast,
} from "../components.js";
import { icon } from "../icons.js";
import { getActiveProcess, setSelection, state, subscribe, updateProbeRgb } from "../state.js";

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

function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v));
}

function loadImagePixels(uri) {
  return new Promise((resolve) => {
    if (!uri) return resolve(null);
    const img = new Image();
    img.onload = () => {
      try {
        const w = img.naturalWidth || img.width;
        const h = img.naturalHeight || img.height;
        if (!w || !h) return resolve(null);
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx2d = canvas.getContext("2d", { willReadFrequently: true });
        ctx2d.drawImage(img, 0, 0);
        const imgData = ctx2d.getImageData(0, 0, w, h);
        resolve({ uri, w, h, data: imgData.data });
      } catch (_) {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = uri;
  });
}

function sampleMean3x3(buf, px, py) {
  if (!buf || !buf.data) return null;
  let r = 0;
  let g = 0;
  let b = 0;
  let count = 0;
  for (let dy = -1; dy <= 1; dy++) {
    const y = clamp(py + dy, 0, buf.h - 1);
    for (let dx = -1; dx <= 1; dx++) {
      const x = clamp(px + dx, 0, buf.w - 1);
      const idx = (y * buf.w + x) * 4;
      r += buf.data[idx];
      g += buf.data[idx + 1];
      b += buf.data[idx + 2];
      count++;
    }
  }
  if (!count) return null;
  return [r / count / 255, g / count / 255, b / count / 255];
}

export async function renderBridgeView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;

  let imageB64 = makeBuiltInTestChartB64();
  let imageName = "内置广色域色彩工程测试卡.png";
  let lastProof = null;
  let lastGmaCompare = null;
  let selectedGmaMethod = null;
  let viewMode = "split"; // "split" | "proof" | "oog"
  let splitPct = 50;

  // 共享缩放与平移状态
  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let spaceHeld = false;

  // 真实像素采样缓存与十字准星坐标（归一化 0..1）
  let origBuf = null;
  let proofBuf = null;
  let probeMarker = null; // { u, v }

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

  function refreshOrigBuffer() {
    const uri = safeImageUri(imageB64);
    origBuf = null;
    loadImagePixels(uri).then((buf) => {
      if (ctx.isActive() && buf && buf.uri === safeImageUri(imageB64)) origBuf = buf;
    });
  }

  function refreshProofBuffer() {
    const uri = safeImageUri(lastProof?.preview_b64 || "");
    proofBuf = null;
    if (!uri) return;
    loadImagePixels(uri).then((buf) => {
      if (ctx.isActive() && buf && buf.uri === safeImageUri(lastProof?.preview_b64 || "")) proofBuf = buf;
    });
  }

  refreshOrigBuffer();

  // 空格键按下进入抓手平移态
  const onKeyDown = (e) => {
    if (e.code === "Space" && !e.repeat) {
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || tag === "BUTTON") return;
      spaceHeld = true;
      stage.querySelector(".compare-stage")?.classList.add("is-space-pan");
    }
  };
  const onKeyUp = (e) => {
    if (e.code === "Space") {
      spaceHeld = false;
      stage.querySelector(".compare-stage")?.classList.remove("is-space-pan");
    }
  };
  const onBlur = () => {
    spaceHeld = false;
    stage.querySelector(".compare-stage")?.classList.remove("is-space-pan");
  };
  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("keyup", onKeyUp);
  window.addEventListener("blur", onBlur);

  function applyTransform() {
    const wrap = stage.querySelector("#br-compare-wrap");
    if (wrap) {
      wrap.style.transform = `translate(${panX.toFixed(1)}px, ${panY.toFixed(1)}px) scale(${zoom.toFixed(4)})`;
    }
    const readout = toolbar?.querySelector("#br-zoom-readout");
    if (readout) {
      readout.textContent = zoom === 1 && panX === 0 && panY === 0 ? "适应" : `${Math.round(zoom * 100)}%`;
    }
  }

  function fitCompareWrap() {
    const cs = stage.querySelector("#br-compare-stage");
    const wrap = stage.querySelector("#br-compare-wrap");
    const img = wrap?.querySelector("img");
    if (!cs || !wrap || !img) return;
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    const sw = Math.max(60, cs.clientWidth - 4);
    const sh = Math.max(60, cs.clientHeight - 4);
    if (!nw || !nh) return;
    const ratio = Math.min(sw / nw, sh / nh);
    wrap.style.width = `${Math.max(1, Math.round(nw * ratio))}px`;
    wrap.style.height = `${Math.max(1, Math.round(nh * ratio))}px`;
  }

  function setFitZoom() {
    zoom = 1;
    panX = 0;
    panY = 0;
    applyTransform();
  }

  function setNative100Zoom() {
    const img = stage.querySelector("#br-compare-wrap img");
    if (img && img.naturalWidth && img.clientWidth) {
      zoom = clamp(img.naturalWidth / img.clientWidth, 0.25, 8);
    } else {
      zoom = 1;
    }
    panX = 0;
    panY = 0;
    applyTransform();
  }

  function stepZoom(factor) {
    zoom = clamp(zoom * factor, 0.25, 8);
    if (Math.abs(zoom - 1) < 0.03) {
      zoom = 1;
      panX = 0;
      panY = 0;
    }
    applyTransform();
  }

  function renderToolbar() {
    if (!toolbar) return;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"></div>
      <div class="wb-toolbar-center">
        <span id="br-vm-slot"></span>
        <span class="toolbar-sep"></span>
        <div class="row" style="gap:4px">
          <button class="btn btn-sm" id="br-zoom-fit" type="button" title="适应画布">适应</button>
          <button class="btn btn-sm" id="br-zoom-100" type="button" title="100% 原始像素">100%</button>
          <button class="btn btn-sm" id="br-zoom-out" type="button" title="缩小" aria-label="缩小">−</button>
          <span class="mono toolbar-readout" id="br-zoom-readout">${zoom === 1 && panX === 0 && panY === 0 ? "适应" : `${Math.round(zoom * 100)}%`}</span>
          <button class="btn btn-sm" id="br-zoom-in" type="button" title="放大" aria-label="放大">+</button>
        </div>
      </div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="br-dl-file" type="button" ${lastProof?.file_b64 ? "" : "disabled"}>
          ${icon("download")}<span>${lastProof?.file_b64 ? `下载 ${esc(lastProof.output_mode)} ${esc(lastProof.file_format)}` : "下载结果"}</span>
        </button>
        <button class="btn btn-sm" id="br-cube-menu" type="button" aria-expanded="false">
          ${icon("cube")}<span>导出 .cube</span>${icon("chevronD")}
        </button>
      </div>
    `;

    const seg = segmented(
      [
        { value: "split", label: "分屏" },
        { value: "proof", label: "软打样" },
        { value: "oog", label: "OOG 热图" },
      ],
      viewMode,
      (nextMode) => {
        viewMode = nextMode;
        renderStage();
      }
    );
    toolbar.querySelector("#br-vm-slot").replaceWith(seg);

    toolbar.querySelector("#br-zoom-fit").addEventListener("click", setFitZoom);
    toolbar.querySelector("#br-zoom-100").addEventListener("click", setNative100Zoom);
    toolbar.querySelector("#br-zoom-out").addEventListener("click", () => stepZoom(1 / 1.25));
    toolbar.querySelector("#br-zoom-in").addEventListener("click", () => stepZoom(1.25));

    toolbar.querySelector("#br-dl-file").addEventListener("click", () => {
      if (!lastProof?.file_b64) return;
      const ext = (lastProof.file_format || "tiff").toLowerCase();
      downloadDataUri(lastProof.file_b64, `converted-${lastProof.gma}.${ext}`);
    });

    const cubeBtn = toolbar.querySelector("#br-cube-menu");
    cubeBtn.addEventListener("click", () => {
      const box = document.createElement("div");
      box.style.display = "flex";
      box.style.flexDirection = "column";
      box.style.gap = "8px";
      box.style.minWidth = "220px";
      box.innerHTML = `
        <div class="sec-title" style="margin:0">导出工业 3D LUT（.cube）</div>
        <div class="grid-2">
          <div class="field">
            <label for="br-cube-size">网格尺寸</label>
            <select class="input" id="br-cube-size">
              <option value="17" ${form.grid_size === 17 ? "selected" : ""}>17³ (4,913)</option>
              <option value="33" ${form.grid_size === 33 ? "selected" : ""}>33³ (35,937)</option>
              <option value="9" ${form.grid_size === 9 ? "selected" : ""}>9³ (快速)</option>
            </select>
          </div>
          <div class="field">
            <label for="br-cube-mode">模式</label>
            <select class="input" id="br-cube-mode">
              <option value="softproof_rgb" ${form.cube_mode === "softproof_rgb" ? "selected" : ""}>软打样往返</option>
              <option value="gma_pcs_rgb" ${form.cube_mode === "gma_pcs_rgb" ? "selected" : ""}>纯 GMA</option>
            </select>
          </div>
        </div>
        <button class="btn btn-primary btn-block" id="br-export-cube" type="button">
          ${icon("download")}<span>导出 Adobe .cube LUT</span>
        </button>
      `;
      const pop = popover(cubeBtn, box, { placement: "bottom-end" });
      if (!pop) return;
      box.querySelector("#br-cube-size").addEventListener("change", (e) => {
        form.grid_size = Number(e.target.value);
      });
      box.querySelector("#br-cube-mode").addEventListener("change", (e) => {
        form.cube_mode = e.target.value;
      });
      box.querySelector("#br-export-cube").addEventListener("click", async () => {
        await exportCube(box.querySelector("#br-export-cube"));
        pop.close({ restoreFocus: false });
      });
    });
  }

  function renderLeftActions() {
    if (!leftActions) return;
    leftActions.hidden = false;
    leftActions.innerHTML = `
      <button class="btn btn-primary btn-block" id="br-run-proof" type="button">
        ${icon("eye")}<span>执行软打样</span>
      </button>
      <button class="btn btn-block" id="br-run-gma" type="button">
        ${icon("compare")}<span>4 种 GMA 对比</span>
      </button>
    `;
    leftActions.querySelector("#br-run-proof").addEventListener("click", runSoftproof);
    leftActions.querySelector("#br-run-gma").addEventListener("click", runGmaCompare);
  }

  function renderLeft() {
    const srcHtml = `
      <div class="dropzone" id="br-drop">
        <div style="font-weight:600;font-size:12px">${esc(imageName)}</div>
        <div style="font-size:11px;margin-top:3px">拖入 PNG/JPG/TIFF 或点击更换</div>
        <input type="file" id="br-file" accept="image/*" hidden>
      </div>
      <button class="btn btn-sm btn-block" id="br-use-sample" type="button">载入内置测试卡</button>

      <div class="field">
        <label for="br-src-space">输入色彩空间</label>
        <select class="input" id="br-src-space">
          <option value="srgb" ${form.src_space === "srgb" ? "selected" : ""}>sRGB（标准显示）</option>
          <option value="dci-p3" ${form.src_space === "dci-p3" ? "selected" : ""}>Display P3（广色域）</option>
          <option value="adobe-rgb" ${form.src_space === "adobe-rgb" ? "selected" : ""}>Adobe RGB (1998)</option>
          <option value="rec2020" ${form.src_space === "rec2020" ? "selected" : ""}>ITU-R BT.2020</option>
          <option value="pq-rec2020" ${form.src_space === "pq-rec2020" ? "selected" : ""}>HDR PQ Rec.2020（JzAzBz 滚降）</option>
        </select>
      </div>

      <div class="field">
        <label for="br-src-vc">源观察条件（输入端）</label>
        <select class="input" id="br-src-vc">
          <option value="display_srgb_d65" ${form.src_vc === "display_srgb_d65" ? "selected" : ""}>设计显示器 D65 · Dim</option>
          <option value="display_proof_d50" ${form.src_vc === "display_proof_d50" ? "selected" : ""}>软打样屏 D50 · Dim</option>
          <option value="office_d65" ${form.src_vc === "office_d65" ? "selected" : ""}>办公光 D65 · Average</option>
          <option value="dark_cinema" ${form.src_vc === "dark_cinema" ? "selected" : ""}>暗室审片 D65 · Dark</option>
        </select>
      </div>
    `;

    const gmaHtml = `
      <div class="field">
        <label for="br-gma">GMA 算法</label>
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
    `;

    leftPanel.innerHTML =
      disclosure("输入源", srcHtml, true, "bridge.source") +
      disclosure("色域映射", gmaHtml, true, "bridge.gma");
    bindDisclosures(leftPanel);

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
      probeMarker = null;
      refreshOrigBuffer();
      setFitZoom();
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
  }

  async function loadFile(f) {
    try {
      imageB64 = await fileToBase64(f);
      imageName = f.name;
      probeMarker = null;
      refreshOrigBuffer();
      setFitZoom();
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
    const btn = leftActions?.querySelector("#br-run-proof");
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
      refreshProofBuffer();
      if (ctx.isActive()) {
        renderToolbar();
        renderStage();
      }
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
    const btn = leftActions?.querySelector("#br-run-gma");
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

  async function exportCube(btnEl) {
    const proc = getActiveProcess();
    if (!proc) {
      toast("请先选择目标印刷工艺 ICC", "warn");
      return;
    }
    if (btnEl) btnEl.disabled = true;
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
      if (btnEl) btnEl.disabled = false;
    }
  }

  function updateSplitDom() {
    const ov = stage.querySelector("#br-split-ov");
    const dv = stage.querySelector("#br-split-div");
    const handle = stage.querySelector("#br-split-handle");
    if (ov) ov.style.clipPath = `inset(0 ${100 - splitPct}% 0 0)`;
    if (dv) dv.style.left = `${splitPct}%`;
    if (handle) handle.setAttribute("aria-valuenow", String(Math.round(splitPct)));
  }

  function sampleCanvasAt(clientX, clientY) {
    const wrap = stage.querySelector("#br-compare-wrap");
    if (!wrap) return;
    const rect = wrap.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const u = (clientX - rect.left) / rect.width;
    const v = (clientY - rect.top) / rect.height;
    if (u < 0 || u > 1 || v < 0 || v > 1) return;

    const useProof =
      Boolean(lastProof) &&
      (viewMode === "proof" || (viewMode === "split" && u * 100 > splitPct));

    const buf = useProof ? proofBuf : origBuf;
    if (!buf) return;

    const px = clamp(Math.floor(u * buf.w), 0, buf.w - 1);
    const py = clamp(Math.floor(v * buf.h), 0, buf.h - 1);
    const rgb01 = sampleMean3x3(buf, px, py);
    if (!rgb01) return;

    probeMarker = { u, v };
    const marker = stage.querySelector("#br-crosshair");
    if (marker) {
      marker.hidden = false;
      marker.style.left = `${(u * 100).toFixed(3)}%`;
      marker.style.top = `${(v * 100).toFixed(3)}%`;
    }

    if (useProof) {
      // 后端 softproof_and_convert_image 默认以 proof_display_space="srgb" 编码 preview_b64
      updateProbeRgb(rgb01, "srgb", `打样 (${px},${py})`);
    } else {
      const isPq = form.src_space === "pq-rec2020";
      const rgbSpace = isPq ? "rec2020" : form.src_space;
      updateProbeRgb(rgb01, rgbSpace, `源图 (${px},${py})${isPq ? " (PQ 近似)" : ""}`);
    }
  }

  let stageRo = null;

  function renderStage() {
    if (stageRo) {
      stageRo.disconnect();
      stageRo = null;
    }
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

    const crosshairHtml = `<span class="compare-crosshair" id="br-crosshair" ${
      probeMarker
        ? `style="left:${(probeMarker.u * 100).toFixed(3)}%;top:${(probeMarker.v * 100).toFixed(3)}%"`
        : "hidden"
    } aria-hidden="true"></span>`;

    let canvasHtml = "";
    let tagsHtml = "";
    if (!lastProof) {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${origUri}" alt="源图像" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag left">源输入 · ${esc(form.src_space.toUpperCase())}</span>`;
    } else if (viewMode === "split") {
      canvasHtml = `
        <div class="compare-wrap" id="br-compare-wrap">
          <img src="${proofUri}" alt="跨媒介软打样" draggable="false">
          <div class="compare-overlay" id="br-split-ov" style="clip-path:inset(0 ${100 - splitPct}% 0 0)">
            <img src="${origUri}" alt="源图像" draggable="false">
          </div>
          <div class="compare-divider" id="br-split-div" style="left:${splitPct}%">
            <div class="compare-handle" id="br-split-handle" role="slider" tabindex="0" aria-label="分屏对比位置" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(splitPct)}"></div>
          </div>
          ${crosshairHtml}
        </div>
      `;
      tagsHtml = `
        <span class="compare-tag left">源输入 · ${esc(form.src_space.toUpperCase())}</span>
        <span class="compare-tag right">跨媒介打样 · ${esc(lastProof.gma)}</span>
      `;
    } else if (viewMode === "proof") {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${proofUri}" alt="跨媒介软打样" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag right">跨媒介软打样（CAM16-UCS）</span>`;
    } else {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${oogUri}" alt="色域越界热图" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag right"><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:#ff2d82;margin-right:5px;vertical-align:middle"></i>OOG 越界掩膜（洋红 = ΔE_UCS &gt; ${gw?.threshold_de_ucs ?? 3}）</span>`;
    }

    const gmaMethods = lastGmaCompare ? Object.values(lastGmaCompare.methods || {}) : [];
    const gmaRows = gmaMethods
      .map(
        (m) => `
      <tr class="clickable ${m.method === form.gma ? "is-best" : ""} ${selectedGmaMethod === m.method ? "is-selected" : ""}" data-gma-row="${esc(m.method)}">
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
      .join("");

    const gmaBodyHtml = lastGmaCompare
      ? `
        <div class="row" style="justify-content:space-between;margin-bottom:6px">
          <span class="card-sub">验证域内零漂移、恒色相线性度与域外彩度保留率的权衡（点击行在右侧查看完整指标）</span>
          <button class="btn btn-sm" id="br-stage-gma" type="button">刷新对比</button>
        </div>
        <div class="table-wrap">
          <table class="tbl">
            <thead>
              <tr><th>算法</th><th>ΔE_UCS</th><th>ΔE00</th><th>域内漂移</th><th>色相偏移</th><th>彩度保留</th><th>边界合规</th></tr>
            </thead>
            <tbody>${gmaRows}</tbody>
          </table>
        </div>
      `
      : `
        <div class="row" style="justify-content:space-between">
          <span style="font-size:12px;color:var(--label-2)">点击左栏「4 种 GMA 对比」或右侧刷新运行真实非凸色域评测。</span>
          <button class="btn btn-sm" id="br-stage-gma" type="button">刷新对比</button>
        </div>
      `;

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}跨媒介输入 ↔ 输出软打样画布</div>
            <div class="card-sub">
              ${esc(form.src_space.toUpperCase())}（${esc(form.src_vc)}）→ ${esc(proc.name)}（${esc(state.dstViewing)}）
              ${stats?.flywheel_applied ? `· <strong style="color:var(--green)">飞轮 v${stats.flywheel_version} 已生效</strong>` : "· 纯 ICC 基线"}
              · 点击图面采样像素 · 滚轮缩放 · 空格拖动平移
            </div>
          </div>
        </div>

        <div class="compare-stage ${spaceHeld ? "is-space-pan" : ""}" id="br-compare-stage">
          ${canvasHtml}
          ${tagsHtml}
        </div>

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

      ${disclosure("四种感知 GMA 量化对比（非凸 CAM16-UCS SMGBD）", gmaBodyHtml, Boolean(lastGmaCompare), "bridge.gmaTable")}
    `;

    bindDisclosures(stage);
    const mainImg = stage.querySelector("#br-compare-wrap > img");
    if (mainImg) {
      if (mainImg.complete && mainImg.naturalWidth) fitCompareWrap();
      mainImg.addEventListener("load", fitCompareWrap, { once: true });
    }
    const compareStageEl = stage.querySelector("#br-compare-stage");
    if (compareStageEl && typeof ResizeObserver !== "undefined") {
      stageRo = new ResizeObserver(() => fitCompareWrap());
      stageRo.observe(compareStageEl);
    }
    applyTransform();

    // 画布滚轮缩放 + 平移 + 真实像素点击采样
    const compareStage = stage.querySelector("#br-compare-stage");
    if (compareStage) {
      compareStage.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          const rect = compareStage.getBoundingClientRect();
          const cx = rect.left + rect.width / 2;
          const cy = rect.top + rect.height / 2;
          const mx = e.clientX - cx;
          const my = e.clientY - cy;
          const factor = e.deltaY > 0 ? 1 / 1.12 : 1.12;
          const nextZoom = clamp(zoom * factor, 0.25, 8);
          const ratio = nextZoom / zoom;
          panX = mx - (mx - panX) * ratio;
          panY = my - (my - panY) * ratio;
          zoom = nextZoom;
          applyTransform();
        },
        { passive: false }
      );

      compareStage.addEventListener("pointerdown", (e) => {
        if (e.target.closest("#br-split-div")) return;
        const isPanGesture = e.button === 1 || (e.button === 0 && spaceHeld);
        if (e.button !== 0 && e.button !== 1) return;

        const startX = e.clientX;
        const startY = e.clientY;
        const origPanX = panX;
        const origPanY = panY;
        let moved = false;

        if (isPanGesture) {
          e.preventDefault();
          compareStage.classList.add("is-panning");
          compareStage.setPointerCapture(e.pointerId);
        }

        const onMove = (ev) => {
          const dx = ev.clientX - startX;
          const dy = ev.clientY - startY;
          if (Math.hypot(dx, dy) > 3) moved = true;
          if (isPanGesture) {
            panX = origPanX + dx;
            panY = origPanY + dy;
            applyTransform();
          }
        };

        const onUp = (ev) => {
          compareStage.removeEventListener("pointermove", onMove);
          compareStage.removeEventListener("pointerup", onUp);
          compareStage.removeEventListener("pointercancel", onUp);
          compareStage.classList.remove("is-panning");
          if (!isPanGesture && !moved && ev.type === "pointerup") {
            sampleCanvasAt(ev.clientX, ev.clientY);
          }
        };

        compareStage.addEventListener("pointermove", onMove);
        compareStage.addEventListener("pointerup", onUp);
        compareStage.addEventListener("pointercancel", onUp);
      });
    }

    // 分屏分割线直接拖动 + 键盘调节
    const splitDiv = stage.querySelector("#br-split-div");
    const splitHandle = stage.querySelector("#br-split-handle");
    if (splitDiv) {
      splitDiv.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        splitDiv.setPointerCapture(e.pointerId);

        const updateFromClientX = (clientX) => {
          const wrap = stage.querySelector("#br-compare-wrap");
          if (!wrap) return;
          const rect = wrap.getBoundingClientRect();
          if (!rect.width) return;
          splitPct = clamp(((clientX - rect.left) / rect.width) * 100, 0, 100);
          updateSplitDom();
        };

        const onMove = (ev) => updateFromClientX(ev.clientX);
        const onUp = () => {
          splitDiv.removeEventListener("pointermove", onMove);
          splitDiv.removeEventListener("pointerup", onUp);
          splitDiv.removeEventListener("pointercancel", onUp);
        };
        splitDiv.addEventListener("pointermove", onMove);
        splitDiv.addEventListener("pointerup", onUp);
        splitDiv.addEventListener("pointercancel", onUp);
      });
    }
    if (splitHandle) {
      splitHandle.addEventListener("keydown", (e) => {
        const step = e.shiftKey ? 10 : 2;
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          splitPct = clamp(splitPct - step, 0, 100);
          updateSplitDom();
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          splitPct = clamp(splitPct + step, 0, 100);
          updateSplitDom();
        }
      });
    }

    // GMA 行点击 → 右检查器选中项详情
    stage.querySelector("#br-stage-gma")?.addEventListener("click", runGmaCompare);
    stage.querySelectorAll("tr[data-gma-row]").forEach((row) => {
      row.addEventListener("click", () => {
        const key = row.dataset.gmaRow;
        const m = lastGmaCompare?.methods?.[key];
        if (!m) return;
        selectedGmaMethod = key;
        stage.querySelectorAll("tr[data-gma-row]").forEach((tr) =>
          tr.classList.toggle("is-selected", tr.dataset.gmaRow === key)
        );
        setSelection({
          title: `GMA · ${m.method}`,
          rows: [
            ["算法说明", m.label || "—"],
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
  }

  renderToolbar();
  renderLeftActions();
  renderLeft();
  renderStage();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "process" || topic === "viewing" || topic === "flywheel") {
      runSoftproof();
      runGmaCompare();
    }
  });

  if (getActiveProcess()) {
    // 非阻塞触发首次软打样与 4-GMA 对比，确保工作区外壳立即就绪且启动屏不被重算拖慢
    Promise.all([runSoftproof(), runGmaCompare()]);
  }

  return () => {
    unsub();
    if (stageRo) stageRo.disconnect();
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("keyup", onKeyUp);
    window.removeEventListener("blur", onBlur);
  };
}
