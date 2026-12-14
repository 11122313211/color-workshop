/* three.js 真 3D 渲染器：等距欧氏 CIELAB 坐标系 + 真实非凸 SMGBD / Qhull 凸包可切换网格 + L*a*b* 坐标轴。
 *
 * 本模块由 gamut-view.js 在首次切入 3D 模式时动态 import（three.js 约 2.1MB，
 * 静态引入会拖慢首屏）。模块顶层自注册：
 *   draw(canvas, data, state, spectrum) → 屏幕点集 {sx, sy, lab}
 *   hitTest(screenPts, px, py, radius)  → 最近点
 *   dispose()
 */

import * as THREE from "/static/vendor/three/three.module.js";
import { registerRenderer } from "./gamut-view.js";
import { labToLinearRgb, resolveToken } from "./components.js";

/* ---------- 严格等距右手欧氏 CIELAB 坐标：1 ΔL* === 1 Δa* === 1 Δb* ---------- */
// 原点在中性灰 (L*=50, a*=0, b*=0)；统一缩放 1/128，消除 L* 轴纵向拉伸失真。
// Three.js 为 Y-up 右手系 (+X 右, +Y 上, +Z 朝屏幕外)：
// 令 +a* → +X、+L* → +Y、+b* → -Z，满足 (+a*) × (+b*) = (+X) × (-Z) = +Y = +L*（标准右手 CIELAB，
// 从 +L* 俯视时色相角 h_ab = atan2(b*, a*) 严格逆时针递增：+a* 红(0°) → +b* 黄(90°) → −a* 绿(180°) → −b* 蓝(270°)）。
const LAB_SCALE = 1 / 128;
const GRID_EXTENT = 100 * LAB_SCALE; // a*, b* ∈ [-100, +100]
const AXIS_TIP = 112 * LAB_SCALE;    // 坐标轴外延至 ±112，穿出色域外缘同时避免过多无效空白
const L0_Y = -50 * LAB_SCALE;        // L*=0 底部黑点平面
const L100_Y = 50 * LAB_SCALE;       // L*=100 顶部白点平面
const ORTHO_HALF_H = 0.68;           // 紧凑科学正交半视高，使 3D 色域体饱满铺满视口
const ORTHO_HALF_W = 1.04;           // 自适应水平包络半宽，保证窄/宽画布下四轴标签均有舒适留白不贴边

function labPos(lab) {
  return [lab[1] * LAB_SCALE, (lab[0] - 50) * LAB_SCALE, -lab[2] * LAB_SCALE];
}

/* ---------- 3D 轴标文字 Sprite（正交恒定字号，绝不近大远小） ---------- */

function makeAxisLabelSprite(text, colorCss, haloCss, { baseW = 0.27, baseH = 0.09, fontSize = 34 } = {}) {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 84;
  const g = c.getContext("2d");
  g.clearRect(0, 0, c.width, c.height);
  g.font = `700 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, sans-serif`;
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.lineJoin = "round";
  g.strokeStyle = haloCss || "rgba(255,255,255,0.96)";
  g.lineWidth = 9;
  g.strokeText(text, c.width / 2, c.height / 2);
  g.fillStyle = colorCss || "#a0a0a8";
  g.fillText(text, c.width / 2, c.height / 2);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  // depthTest: true 确保被实心色域遮挡在背面的标签自然隐于体后，绝不穿透压到前侧异色面上
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false });
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(baseW, baseH, 1);
  sprite.userData.baseScale = [baseW, baseH];
  return sprite;
}

function buildAxesGroup() {
  const group = new THREE.Group();
  const labelColor = resolveToken("--label-2") || "#a0a0a8";
  const gridColor = resolveToken("--label-3") || "#6c6c75";
  const haloColor = resolveToken("--bg-elev") || "#ffffff";

  // 1) 单一洁净 L*=50 赤道 a*b* 物理等距网格（范围 [-100, +100]，步长 25，不再叠加双层网格干扰读数）
  const gridPts = [];
  for (let v = -100; v <= 100; v += 25) {
    const p = v * LAB_SCALE;
    gridPts.push(p, 0, -GRID_EXTENT, p, 0, GRID_EXTENT);
    gridPts.push(-GRID_EXTENT, 0, p, GRID_EXTENT, 0, p);
  }
  const gridGeom = new THREE.BufferGeometry();
  gridGeom.setAttribute("position", new THREE.Float32BufferAttribute(gridPts, 3));
  const gridMat = new THREE.LineBasicMaterial({
    color: new THREE.Color(gridColor),
    transparent: true,
    opacity: 0.25,
  });
  group.add(new THREE.LineSegments(gridGeom, gridMat));

  // 轴上 ±50 / ±100 与 L* 0/25/50/75/100 短刻度线
  const tickPts = [];
  const tickLen = 0.024;
  for (const v of [-100, -50, 50, 100]) {
    const p = v * LAB_SCALE;
    tickPts.push(p, 0, -tickLen, p, 0, tickLen);
    tickPts.push(-tickLen, 0, p, tickLen, 0, p);
  }
  for (const lv of [0, 25, 75, 100]) {
    const py = (lv - 50) * LAB_SCALE;
    tickPts.push(-tickLen, py, 0, tickLen, py, 0);
  }
  const tickGeom = new THREE.BufferGeometry();
  tickGeom.setAttribute("position", new THREE.Float32BufferAttribute(tickPts, 3));
  group.add(
    new THREE.LineSegments(
      tickGeom,
      new THREE.LineBasicMaterial({ color: new THREE.Color(labelColor), transparent: true, opacity: 0.55 })
    )
  );

  // 2) CIELAB 右手物理坐标轴（正交等距，正轴配小巧统一 3D 方向箭头，零近大远小畸变）
  const axisSeg = (p0, p1, hex) => {
    const geom = new THREE.BufferGeometry().setAttribute(
      "position",
      new THREE.Float32BufferAttribute([...p0, ...p1], 3)
    );
    const mat = new THREE.LineBasicMaterial({ color: hex, transparent: true, opacity: 0.92 });
    return new THREE.Line(geom, mat);
  };
  const makeArrowCone = (pos, dir, hex) => {
    const cone = new THREE.Mesh(
      new THREE.ConeGeometry(0.02, 0.06, 12),
      new THREE.MeshBasicMaterial({ color: hex })
    );
    cone.position.set(pos[0], pos[1], pos[2]);
    const q = new THREE.Quaternion().setFromUnitVectors(
      new THREE.Vector3(0, 1, 0),
      new THREE.Vector3(dir[0], dir[1], dir[2]).normalize()
    );
    cone.quaternion.copy(q);
    return cone;
  };
  const spineColor = new THREE.Color(labelColor);
  group.add(
    axisSeg([0, L0_Y - 0.04, 0], [0, L100_Y + 0.09, 0], spineColor), // L* 纵轴 (+Y)
    axisSeg([0, 0, 0], [AXIS_TIP, 0, 0], 0xe6397b),                   // +a* 红 (+X)
    axisSeg([0, 0, 0], [-AXIS_TIP, 0, 0], 0x2eb872),                  // -a* 绿 (-X)
    axisSeg([0, 0, 0], [0, 0, -AXIS_TIP], 0xd9a800),                  // +b* 黄 (-Z, 俯视 90° 逆时针)
    axisSeg([0, 0, 0], [0, 0, AXIS_TIP], 0x2b82f6),                   // -b* 蓝 (+Z, 俯视 270°)
    makeArrowCone([0, L100_Y + 0.1, 0], [0, 1, 0], spineColor),
    makeArrowCone([AXIS_TIP + 0.01, 0, 0], [1, 0, 0], 0xe6397b),
    makeArrowCone([0, 0, -AXIS_TIP - 0.01], [0, 0, -1], 0xd9a800)
  );

  // 3) 端点文字标注（沿 L*=50 赤道外缘 + L* 顶底，全部恒定字号，随缩放自适应）
  const labelSpecs = [
    ["L*100", [0, L100_Y + 0.16, 0], labelColor],
    ["L*0", [0, L0_Y - 0.11, 0], labelColor],
    ["+a* 红", [AXIS_TIP + 0.13, 0.01, 0], "#e6397b"],
    ["−a* 绿", [-AXIS_TIP - 0.13, 0.01, 0], "#2eb872"],
    ["+b* 黄", [0, 0.01, -AXIS_TIP - 0.13], "#d9a800"],
    ["−b* 蓝", [0, 0.01, AXIS_TIP + 0.13], "#2b82f6"],
  ];
  const labelSprites = [];
  for (const [txt, pos, col] of labelSpecs) {
    const sp = makeAxisLabelSprite(txt, col, haloColor);
    sp.position.set(pos[0], pos[1], pos[2]);
    group.add(sp);
    labelSprites.push(sp);
  }
  // 网格边缘标出 ±100 标尺，使等距物理单位一目了然
  for (const [txt, pos] of [
    ["+100", [GRID_EXTENT, -0.05, 0]],
    ["−100", [-GRID_EXTENT, -0.05, 0]],
    ["+100", [0, -0.05, -GRID_EXTENT]],
    ["−100", [0, -0.05, GRID_EXTENT]],
  ]) {
    const sp = makeAxisLabelSprite(txt, labelColor, haloColor, { baseW: 0.17, baseH: 0.058, fontSize: 24 });
    sp.position.set(pos[0], pos[1], pos[2]);
    group.add(sp);
    labelSprites.push(sp);
  }

  return { group, gridMat, labelSprites };
}

function disposeGroup(group) {
  if (!group) return;
  group.traverse((obj) => {
    if (obj.geometry) obj.geometry.dispose();
    if (obj.material) {
      if (obj.material.map) obj.material.map.dispose();
      obj.material.dispose();
    }
  });
}

/* ---------- 渲染上下文 ---------- */

let ctx = null;

function ensureCtx(canvas) {
  if (ctx && ctx.canvas === canvas) return ctx;
  if (ctx) disposeCtx();
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setClearColor(0x000000, 0);

  const scene = new THREE.Scene();
  // 科学正交投影相机：完全保持 1 ΔL* === 1 Δa* === 1 Δb* 几何比例与平行网格，彻底消除近大远小畸变
  const camera = new THREE.OrthographicCamera(-ORTHO_HALF_H, ORTHO_HALF_H, ORTHO_HALF_H, -ORTHO_HALF_H, 0.1, 20);
  const ambient = new THREE.AmbientLight(0xffffff, 1.85);
  const dir = new THREE.DirectionalLight(0xffffff, 1.05);
  const rim = new THREE.DirectionalLight(0xffffff, 0.55);
  rim.position.set(-2, -1.5, -2);
  scene.add(ambient, dir, rim);

  const axes = buildAxesGroup();
  scene.add(axes.group);

  ctx = {
    canvas,
    renderer,
    scene,
    camera,
    dir,
    axes,
    themeKey: document.documentElement.dataset.theme || "",
    points: null,
    meshNonConvex: null,
    meshConvex: null,
    uniforms: null,
    dataRef: null,
  };
  return ctx;
}

function disposeCtx() {
  if (!ctx) return;
  for (const key of ["points", "meshNonConvex", "meshConvex"]) {
    const obj = ctx[key];
    if (!obj) continue;
    ctx.scene.remove(obj);
    obj.geometry.dispose();
    obj.material.dispose();
  }
  if (ctx.axes?.group) {
    ctx.scene.remove(ctx.axes.group);
    disposeGroup(ctx.axes.group);
  }
  ctx.renderer.dispose();
  ctx = null;
}

function buildSurfaceMesh(verticesLab, triangles, opacity = 0.56) {
  if (!Array.isArray(verticesLab) || !verticesLab.length || !Array.isArray(triangles) || !triangles.length) {
    return null;
  }
  const n = verticesLab.length;
  const pos = new Float32Array(n * 3);
  const col = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const p = labPos(verticesLab[i]);
    pos[i * 3] = p[0];
    pos[i * 3 + 1] = p[1];
    pos[i * 3 + 2] = p[2];
    const rgb = labToLinearRgb(verticesLab[i]);
    col[i * 3] = rgb[0];
    col[i * 3 + 1] = rgb[1];
    col[i * 3 + 2] = rgb[2];
  }
  const index = [];
  for (const t of triangles) {
    if (t[0] < n && t[1] < n && t[2] < n) index.push(t[0], t[1], t[2]);
  }
  if (!index.length) return null;
  // 统一校验封闭网格有向体积符号，确保 SMGBD / RGB 立方体 / Qhull 凸包顶点法线均朝外光照正确
  let cx = 0, cy = 0, cz = 0;
  for (let i = 0; i < n; i++) {
    cx += pos[i * 3];
    cy += pos[i * 3 + 1];
    cz += pos[i * 3 + 2];
  }
  cx /= n; cy /= n; cz /= n;
  let signedVol6 = 0;
  for (let k = 0; k < index.length; k += 3) {
    const i0 = index[k] * 3, i1 = index[k + 1] * 3, i2 = index[k + 2] * 3;
    const ax = pos[i0] - cx, ay = pos[i0 + 1] - cy, az = pos[i0 + 2] - cz;
    const bx = pos[i1] - cx, by = pos[i1 + 1] - cy, bz = pos[i1 + 2] - cz;
    const dx = pos[i2] - cx, dy = pos[i2 + 1] - cy, dz = pos[i2 + 2] - cz;
    signedVol6 += ax * (by * dz - bz * dy) + ay * (bz * dx - bx * dz) + az * (bx * dy - by * dx);
  }
  if (signedVol6 < 0) {
    for (let k = 0; k < index.length; k += 3) {
      const tmp = index[k + 1];
      index[k + 1] = index[k + 2];
      index[k + 2] = tmp;
    }
  }
  const geom = new THREE.BufferGeometry();
  geom.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geom.setAttribute("color", new THREE.BufferAttribute(col, 3));
  geom.setIndex(index);
  geom.computeVertexNormals();
  const mat = new THREE.MeshLambertMaterial({
    vertexColors: true,
    transparent: true,
    opacity,
    side: THREE.FrontSide,
    depthWrite: true,
  });
  return new THREE.Mesh(geom, mat);
}

function buildGamutObjects(data) {
  const labs = data.lab_points || [];
  const n = labs.length;
  const positions = new Float32Array(n * 3);
  const colors = new Float32Array(n * 3);
  const aLabs = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const p = labPos(labs[i]);
    positions[i * 3] = p[0];
    positions[i * 3 + 1] = p[1];
    positions[i * 3 + 2] = p[2];
    const rgb = labToLinearRgb(labs[i]);
    colors[i * 3] = rgb[0];
    colors[i * 3 + 1] = rgb[1];
    colors[i * 3 + 2] = rgb[2];
    aLabs[i] = labs[i][0];
  }
  const geom = new THREE.BufferGeometry();
  geom.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geom.setAttribute("aColor", new THREE.BufferAttribute(colors, 3));
  geom.setAttribute("aLab", new THREE.BufferAttribute(aLabs, 1));

  const uniforms = {
    uSlice: { value: -1 },
    uSliceOn: { value: 0 },
    uSize: { value: 1.0 * Math.min(window.devicePixelRatio || 1, 2) },
  };
  const points = new THREE.Points(
    geom,
    new THREE.ShaderMaterial({
      uniforms,
      transparent: true,
      depthWrite: false,
      vertexShader: `
        attribute vec3 aColor;
        attribute float aLab;
        varying vec3 vColor;
        varying float vL;
        uniform float uSize;
        void main() {
          vColor = aColor;
          vL = aLab;
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = uSize * 3.8;
          gl_Position = projectionMatrix * mv;
        }
      `,
      fragmentShader: `
        varying vec3 vColor;
        varying float vL;
        uniform float uSlice;
        uniform float uSliceOn;
        void main() {
          vec2 d = gl_PointCoord - vec2(0.5);
          if (dot(d, d) > 0.25) discard;
          float a = uSliceOn > 0.5 ? (abs(vL - uSlice) <= 6.0 ? 0.95 : 0.06) : 0.88;
          if (a < 0.02) discard;
          gl_FragColor = vec4(vColor, a);
          #include <colorspace_fragment>
        }
      `,
    })
  );

  // 优先构建后端真实非凸表面（SMGBD / RGB 立方体外表面），同时保留 Qhull 凸包以供对比切换
  const nc = data.surface_nonconvex;
  const meshNonConvex =
    nc && Array.isArray(nc.vertices) && Array.isArray(nc.triangles)
      ? buildSurfaceMesh(nc.vertices, nc.triangles, 0.94)
      : null;
  const meshConvex =
    data.surface && Array.isArray(data.surface.triangles)
      ? buildSurfaceMesh(labs, data.surface.triangles, 0.86)
      : null;

  return { points, meshNonConvex, meshConvex, uniforms };
}

function refreshObjects(data) {
  if (!ctx || ctx.dataRef === data) return;
  for (const key of ["points", "meshNonConvex", "meshConvex"]) {
    if (ctx[key]) {
      ctx.scene.remove(ctx[key]);
      ctx[key].geometry.dispose();
      ctx[key].material.dispose();
      ctx[key] = null;
    }
  }
  const built = buildGamutObjects(data);
  ctx.points = built.points;
  ctx.meshNonConvex = built.meshNonConvex;
  ctx.meshConvex = built.meshConvex;
  ctx.uniforms = built.uniforms;
  ctx.dataRef = data;
  ctx.scene.add(ctx.points);
  if (ctx.meshNonConvex) ctx.scene.add(ctx.meshNonConvex);
  if (ctx.meshConvex) ctx.scene.add(ctx.meshConvex);
}

function syncAxesTheme(c) {
  const curTheme = document.documentElement.dataset.theme || "";
  if (c.themeKey === curTheme) return;
  c.themeKey = curTheme;
  c.scene.remove(c.axes.group);
  disposeGroup(c.axes.group);
  c.axes = buildAxesGroup();
  c.scene.add(c.axes.group);
}

/* ---------- 注册表契约实现 ---------- */

const gamutThree = {
  name: "three",
  draw(canvas, data, state) {
    let c;
    try {
      c = ensureCtx(canvas);
    } catch (e) {
      return null;
    }
    syncAxesTheme(c);

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(canvas.clientWidth || 420, 50);
    const h = Math.max(canvas.clientHeight || 340, 50);
    c.renderer.setPixelRatio(dpr);
    c.renderer.setSize(w, h, false);

    // 正交相机以标准 CIELAB 赤道中性灰原点 (L*=50, a*=0, b*=0) 为观察靶点，按画布宽高比与俯仰角紧致适配
    const th = (state.theta * Math.PI) / 180;
    const ph = (state.phi * Math.PI) / 180;
    const aspect = w / h;
    const pitchHalfH = Math.max(ORTHO_HALF_H, 1.05 * Math.abs(Math.sin(ph)));
    const baseHalfH = Math.max(pitchHalfH, ORTHO_HALF_W / Math.max(aspect, 0.55));
    const camZoom = Math.min(3.0, Math.max(0.55, 2.75 / (state.zoom || 2.75)));
    c.camera.left = -baseHalfH * aspect;
    c.camera.right = baseHalfH * aspect;
    c.camera.top = baseHalfH;
    c.camera.bottom = -baseHalfH;
    c.camera.zoom = camZoom;
    c.camera.position
      .set(Math.cos(ph) * Math.sin(th), Math.sin(ph), Math.cos(ph) * Math.cos(th))
      .multiplyScalar(6.0);
    c.camera.lookAt(0, 0, 0);
    c.dir.position.copy(c.camera.position).add(new THREE.Vector3(1.2, 2.4, 1.0));
    c.camera.updateProjectionMatrix();

    // 保持轴端文字在任意视口比例与缩放倍率下字号清晰恒定
    if (c.axes?.labelSprites) {
      const spriteScale = (baseHalfH / 0.78) / Math.pow(camZoom, 0.75);
      for (const sp of c.axes.labelSprites) {
        const [bw, bh] = sp.userData.baseScale || [0.27, 0.09];
        sp.scale.set(bw * spriteScale, bh * spriteScale, 1);
      }
    }

    refreshObjects(data);

    if (c.uniforms) {
      c.uniforms.uSliceOn.value = state.slice == null ? 0 : 1;
      c.uniforms.uSlice.value = state.slice == null ? -1 : state.slice;
      c.uniforms.uSize.value = 1.0 * dpr;
    }
    if (c.points) c.points.visible = state.showPoints !== false;

    const showMesh = state.showHull !== false;
    const sliceActive = state.slice != null;
    const wantConvex = state.surfaceMode === "convex" || !c.meshNonConvex;
    if (c.meshNonConvex) {
      c.meshNonConvex.visible = showMesh && !wantConvex;
      c.meshNonConvex.material.opacity = sliceActive ? 0.12 : 0.94;
      c.meshNonConvex.material.depthWrite = !sliceActive;
      c.meshNonConvex.material.side = sliceActive ? THREE.DoubleSide : THREE.FrontSide;
    }
    if (c.meshConvex) {
      c.meshConvex.visible = showMesh && wantConvex;
      c.meshConvex.material.opacity = sliceActive ? 0.1 : 0.86;
      c.meshConvex.material.depthWrite = !sliceActive;
      c.meshConvex.material.side = sliceActive ? THREE.DoubleSide : THREE.FrontSide;
    }

    c.renderer.render(c.scene, c.camera);

    if (state.showPoints === false) return [];
    const v = new THREE.Vector3();
    return (data.lab_points || []).map((lab) => {
      const p = labPos(lab);
      v.set(p[0], p[1], p[2]).project(c.camera);
      return { sx: ((v.x + 1) / 2) * w, sy: ((1 - v.y) / 2) * h, lab };
    });
  },
  hitTest(screenPts, px, py, radius = 10) {
    let best = null;
    let bestD2 = radius * radius;
    for (const p of screenPts) {
      if (!p) continue;
      const d2 = (p.sx - px) ** 2 + (p.sy - py) ** 2;
      if (d2 <= bestD2) {
        bestD2 = d2;
        best = p;
      }
    }
    return best;
  },
  dispose() {
    disposeCtx();
  },
};

registerRenderer("three", gamutThree);
