# 色彩工坊（Color Workshop · v0.15.0）

[![CI](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml/badge.svg)](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab?logo=python&logoColor=white)](./requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)](./app/main.py)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

> 面向**印刷色彩工程**的**跨媒介色貌映射、约束分色与小样本闭环飞轮平台**（FastAPI + 原生 ES Module + Three.js，零前端构建，GNU AGPL-3.0 许可）。
>
> 注：旧版印前 ERP/拼版/签样交付完整代码已永久封存于 Git 标签 `v0.13-prepress-archive`。

以真实生产链路为核心，直接贯通**输入设备（设计/软打样显示器、广色域 RGB、HDR PQ、输入 ICC）↔ 输出设备（四色 CMYK 印刷机 / 打样机 ICC + 纸张/油墨漂移）**，提供从纯浮点 ICC 评估、CIECAM16 / JzAzBz 跨媒介感知色域映射、TAC/GCR 同色异谱 K-流形分色，到 28–54 色块小样本三层生产校准飞轮与 `.cube` 3D LUT 导出的完整色彩工程闭环。

---

## 核心闭环架构

```mermaid
flowchart LR
    A["输入设备 / 源稿<br/>sRGB · P3 · HDR PQ · 显示器测量"] --> B["跨媒介色貌与 GMA<br/>CIECAM16 / CAM16-UCS / JzAzBz<br/>非凸 SMGBD (HPMINDE/CUSP/SGCK/CAM16)"]
    B --> C["印刷分色与输出<br/>TAC/GCR 1D K-流形 · DeviceLink<br/>Adobe .cube 3D LUT · CMYK TIFF"]
    C --> D["现场印刷与分光实测<br/>28–54 色块 CGATS.17 控制条<br/>五规则测量可靠门禁"]
    D --> E["M3 三层生产闭环飞轮<br/>L1 SCCA 纸白 · L2 1D TVI · L3 4D GPR/TPS"]
    E -->|"实时更新前向模型 v1→v2→v3"| B
    E -->|"Kriging Believer 主动采样 (+12/16 块)"| D
```

---

## 核心能力（M1–M4）

| 模块 | 核心色彩工程能力 |
|---|---|
| **M1 · 纯浮点色彩科学底座** | 纯 NumPy `float64` ICC 评估引擎（`mft1`/`mft2`/`mAB`/`mBA`/Matrix-TRC/Gray-TRC，广义 Kuhn 单纯形四面体/五胞体与多线性插值，打破 8-bit 地板）；Morovič 非凸 3D **SMGBD** 真实体积与 **CIE 1976 `u'v'`** 均匀色度覆盖率；原生 1nm CMF × 5nm SPD 公共网格梯形积分 + **CIE 15:2018 9 种标准 LED 照明体**；Sharma 2005 全 33 对 CIEDE2000 权威基准。 |
| **M2 · 跨媒介色貌、感知 GMA 与 DeviceLink** | **CIECAM16 / CAM16-UCS**（CIE 248:2022，含 ISO 3664 P1/P2 灯箱、GB/T 41466 软打样屏与实测显示器派生观察条件）、**JzAzBz**（Safdar 2017 + C¹ 高光滚降）与 Oklab；非凸 CAM16-UCS SMGBD 驱动 4 种感知 GMA（`hpmin_de` / `cusp` / `sgck` / `cam16_ucs`，最大色相偏移 `0.000°`）；**1D 同色异谱 K-流形**与 7 种 GCR + TAC 约束分色（附 `‖∂Lab/∂x‖_F` 漂移灵敏度）；工业标准 **Adobe `.cube` 3D LUT（9³/17³/33³）** 导出与整图四面体软打样/分色。 |
| **M3 · 小样本数据驱动闭环飞轮** | 三层渐进校准：**L1 SCCA（ISO 15339）** → **L2 1D PCHIP 保单调 TVI** → **L3 4D Matérn-3/2 GPR / TPS 残差场**（解析 LOOCV 防过拟合门禁），28 色块离线消融将 1,000 未见色块均值 ΔE00 从 `4.033` 降至 **`0.208`（-94.8%）**；**Kriging Believer 主动采样**推荐高不确定度增补色块并导出 CGATS 目标单；显示器全色块 `RGB→XYZ` 校准、校色 `.cube` 导出与时间序列亮度漂移预测；**2AFC 主观盲评 + Bradley–Terry MLE** 场景 GMA 推荐。 |
| **M4 · 四面板色彩工程工作台** | ISO 3664 中性灰工作台：`48px` 普通流天头（全局工艺/观色条件联动与窄屏溢出菜单）+ `40px` 吸顶工作区工具条 + 可拖拽调宽左右侧栏（`1024–1439px` 右栏收为 `44px` 图标轨）+ `24px` 底部状态条（飞轮状态、显示器门禁、自诊断、上次运算耗时与浮窗托盘）；4 大工作区（**输入↔输出映射** 含 3×3 真实像素取色与分屏拖拽 / **分色与 K-流形** 双模式 / **飞轮与校准闭环** / **设备与光谱实验室**）；**3D 非凸色域视口**与**CIECAM16 色貌探针**默认停靠零遮挡，支持弹出为主区受限、可八向缩放、边缘吸附、最小化至托盘且持久化记忆的浮窗。 |

---

## 快速开始

```bash
# 1. 安装依赖（8 项核心科学依赖，无 PDF/节点构建链）
pip install -r requirements.txt

# 2. 环境自诊断
python -m app.cli doctor

# 3. 启动服务（默认 http://127.0.0.1:2354）
python -m app.main
# 或使用跨平台快启动器（自动择口并拉起浏览器窗口）
python scripts/launch.py
```

### 运行测试与离线消融基准

```bash
# 全量单元测试与 API 集成测试
python -m pytest -q

# 配方精度回归基线门禁
python -m pytest -m precision -v

# 运行 M3 1,000 色块小样本闭环飞轮离线消融基准
python -m benchmarks.run_flywheel_ablation
```

---

## 项目目录概览

```text
color-workshop/
├── app/
│   ├── algorithms/          # core.py · appearance.py (CIECAM16/JzAzBz/Oklab) · gma.py (SMGBD + 4 GMA)
│   ├── services/
│   │   ├── icc/             # 零依赖二进制 ICC 解析/校验/HDR + eval.py (纯 float64 单纯形评估器)
│   │   ├── flywheel.py      # M3 三层小样本闭环飞轮 (SCCA + 1D TVI + 4D GPR/TPS) + 主动采样
│   │   ├── separation.py    # M2 1D 同色异谱 K-流形 + TAC/GCR 约束分色
│   │   ├── devicelink.py    # M2 输入↔输出 DeviceLink + 跨媒介软打样 + Adobe .cube 3D LUT
│   │   ├── displays.py      # 显示器档案 + M3 全色块 RGB→XYZ 校色 .cube + 时间序列漂移预测
│   │   ├── evaluations.py   # 主观评价 + M3 2AFC Bradley–Terry 偏好学习
│   │   └── ...              # processes / recipe / spot / cxf / cgats / spectral / calibration / doctor
│   └── routers/             # color_engine.py · recipes.py · processes.py · displays.py · qc.py · spectral.py · files.py · icc.py
├── benchmarks/
│   ├── color_science_refs.py      # Sharma 2005 · CIE 15 · CIE 248:2022 CAM16 · Safdar 2017 JzAzBz 基准向量
│   └── run_flywheel_ablation.py   # 1,000 色块离线消融收敛验证脚本
├── docs/                    # 业务逻辑与架构说明、v0.15 规划/记录与历史文档归档（见 docs/README.md）
├── static/
│   ├── index.html           # v0.15 工作台外壳（天头/工具条/三栏/图标轨/底部状态条）
│   ├── css/app.css          # ISO 3664 中性灰设计系统与主区受限浮窗样式
│   └── js/                  # state.js · float-widget.js · inspector.js · charts.js · views/{bridge,separation,flywheel,lab}.js
└── tests/                   # 255+ 自动化测试（含 M1/M2/M3/M4 专项验证、v0.15 布局契约与精度基线）
```

---

## 开源协议

Copyright (C) 2026 色彩工坊 (Color Workshop) 作者

本项目采用 **GNU Affero General Public License v3.0（GNU AGPL-3.0）** 开源许可发布，完整条款见 [`LICENSE`](./LICENSE)。若您修改本项目并通过网络向用户提供服务，须依据 AGPL-3.0 第 13 条向远端交互用户提供对应修改版本的完整源代码。

仓内随附的第三方资产保留其原始许可协议：
- `static/vendor/three/`：Three.js（MIT License，详见 [`static/vendor/three/LICENSE.txt`](./static/vendor/three/LICENSE.txt)）
- `tests/fixtures/icc/`：LittleCMS testbed 测试 ICC（MIT License，详见 [`tests/fixtures/icc/THIRD-PARTY-LICENSES.md`](./tests/fixtures/icc/THIRD-PARTY-LICENSES.md)）
