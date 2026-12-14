/* 工厂生产 ①：软打样与出图（少字、印前标准术语、防抖自动预览、真实像素取色与导出） */

import { apiPost, downloadDataUri, fileToBase64 } from "../../api.js";
import {
  bindDisclosures,
  disclosure,
  downloadText,
  emptyState,
  esc,
  labToCss,
  popover,
  safeImageUri,
  segmented,
  toast,
} from "../../components.js";
import { icon } from "../../icons.js";
import { navigate } from "../../router.js";
import { getActiveProcess, state, subscribe, updateProbeRgb } from "../../state.js";
import {
  formatGma,
  formatSrcSpace,
  formatViewingCondition,
  getGmaInfo,
  GMA_LIST,
  SRC_SPACE_LIST,
  SRC_VIEWING_LIST,
} from "../../terminology.js";
import {
  ensureSoftproofImage,
  resetSoftproofToBuiltIn,
  setSoftproofImage,
  workspaceCache,
} from "../../workspace-cache.js";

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

export async function renderFactorySoftproofView(stage, leftPanel, ctx) {
  const toolbar = ctx.toolbar;
  const leftActions = ctx.leftActions;
  const store = workspaceCache.softproof;
  const form = store.form;
  ensureSoftproofImage();

  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let spaceHeld = false;
  let isLoading = false;
  let debounceTimer = null;
  let runSeq = 0;

  let origBuf = null;
  let proofBuf = null;
  let probeMarker = null; // { u, v }
  let canvasHud = null; // { label, rgb255, lab }
  let stageRo = null;

  function refreshOrigBuffer() {
    const uri = safeImageUri(store.imageB64);
    origBuf = null;
    loadImagePixels(uri).then((buf) => {
      if (ctx.isActive() && buf && buf.uri === safeImageUri(store.imageB64)) origBuf = buf;
    });
  }

  function refreshProofBuffer() {
    const uri = safeImageUri(store.lastProof?.preview_b64 || "");
    proofBuf = null;
    if (!uri) return;
    loadImagePixels(uri).then((buf) => {
      if (ctx.isActive() && buf && buf.uri === safeImageUri(store.lastProof?.preview_b64 || "")) proofBuf = buf;
    });
  }

  refreshOrigBuffer();
  refreshProofBuffer();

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

  function computeDisplayPct() {
    const img = stage.querySelector("#br-compare-wrap img");
    if (img && img.naturalWidth && img.clientWidth) {
      return Math.max(1, Math.round((img.clientWidth * zoom * 100) / img.naturalWidth));
    }
    return Math.round(zoom * 100);
  }

  function applyTransform() {
    const wrap = stage.querySelector("#br-compare-wrap");
    if (wrap) {
      wrap.style.transform = `translate(${panX.toFixed(1)}px, ${panY.toFixed(1)}px) scale(${zoom.toFixed(4)})`;
    }
    const readout = toolbar?.querySelector("#br-zoom-readout");
    if (readout) {
      readout.textContent = `${computeDisplayPct()}%`;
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
    applyTransform();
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

  function scheduleSoftproof(delayMs = 300) {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      if (ctx.isActive()) runSoftproof();
    }, delayMs);
  }

  function setLoadingBar(active) {
    isLoading = active;
    const bar = stage.querySelector("#br-loading-bar");
    if (bar) bar.hidden = !active;
  }

  function renderToolbar() {
    if (!toolbar) return;
    const lastProof = store.lastProof;
    toolbar.hidden = false;
    toolbar.innerHTML = `
      <div class="wb-toolbar-start"><span id="br-vm-slot"></span></div>
      <div class="wb-toolbar-center">
        <div class="row" style="gap:4px">
          <button class="btn btn-sm" id="br-zoom-fit" type="button" title="适应画布">适应</button>
          <button class="btn btn-sm" id="br-zoom-100" type="button" title="按原图 100% 像素查看">100%</button>
          <button class="btn btn-sm" id="br-zoom-out" type="button" title="缩小" aria-label="缩小">−</button>
          <span class="mono toolbar-readout" id="br-zoom-readout">${computeDisplayPct()}%</span>
          <button class="btn btn-sm" id="br-zoom-in" type="button" title="放大" aria-label="放大">+</button>
        </div>
      </div>
      <div class="wb-toolbar-end">
        <button class="btn btn-sm" id="br-dl-file" type="button" ${lastProof?.file_b64 ? "" : "disabled"}>
          ${icon("download")}<span>${lastProof?.file_b64 ? `下载 ${esc(lastProof.output_mode)} 图像` : "下载印刷图"}</span>
        </button>
        <button class="btn btn-sm" id="br-cube-menu" type="button" aria-expanded="false">
          ${icon("cube")}<span>导出 .cube</span>${icon("chevronD")}
        </button>
      </div>
    `;

    const seg = segmented(
      [
        { value: "split", label: "分屏对比" },
        { value: "proof", label: "纯软打样" },
        { value: "oog", label: "超色域标红" },
      ],
      store.viewMode,
      (nextMode) => {
        store.viewMode = nextMode;
        renderStage();
      }
    );
    toolbar.querySelector("#br-vm-slot").replaceWith(seg);

    toolbar.querySelector("#br-zoom-fit").addEventListener("click", setFitZoom);
    toolbar.querySelector("#br-zoom-100").addEventListener("click", setNative100Zoom);
    toolbar.querySelector("#br-zoom-out").addEventListener("click", () => stepZoom(1 / 1.25));
    toolbar.querySelector("#br-zoom-in").addEventListener("click", () => stepZoom(1.25));

    toolbar.querySelector("#br-dl-file").addEventListener("click", () => {
      if (!store.lastProof?.file_b64) return;
      const ext = (store.lastProof.file_format || "tiff").toLowerCase();
      downloadDataUri(store.lastProof.file_b64, `softproof-${store.lastProof.gma}.${ext}`);
    });

    const cubeBtn = toolbar.querySelector("#br-cube-menu");
    cubeBtn.addEventListener("click", () => {
      const box = document.createElement("div");
      box.style.display = "flex";
      box.style.flexDirection = "column";
      box.style.gap = "8px";
      box.style.minWidth = "220px";
      box.innerHTML = `
        <div class="sec-title" style="margin:0">导出 3D LUT（.cube）</div>
        <div class="grid-2">
          <div class="field">
            <label for="br-cube-size">网格精度</label>
            <select class="input" id="br-cube-size">
              <option value="17" ${form.grid_size === 17 ? "selected" : ""}>标准 17³</option>
              <option value="33" ${form.grid_size === 33 ? "selected" : ""}>高精度 33³</option>
              <option value="9" ${form.grid_size === 9 ? "selected" : ""}>快速 9³</option>
            </select>
          </div>
          <div class="field">
            <label for="br-cube-mode">用途</label>
            <select class="input" id="br-cube-mode">
              <option value="softproof_rgb" ${form.cube_mode === "softproof_rgb" ? "selected" : ""}>软打样模拟</option>
              <option value="gma_pcs_rgb" ${form.cube_mode === "gma_pcs_rgb" ? "selected" : ""}>仅色域压缩</option>
            </select>
          </div>
        </div>
        <button class="btn btn-primary btn-block" id="br-export-cube" type="button">
          ${icon("download")}<span>导出 .cube 文件</span>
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
        ${icon("eye")}<span>刷新软打样预览</span>
      </button>
      <button class="btn btn-block" id="br-go-lab-gma" type="button">
        ${icon("flask")}<span>在实验室对比 4 种算法</span>
      </button>
    `;
    leftActions.querySelector("#br-run-proof").addEventListener("click", runSoftproof);
    leftActions.querySelector("#br-go-lab-gma").addEventListener("click", () => navigate("#/lab/gma"));
  }

  function renderLeft() {
    const gmaInfo = getGmaInfo(form.gma);
    const basicHtml = `
      <div class="dropzone" id="br-drop">
        <div style="font-weight:600;font-size:12px">${esc(store.imageName)}</div>
        <div style="font-size:11px;margin-top:3px">拖入设计图（PNG / JPG / TIFF）或点击更换</div>
        <input type="file" id="br-file" accept="image/*" hidden>
      </div>
      ${
        store.isBuiltIn
          ? ""
          : `<button class="btn btn-sm btn-block" id="br-use-sample" type="button">切回内置测试卡</button>`
      }

      <div class="field">
        <label for="br-src-space">原图色彩空间</label>
        <select class="input" id="br-src-space">
          ${SRC_SPACE_LIST.map(
            (s) => `<option value="${esc(s.id)}" ${form.src_space === s.id ? "selected" : ""}>${esc(s.factory)}</option>`
          ).join("")}
        </select>
      </div>

      <div class="field">
        <label for="br-gma">打样意图（色域压缩方式）</label>
        <select class="input" id="br-gma">
          ${GMA_LIST.map(
            (g) => `<option value="${esc(g.id)}" ${form.gma === g.id ? "selected" : ""}>${esc(g.factoryLabel)}</option>`
          ).join("")}
        </select>
        <div id="br-gma-hint" style="font-size:11px;color:var(--label-3);margin-top:4px">${esc(gmaInfo.factoryDesc)}</div>
      </div>
    `;

    const advHtml = `
      <div class="field">
        <label for="br-src-vc">设计端屏幕环境</label>
        <select class="input" id="br-src-vc">
          ${SRC_VIEWING_LIST.map(
            (v) => `<option value="${esc(v.id)}" ${form.src_vc === v.id ? "selected" : ""}>${esc(v.factory)}</option>`
          ).join("")}
        </select>
      </div>

      <div class="field">
        <label><span>总墨量上限 TAC</span><span class="mono" id="br-tac-val">${form.tac_limit}%</span></label>
        <input type="range" id="br-tac" min="200" max="400" step="10" value="${form.tac_limit}">
      </div>

      <div class="field">
        <label><span>超色域标红阈值</span><span class="mono" id="br-oog-val">${form.oog_threshold_ucs}</span></label>
        <input type="range" id="br-oog" min="1" max="10" step="0.5" value="${form.oog_threshold_ucs}">
      </div>

      <label class="row" style="font-size:12px;cursor:pointer">
        <input type="checkbox" id="br-fw" ${form.use_flywheel ? "checked" : ""}>
        <span>启用当前机台校准修正</span>
      </label>
    `;

    leftPanel.innerHTML =
      disclosure("设计稿与打样意图", basicHtml, true, "factory.sp.basic") +
      disclosure("高级控制（墨量与校准）", advHtml, false, "factory.sp.adv");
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
    leftPanel.querySelector("#br-use-sample")?.addEventListener("click", () => {
      resetSoftproofToBuiltIn();
      probeMarker = null;
      canvasHud = null;
      refreshOrigBuffer();
      setFitZoom();
      renderLeft();
      runSoftproof();
    });

    leftPanel.querySelector("#br-src-space").addEventListener("change", (e) => {
      form.src_space = e.target.value;
      scheduleSoftproof(200);
    });
    leftPanel.querySelector("#br-gma").addEventListener("change", (e) => {
      form.gma = e.target.value;
      const hint = leftPanel.querySelector("#br-gma-hint");
      if (hint) hint.textContent = getGmaInfo(form.gma).factoryDesc;
      scheduleSoftproof(200);
    });
    leftPanel.querySelector("#br-src-vc").addEventListener("change", (e) => {
      form.src_vc = e.target.value;
      scheduleSoftproof(200);
    });
    leftPanel.querySelector("#br-tac").addEventListener("input", (e) => {
      form.tac_limit = Number(e.target.value);
      leftPanel.querySelector("#br-tac-val").textContent = `${form.tac_limit}%`;
      scheduleSoftproof(350);
    });
    leftPanel.querySelector("#br-oog").addEventListener("input", (e) => {
      form.oog_threshold_ucs = Number(e.target.value);
      leftPanel.querySelector("#br-oog-val").textContent = `${form.oog_threshold_ucs}`;
      scheduleSoftproof(350);
    });
    leftPanel.querySelector("#br-fw").addEventListener("change", (e) => {
      form.use_flywheel = e.target.checked;
      scheduleSoftproof(150);
    });
  }

  async function loadFile(f) {
    try {
      const b64 = await fileToBase64(f);
      setSoftproofImage(b64, f.name);
      probeMarker = null;
      canvasHud = null;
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
      toast("请先在「工艺库」导入印刷机 ICC 文件", "warn");
      renderStage();
      return;
    }
    const mySeq = ++runSeq;
    const btn = leftActions?.querySelector("#br-run-proof");
    if (btn) btn.disabled = true;
    setLoadingBar(true);
    try {
      const res = await apiPost(
        "/api/engine/softproof",
        {
          image_b64: store.imageB64,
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
      if (mySeq !== runSeq || !ctx.isActive()) return;
      store.lastProof = res;
      store.lastProofProcessId = proc.id;
      refreshProofBuffer();
      renderToolbar();
      renderStage();
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "软打样计算失败", "err");
    } finally {
      if (mySeq === runSeq) {
        if (btn) btn.disabled = false;
        setLoadingBar(false);
      }
    }
  }

  async function exportCube(btnEl) {
    const proc = getActiveProcess();
    if (!proc) return toast("请先选择目标印刷工艺", "warn");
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
      downloadText(res.cube_text, res.filename || "softproof.cube");
      toast(`已导出 ${res.filename}`, "ok");
    } catch (e) {
      if (e.name !== "AbortError") toast(e.message || "3D LUT 导出失败", "err");
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  function updateSplitDom() {
    const ov = stage.querySelector("#br-split-ov");
    const dv = stage.querySelector("#br-split-div");
    const handle = stage.querySelector("#br-split-handle");
    if (ov) ov.style.clipPath = `inset(0 ${100 - store.splitPct}% 0 0)`;
    if (dv) dv.style.left = `${store.splitPct}%`;
    if (handle) handle.setAttribute("aria-valuenow", String(Math.round(store.splitPct)));
  }

  function updateCanvasHudDom() {
    const hud = stage.querySelector("#br-canvas-hud");
    if (!hud) return;
    const rightCollapsed = document.getElementById("wb-app")?.classList.contains("right-collapsed");
    if (!canvasHud || !rightCollapsed) {
      hud.hidden = true;
      return;
    }
    const lab = state.probe.lab;
    const labStr = Array.isArray(lab) ? lab.map((v) => Number(v).toFixed(1)).join(", ") : "—";
    hud.hidden = false;
    hud.innerHTML = `
      <span class="canvas-probe-hud-swatch" style="background:${labToCss(lab)}"></span>
      <span>${esc(canvasHud.label)}</span>
      <span class="mono">Lab [${labStr}]</span>
      <span class="mono">RGB(${canvasHud.rgb255.join(",")})</span>
      <button class="canvas-probe-hud-close" type="button" id="br-hud-close" aria-label="关闭取色提示">×</button>
    `;
    hud.querySelector("#br-hud-close")?.addEventListener("click", (e) => {
      e.stopPropagation();
      canvasHud = null;
      hud.hidden = true;
    });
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
      Boolean(store.lastProof) &&
      (store.viewMode === "proof" || (store.viewMode === "split" && u * 100 > store.splitPct));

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

    const label = useProof ? `软打样 (${px},${py})` : `原图 (${px},${py})`;
    canvasHud = { label, rgb255: rgb01.map((c) => Math.round(c * 255)) };
    updateCanvasHudDom();

    if (useProof) {
      updateProbeRgb(rgb01, "srgb", label);
    } else {
      const isPq = form.src_space === "pq-rec2020";
      const rgbSpace = isPq ? "rec2020" : form.src_space;
      updateProbeRgb(rgb01, rgbSpace, label);
    }
  }

  function renderStage() {
    if (stageRo) {
      stageRo.disconnect();
      stageRo = null;
    }
    const proc = getActiveProcess();
    if (!proc) {
      stage.innerHTML = emptyState({
        iconName: "compare",
        title: "尚未导入印刷工艺 ICC",
        desc: "请先在「工艺库」导入一台印刷机与纸张的 ICC 特性文件，即可执行软打样预览。",
        action: `<a class="btn btn-primary" href="#/factory/processes">前往工艺库导入</a>`,
      });
      return;
    }

    const lastProof = store.lastProof;
    const gw = lastProof?.gamut_warning;
    const stats = lastProof?.lut_stats;
    const proofUri = safeImageUri(lastProof?.preview_b64 || "");
    const oogUri = safeImageUri(gw?.mask_b64 || "");
    const origUri = safeImageUri(store.imageB64);

    const crosshairHtml = `<span class="compare-crosshair" id="br-crosshair" ${
      probeMarker
        ? `style="left:${(probeMarker.u * 100).toFixed(3)}%;top:${(probeMarker.v * 100).toFixed(3)}%"`
        : "hidden"
    } aria-hidden="true"></span>`;

    let canvasHtml = "";
    let tagsHtml = "";
    if (!lastProof) {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${origUri}" alt="设计原图" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag left">原图 · ${esc(formatSrcSpace(form.src_space, "factory"))}</span>`;
    } else if (store.viewMode === "split") {
      canvasHtml = `
        <div class="compare-wrap" id="br-compare-wrap">
          <img src="${proofUri}" alt="软打样效果" draggable="false">
          <div class="compare-overlay" id="br-split-ov" style="clip-path:inset(0 ${100 - store.splitPct}% 0 0)">
            <img src="${origUri}" alt="设计原图" draggable="false">
          </div>
          <div class="compare-divider" id="br-split-div" style="left:${store.splitPct}%">
            <div class="compare-handle" id="br-split-handle" role="slider" tabindex="0" aria-label="拖动分屏对比线" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(store.splitPct)}"></div>
          </div>
          ${crosshairHtml}
        </div>
      `;
      tagsHtml = `
        <span class="compare-tag left">原图 · ${esc(formatSrcSpace(form.src_space, "factory"))}</span>
        <span class="compare-tag right">软打样 · ${esc(formatGma(lastProof.gma, "factory"))}</span>
      `;
    } else if (store.viewMode === "proof") {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${proofUri}" alt="软打样效果" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag right">印刷软打样（${esc(formatGma(lastProof.gma, "factory"))}）</span>`;
    } else {
      canvasHtml = `<div class="compare-wrap" id="br-compare-wrap"><img src="${oogUri}" alt="超色域标红热图" draggable="false">${crosshairHtml}</div>`;
      tagsHtml = `<span class="compare-tag right"><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:#ff2d82;margin-right:5px;vertical-align:middle"></i>品红区域 = 超出当前印刷色域</span>`;
    }

    stage.innerHTML = `
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">${icon("compare")}软打样预览</div>
            <div class="card-sub">
              ${esc(formatSrcSpace(form.src_space, "factory"))} → ${esc(proc.name)}（${esc(formatViewingCondition(state.dstViewing, "factory"))}）
              ${stats?.flywheel_applied ? `· <strong style="color:var(--green)">已启用机台校准 v${stats.flywheel_version}</strong>` : "· 标准 ICC"}
              · 点击画面取色 · 滚轮缩放 · 空格拖动
            </div>
          </div>
        </div>

        <div class="compare-stage ${spaceHeld ? "is-space-pan" : ""}" id="br-compare-stage">
          <div class="stage-loading-bar" id="br-loading-bar" ${isLoading ? "" : "hidden"}></div>
          ${canvasHtml}
          ${tagsHtml}
          <div class="canvas-probe-hud" id="br-canvas-hud" hidden></div>
        </div>

        ${
          gw
            ? `
          <div class="grid-3" style="margin-top:12px">
            <div class="kpi">
              <div class="kpi-label">超色域像素占比</div>
              <div class="kpi-val">${(gw.out_of_gamut_ratio * 100).toFixed(1)}%</div>
              <div class="kpi-sub">${gw.out_of_gamut_pixels.toLocaleString()} / ${gw.total_pixels.toLocaleString()} 像素超域</div>
            </div>
            <div class="kpi">
              <div class="kpi-label">平均 / 95% 视觉色差</div>
              <div class="kpi-val">${gw.mean_de_ucs} / ${gw.p95_de_ucs}</div>
              <div class="kpi-sub">最大色差 ${gw.max_de_ucs} · 可切超色域定位</div>
            </div>
            <div class="kpi">
              <div class="kpi-label">画面最大总墨量（TAC）</div>
              <div class="kpi-val">${lastProof.max_image_tac != null ? `${lastProof.max_image_tac}%` : "不适用"}</div>
              <div class="kpi-sub">当前总墨量上限 ${stats?.tac_limit != null ? `${stats.tac_limit}%` : "未限制"}</div>
            </div>
          </div>
        `
            : ""
        }
      </div>
    `;

    updateCanvasHudDom();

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

    if (compareStageEl) {
      compareStageEl.addEventListener(
        "wheel",
        (e) => {
          e.preventDefault();
          const rect = compareStageEl.getBoundingClientRect();
          const mx = e.clientX - (rect.left + rect.width / 2);
          const my = e.clientY - (rect.top + rect.height / 2);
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

      compareStageEl.addEventListener("pointerdown", (e) => {
        if (e.target.closest("#br-split-div, #br-canvas-hud")) return;
        const isPanGesture = e.button === 1 || (e.button === 0 && spaceHeld);
        if (e.button !== 0 && e.button !== 1) return;

        const startX = e.clientX;
        const startY = e.clientY;
        const origPanX = panX;
        const origPanY = panY;
        let moved = false;

        if (isPanGesture) {
          e.preventDefault();
          compareStageEl.classList.add("is-panning");
          compareStageEl.setPointerCapture(e.pointerId);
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
          compareStageEl.removeEventListener("pointermove", onMove);
          compareStageEl.removeEventListener("pointerup", onUp);
          compareStageEl.removeEventListener("pointercancel", onUp);
          compareStageEl.classList.remove("is-panning");
          if (!isPanGesture && !moved && ev.type === "pointerup") {
            sampleCanvasAt(ev.clientX, ev.clientY);
          }
        };

        compareStageEl.addEventListener("pointermove", onMove);
        compareStageEl.addEventListener("pointerup", onUp);
        compareStageEl.addEventListener("pointercancel", onUp);
      });
    }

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
          store.splitPct = clamp(((clientX - rect.left) / rect.width) * 100, 0, 100);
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
          store.splitPct = clamp(store.splitPct - step, 0, 100);
          updateSplitDom();
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          store.splitPct = clamp(store.splitPct + step, 0, 100);
          updateSplitDom();
        }
      });
    }
  }

  renderToolbar();
  renderLeftActions();
  renderLeft();
  renderStage();

  const unsub = subscribe((topic) => {
    if (!ctx.isActive()) return;
    if (topic === "probe") {
      updateCanvasHudDom();
    } else if (topic === "process" || topic === "viewing" || topic === "flywheel") {
      runSoftproof();
    }
  });

  const proc = getActiveProcess();
  if (proc && (!store.lastProof || store.lastProofProcessId !== proc.id)) {
    runSoftproof();
  }

  return () => {
    unsub();
    if (debounceTimer) clearTimeout(debounceTimer);
    if (stageRo) stageRo.disconnect();
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("keyup", onKeyUp);
    window.removeEventListener("blur", onBlur);
  };
}
