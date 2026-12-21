# 色彩工坊（Color Workshop · v0.15.0）

[![CI](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml/badge.svg)](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab?logo=python&logoColor=white)](./requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](./app/main.py)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

> 面向**印刷色彩工程**的**跨媒介色貌映射、约束分色与小样本闭环飞轮平台**（FastAPI + 原生 ES Module + Three.js，零前端构建，GNU AGPL-3.0 许可）。
>
> 注：旧版印前 ERP/拼版/签样交付完整代码已永久封存于 Git 标签 `v0.13-prepress-archive`。

以真实生产链路为核心，直接贯通**输入设备（设计/软打样显示器、广色域 RGB、HDR PQ、输入 ICC）↔ 输出设备（四色 CMYK 印刷机 / 打样机 ICC + 纸张/油墨漂移）**，提供从纯浮点 ICC 评估、CIECAM16 / JzAzBz 跨媒介感知色域映射、TAC/GCR 同色异谱 K-流形分色，到 28–54 色块小样本三层生产校准飞轮与 `.cube` 3D LUT 导出的完整色彩工程闭环。

![色彩工坊 · 工厂生产软打样分屏对比与实时色貌探针](./docs/assets/01-factory-softproof.png)
*工厂生产工作域（ISO 3664 浅中性灰主题）：Display P3 原图 ↔ SWOP 胶印软打样分屏对比、3×3 真实像素取色准星、实时 CIECAM16 分光探针与底部机台校准 / 显示器门禁状态条。*

---

## 界面演示（工厂生产 × 色彩实验室双工作域）

工作台按角色拆分为**工厂生产（`#/factory/*`）**与**色彩实验室（`#/lab/*`）**双工作域，内置场景化术语字典、跨域共享测试图/目标色缓存，以及严格遵循 ISO 3664 无色偏规范的**浅灰 / 深灰双主题**。

![色彩实验室 · 2D CIE 色度图与 WebGL 3D 非凸 SMGBD 色域视口](./docs/assets/02-lab-gamut-2d3d.png)
*色彩实验室 · 色域与 ICC（ISO 3664 深中性灰主题）：左侧 1:1 闭合 CIE 1931 `xy` / 1976 `u'v'` 光谱马蹄色度图（支持聚焦缩放与 sRGB / Display P3 / Adobe RGB / Rec.2020 覆盖率对比），右侧 Three.js WebGL 正交 3D 非凸 SMGBD 色域网格（支持 `iso` / `a*b*` / `L*a*` / `L*b*` 视角预设、$L^*$ 切片与弹出浮窗）。*

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="./docs/assets/03-factory-separation.png"><img src="./docs/assets/03-factory-separation.png" alt="工厂生产 · TAC/GCR 分色与打样实测纠偏" width="100%"></a>
      <br><sub><strong>工厂生产 · 分色与专色</strong>：单色 TAC/GCR 约束配方求解、打样分光实测一键纠偏（ΔE 2.515 → 0.013）、历史配方追溯与 CxF3 专色批量核验。</sub>
    </td>
    <td width="50%" valign="top">
      <a href="./docs/assets/04-lab-diagnostics-flywheel.png"><img src="./docs/assets/04-lab-diagnostics-flywheel.png" alt="色彩实验室 · 1D 同色异谱 K-流形与 M3 三层飞轮诊断" width="100%"></a>
      <br><sub><strong>色彩实验室 · 黑版与校准诊断</strong>：交互式 1D 同色异谱 K-流形（含总墨量与漂移灵敏度 <code>ΔE₇₆/1%</code>），联动 M3 三层飞轮阶梯收敛图（含 P95 与 LOOCV 留一验证）及 4 通道 1:1 TVI 阶调传递曲线。</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="./docs/assets/05-lab-gma-2afc.png"><img src="./docs/assets/05-lab-gma-2afc.png" alt="色彩实验室 · 4-GMA 量化对照与 2AFC 真图双盲评测" width="100%"></a>
      <br><sub><strong>色彩实验室 · 映射算法对比</strong>：非凸 CAM16-UCS SMGBD 驱动 4 种感知 GMA 量化对照（最大色相偏移 <code>0°</code>），内置真图双盲 2AFC 视觉评测槽与 Bradley–Terry MLE 偏好排名。</sub>
    </td>
    <td width="50%" valign="top">
      <a href="./docs/assets/06-lab-spectral-spd.png"><img src="./docs/assets/06-lab-spectral-spd.png" alt="色彩实验室 · CIE 15:2018 标准光源 SPD 光谱对比" width="100%"></a>
      <br><sub><strong>色彩实验室 · 光源与显示器（深色主题）</strong>：CIE 15:2018 13 种标准照明体（含 9 种 LED）5nm 归一化 SPD 叠加对比、双样本同色异谱评估，以及显示器 RGB→XYZ 特征化与亮度漂移预测。</sub>
    </td>
  </tr>
</table>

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
| **M1 · 纯浮点色彩科学底座** | 纯 NumPy `float64` ICC 评估引擎（`mft1`/`mft2`/`mAB`/`mBA`/Matrix-TRC/Gray-TRC，广义 Kuhn 单纯形四面体/五胞体与多线性插值，打破 8-bit 地板）；零依赖二进制 ICC 19 条结构校验与 HDR（CICP/PQ/HLG）识别；Morovič 非凸 3D **SMGBD** 真实体积（24 面高密采样 + 球面凹坑修复）与 **CIE 1976 `u'v'`** 均匀色度覆盖率；原生 1nm CMF × 5nm SPD 公共网格梯形积分 + **CIE 15:2018 9 种标准 LED 照明体**；Sharma 2005 全 33 对 CIEDE2000 权威基准。 |
| **M2 · 跨媒介色貌、感知 GMA 与 DeviceLink** | **CIECAM16 / CAM16-UCS**（CIE 248:2022，含 ISO 3664 P1/P2 灯箱、GB/T 41466 软打样屏与实测显示器派生观察条件）、**JzAzBz**（Safdar 2017 + $C^1$ 高光滚降）与 Oklab；非凸 CAM16-UCS SMGBD 驱动 4 种感知 GMA（`hpmin_de` / `cusp` / `sgck` / `cam16_ucs`，最大色相偏移 `0.000°`）；**1D 同色异谱 K-流形**与 7 种 GCR + TAC 约束分色（附 `‖∂Lab/∂x‖_F` 漂移灵敏度 `ΔE₇₆/1%`）；ISO 17972-1 **CxF3** 专色色域核验；工业标准 **Adobe `.cube` 3D LUT（9³/17³/33³）** 导出与整图四面体软打样/CMYK 分色。 |
| **M3 · 小样本数据驱动闭环飞轮** | 五规则测量可靠性门禁（`verified` 才允许入模）；三层渐进校准：**L1 SCCA（ISO 15339）** → **L2 1D PCHIP 保单调 TVI** → **L3 4D Matérn-3/2 GPR / TPS 残差场**（解析 LOOCV 防过拟合门禁）；**Kriging Believer 主动采样**按后验方差推荐高信息量增补色块并导出 CGATS 目标单；显示器全色块 `RGB→XYZ` 校准、校色 `.cube` 导出与时间序列亮度漂移预测；**2AFC 真图双盲评测 + Bradley–Terry MLE** 场景 GMA 推荐。 |
| **M4 · 双工作域 ISO 3664 色彩工程工作台** | 明暗双主题中性灰外壳 + CMYK 四色套准十字标启动过渡屏：`44px` 双域天头（全局工艺/看样灯光联动）+ `36px` 域内中文二级任务栏 + `40px` 吸顶工具条 + 可拖拽调宽左右侧栏（`900–1439px` 右栏收为 `44px` 图标轨）+ `24px` 底部状态条（机台校准、显示器门禁、自诊断、上次运算耗时与浮窗托盘）；8 个任务视图分属**工厂生产**（软打样 / 分色与专色 / 机台校准 / 工艺库）与**色彩实验室**（色域与 ICC / 映射算法对比 / 黑版与校准诊断 / 光源与显示器），内置 3×3 真实像素取色、可调高 2D/3D 色域双视图与主区受限八向缩放浮窗。 |

---

## 离线消融与科学基准验证

在内置测试 ICC（`tests/fixtures/icc/testbed_cmyk.icc`）上构造含纸张偏黄（纸白 $\Delta b^* \approx +3.6$）、非线性 TVI 网点增大（C `+5.5%` / M `+6.5%` / Y `+3.5%` / K `+5.5%`）、二次叠印陷印误差与真实分光随机噪声（$\sigma = 0.20\ \mathrm{Lab}$）的仿真印刷机，并在 **1,000 个未见留出 CMYK 色块（TAC ≤ 300%）** 上运行 `python -m benchmarks.run_flywheel_ablation` 的实测收敛结果：

| 模型阶段 | 实测色块数 $N$ | 拟合耗时 | 均值 $\Delta E_{00}$ | P95 $\Delta E_{00}$ | 最大 $\Delta E_{00}$ | 相对纯 ICC 降幅 |
|---|---:|---:|---:|---:|---:|---:|
| Pure ICC（未校准基线） | 0 | 0.0 ms | `4.033` | `5.507` | `6.218` | — |
| 旧版全局常数偏置（Legacy EMA） | 28 | 2.0 ms | `1.780` | `3.001` | `4.526` | -55.9% |
| Layer 1：SCCA 纸白自适应 | 28 | 11.6 ms | `2.953` | `4.385` | `5.091` | -26.8% |
| Layer 1+2：SCCA + 1D PCHIP TVI | 28 | 41.8 ms | `1.099` | `2.245` | `2.876` | -72.8% |
| Layer 1+2+3：TPS 薄板样条残差 | 28 | 34.8 ms | `0.358` | `0.684` | `1.531` | -91.1% |
| **Layer 1+2+3：Matérn-3/2 GPR** | **28** | **36.5 ms** | **`0.208`** | **`0.392`** | **`0.786`** | **-94.8%** |
| **GPR + 主动采样（Active Sampling）** | **44** | **37.1 ms** | **`0.208`** | **`0.361`** | **`0.546`** | **最大误差再降 30.5%** |
| GPR + 随机增补（对照） | 44 | 39.0 ms | `0.233` | `0.441` | `0.885` | — |

> 仓内 `benchmarks/color_science_refs.py` 与 `tests/` 同时以单元测试锁定 **Sharma 2005 全 33 对 CIEDE2000**、**CIE 248:2022 CIECAM16**、**Safdar 2017 JzAzBz** 及配方精度基线回归门禁（共 **269 项**自动化测试）。

---

## 快速开始

### 1. 安装与启动

```bash
# 1. 安装依赖（8 项核心科学依赖，无前端构建链；Python 3.12+，实测兼容 3.14）
pip install -r requirements.txt

# （可选）以可编辑模式安装统一命令行入口 `color-workshop`
pip install --no-deps -e .

# 2. 环境与数据健康度自诊断
python -m app.cli doctor

# 3. 启动工作台（默认 http://127.0.0.1:2354）
# 方式 A：跨平台快启动器（优先固定端口，冲突自动回退空闲口并拉起独立应用窗口）
python scripts/launch.py
# Windows 用户也可直接双击仓库根目录的 `启动色彩工坊.bat`

# 方式 B：标准 Web 服务模式（适合服务器 / 容器 / 远程访问）
python -m app.main
```

### 2. 统一命令行入口（`color-workshop` / `python -m app.cli`）

| 命令 | 说明 |
|---|---|
| `color-workshop launch [--mode app\|browser\|none]` | 动态端口单实例复用快启动，自动拉起 Edge/Chrome 独立窗口 |
| `color-workshop serve [--host 127.0.0.1] [--port 2354]` | 以固定地址端口运行 FastAPI 服务（支持 `--reload`） |
| `color-workshop doctor [--json]` | 检查 Python、核心依赖、LittleCMS2、磁盘读写与数据完整性 |
| `color-workshop audit [--dry-run \| --apply]` | 扫描并修复孤儿配方/校准/ICC 文件（默认只读预览） |
| `color-workshop inspect-icc <file.icc> [--strict]` | 零依赖二进制 ICC 头部/Tag 解析、19 条结构校验与 HDR 探测 |
| `color-workshop backup <out.zip>` | 持跨进程维护锁生成带 SHA-256 清单的原子数据快照 |
| `color-workshop verify-backup <file.zip>` | 离线验真快照包字节完整性与 Zip Slip 路径安全 |

### 3. 环境变量配置

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `COLORFORGE_HOST` | `127.0.0.1` | 监听主机地址 |
| `COLORFORGE_PORT` | `2354` | 默认监听端口 |
| `COLORFORGE_DATA_DIR` | `./data`（源码目录） | 运行时工艺 ICC 与 JSON 数据目录（便于多环境/测试隔离） |
| `COLORFORGE_CORS_ORIGINS` | 空（同源） | 逗号分隔的额外允许跨域 Origin 列表 |
| `COLORFORGE_LOG_LEVEL` | `INFO` | 日志级别（`CRITICAL` / `ERROR` / `WARNING` / `INFO` / `DEBUG`） |

### 4. 运行测试与离线基准

```bash
# 全量单元测试与 API 集成测试（269 项）
python -m pytest -q

# 配方精度回归基线门禁
python -m pytest -m precision -v

# 运行 M3 1,000 色块小样本闭环飞轮离线消融基准
python -m benchmarks.run_flywheel_ablation

# 启动本地服务后的全链路 HTTP 端到端验证
python scripts/e2e_http.py
```

---

## 项目目录概览

```text
color-workshop/
├── app/
│   ├── main.py                  # FastAPI 应用入口、生命周期懒预热、安全/可观测中间件
│   ├── cli.py                   # `color-workshop` 统一工程 CLI（7 个运维子命令）
│   ├── launcher.py              # 跨进程单实例锁、动态端口快启动与独立应用窗口拉起
│   ├── config.py · version.py   # 集中式环境变量配置与单一版本号真理源
│   ├── algorithms/              # core.py · appearance.py (CIECAM16/JzAzBz/Oklab) · gma.py (SMGBD + 4-GMA) · _deps.py
│   ├── services/
│   │   ├── icc/                 # 零依赖二进制 ICC 解析/19 条校验/HDR + eval.py (纯 float64 单纯形评估器)
│   │   ├── flywheel.py          # M3 三层小样本闭环飞轮 (SCCA + 1D PCHIP TVI + 4D GPR/TPS) + 主动采样
│   │   ├── separation.py        # M2 1D 同色异谱 K-流形 + TAC/GCR 约束分色
│   │   ├── devicelink.py        # M2 输入↔输出 DeviceLink + 跨媒介软打样 + Adobe .cube 3D LUT
│   │   ├── displays.py          # 显示器档案 + M3 全色块 RGB→XYZ 校色 .cube + 时间序列漂移预测
│   │   ├── evaluations.py       # 主观评价 + M3 2AFC Bradley–Terry 偏好学习
│   │   └── ...                  # processes / recipe / spot / cxf / cgats / spectral / backup / integrity / doctor
│   └── routers/                 # color_engine · recipes · processes · displays · qc · spectral · files · icc · integrity
├── benchmarks/
│   ├── color_science_refs.py    # Sharma 2005 · CIE 15 · CIE 248:2022 CAM16 · Safdar 2017 JzAzBz 基准向量
│   └── run_flywheel_ablation.py # 1,000 色块离线消融收敛验证脚本
├── docs/
│   ├── README.md                # 现行文档与历史归档总索引
│   ├── 业务逻辑与架构说明.md      # 全链路业务逻辑、五大闭环、数据资产与生命周期治理规范
│   └── assets/                  # README 高清界面演示截图
├── scripts/                     # launch.py · audit_data.py · e2e_http.py
├── static/
│   ├── index.html               # 双工作域 ISO 3664 工作台外壳 + CMYK 四色套准启动屏
│   ├── css/app.css              # ISO 3664 明暗双主题设计系统与主区受限浮窗样式
│   └── js/
│       ├── main.js · router.js · state.js · terminology.js · workspace-cache.js
│       ├── charts.js · gamut-view.js · gamut-three.js · float-widget.js · inspector.js
│       └── views/
│           ├── factory/         # softproof.js · separation.js · calibration.js · processes.js
│           └── lab/             # gamut.js · gma.js · diagnostics.js · hardware.js
├── tests/                       # 269 项自动化测试（含 M1–M4 专项验证、布局契约与精度回归门禁）
└── 启动色彩工坊.bat               # Windows 一键双击快启动入口
```

---

## 相关文档

- [`docs/README.md`](./docs/README.md)：现行文档与历史归档导航索引
- [`docs/业务逻辑与架构说明.md`](./docs/业务逻辑与架构说明.md)：全链路物理模型优先级、五大业务闭环与数据治理规范
- [`CHANGELOG.md`](./CHANGELOG.md)：语义化版本更新日志

---

## 开源协议

Copyright (C) 2026 色彩工坊 (Color Workshop) 作者

本项目采用 **GNU Affero General Public License v3.0（GNU AGPL-3.0）** 开源许可发布，完整条款见 [`LICENSE`](./LICENSE)。若您修改本项目并通过网络向用户提供服务，须依据 AGPL-3.0 第 13 条向远端交互用户提供对应修改版本的完整源代码。

仓内随附的第三方资产保留其原始许可协议：
- `static/vendor/three/`：Three.js（MIT License，详见 [`static/vendor/three/LICENSE.txt`](./static/vendor/three/LICENSE.txt)）
- `tests/fixtures/icc/`：LittleCMS testbed 测试 ICC（MIT License，详见 [`tests/fixtures/icc/THIRD-PARTY-LICENSES.md`](./tests/fixtures/icc/THIRD-PARTY-LICENSES.md)）
