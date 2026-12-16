# 更新日志（Changelog）

本项目所有重要变更均记录于此文件。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 规范，并遵循语义化版本约定。

## [Unreleased]

### 变更（Changed）
- 开源协议由 MIT 变更为 **GNU AGPL-3.0**（详见 [`LICENSE`](./LICENSE)），同步更新 `pyproject.toml`（PEP 639 `AGPL-3.0-only`）与 `README.md`。

---

## [0.15.0] - 2026-12-13

> UI 布局与交互重构版：保持 ISO 3664 中性灰无色偏视觉体系，重整四工作区信息归属、主区工具条、底部状态条、可调宽侧栏、主区受限浮窗管理器与画布真实像素取色。

### 新增（Added）
- **外壳与状态条（P1）**：天头瘦身为 `48px` 普通流，采用短名导航 + 渐进溢出策略（`≥1200` 图标+短名、`1024–1199` 仅图标、`<1024` 观色收进「上下文 ▾」弹出菜单、`<768` 切换底部 Tab 栏）；主区新增 `40px` 吸顶工作区工具条 `#wb-toolbar`；新增 `24px` 底部状态条 `#wb-statusbar` 统一承载飞轮状态、显示器门禁（悬停/点击弹出详情）、环境自诊断、上次运算耗时与浮窗托盘 `#wb-float-tray`；左右侧栏支持拖拽调宽（`220–400px` / `260–420px`，双击复位，`localStorage` 记忆）与 `1024–1439px` 右侧 `44px` 图标轨 + 覆盖抽屉遮罩。
- **主区受限浮窗管理器（P2）**：重写 `static/js/float-widget.js`，将弹出浮窗活动范围严格夹紧在 `#wb-stage` 主区矩形内（通过 `ResizeObserver` 随侧栏开合/拖宽自动重夹紧）；支持多浮窗不重叠错位弹出、点击动态置顶（`z-index: 45–47`）、八向缩放（四边+四角）、`12px` 边缘吸附、双击标题栏最大化铺满主区、最小化到状态条托盘、停靠占位条（`.dock-placeholder` + `.has-popped`）、`localStorage` 位置/尺寸/模式持久化、键盘方向键移动/缩放与 `Esc` 停靠，并在 `<768px` 禁用弹出。
- **右检查器去重与选中项详情通道（P3）**：移除右栏重复的「当前工艺上下文」「软打样显示器门禁」卡片；为实时色貌探针新增迷你 HUD 模式（浮窗 `<280×240` 自动切为单行色块 + Lab + J/C/h）；`state.js` 新增 `selection` 主题与 `setSelection`/`clearSelection`，右栏 `#inspector-detail` 承接各工作区选中项详情并支持「送入探针」；`components.js` 新增 `popover`、`segmented` 并将 `disclosure` 扩展为支持 `localStorage` 记忆的手风琴分组。
- **四工作区框架迁移与真实取色（P4）**：
  - **输入↔输出映射（`bridge.js`）**：视图切换/缩放/下载/`.cube` 导出迁至工具条，左栏改为手风琴 + 底部固定主操作；分屏分割线支持画布上直接拖拽与键盘调节，支持滚轮光标居中缩放与空格/中键平移；后端 `/api/engine/appearance` 新增 `lab_d50` 字段，前端新增 `updateProbeRgb` 与离屏 `ImageData` 3×3 均值真实像素采样及十字准星。
  - **分色与 K-流形（`separation.js`）**：拆分为工具条 Tab 切换的「单色求解 / 专色批量核验」双模式（同步 URL 与浏览器后退）；K-流形置顶整行并支持底边拖拽调高；专色核验表支持排序与「只看不可达」筛选；选中 K 点/专色同步更新右栏详情。
  - **飞轮与校准闭环（`flywheel.js`）**：L1/L2/L3 徽标与样张/「更多 ▾ → 重置飞轮（二次确认）」迁至工具条；未激活飞轮时主区展示「三步引导」卡；收敛图/TVI 图支持拖拽调高；选中版本或推荐色块联动右栏详情与探针。
  - **设备与光谱实验室（`lab.js`）**：4 个子台 Tab 迁至工具条（保留 `?tab=` 直达）；3D 视口弹出后 `.lab-gamut-grid.has-popped` 让 2D 色度图自动铺满整行；工艺行操作精简为「设为当前 + ⋯ 菜单」；2AFC 采用并排等高 A/B 对比槽与居中投票条。
- **测试与工程同步（P5）**：新增 `tests/test_v15_layout_static.py` 布局契约测试与 `test_appearance_returns_lab_d50_for_rgb_and_passthrough` 单测；Toast 改为顶部主区居中（不压右栏）；更新 `scripts/e2e_http.py` 对齐 v0.15 全链路并补齐 `@media print` 隐藏规则。

### 修复（Fixed）
- 修复映射画布点击仅写入写死 `[62.0, 22.0, 20.0]` 的探针缺陷，改为真实像素 3×3 邻域均值采样。
- 修复探针与 3D 视口最小化胶囊在右下角重叠、弹出后 3D 原位留半屏空洞及窄屏抽屉切回宽屏残留遮罩的问题。

---

## [0.14.0] - 2026-12-13

> 战略重构版：旧版印前 ERP/拼版/签样交付已归档至 `v0.13-prepress-archive`，主线全面聚焦**印刷色彩工程（输入设备 ↔ 输出设备直连映射、现代色貌与小样本闭环飞轮）**。

### 新增（Added）
- **M1 · 纯浮点 ICC 科学底座与非凸色域**：新增纯 NumPy `float64` ICC 评估引擎 `app/services/icc/eval.py`（支持 `mft1`/`mft2`/`mAB`/`mBA`/Matrix-TRC/Gray-TRC 及 Kuhn 单纯形/多线性插值）；升级 3D 色域为 Morovič 非凸 SMGBD 网格体积 + **CIE 1976 `u'v'`**；升级光谱积分为原生 1nm CMF × 5nm SPD 公共网格梯形积分并扩充 **CIE 15:2018 9 种标准 LED 照明体**；新增 `benchmarks/color_science_refs.py`（Sharma 2005 全部 33 对 CIEDE2000 权威基准）。
- **M2 · 现代色貌、感知 GMA、TAC/GCR 分色与 `.cube` DeviceLink**：新增 `app/algorithms/appearance.py`（CIE 248:2022 CIECAM16/CAM16-UCS、Safdar 2017 JzAzBz + HDR 高光滚降、Oklab）；新增 `app/algorithms/gma.py`（非凸 CAM16-UCS SMGBD 驱动 `hpmin_de`/`cusp`/`sgck`/`cam16_ucs` 四种感知 GMA）；新增 `app/services/separation.py`（1D 同色异谱 K-流形、雅可比漂移灵敏度与 7 种 GCR + TAC 约束分色）；新增 `app/services/devicelink.py` 与 `/api/engine/*`（跨媒介软打样、DeviceLink 3D LUT 与工业标准 Adobe `.cube` 1.0 导出/解析）。
- **M3 · 生产数据驱动小样本闭环飞轮**：新增 `app/services/flywheel.py`（SCCA ISO 15339 + 1D PCHIP 保单调 TVI + 4D Matérn-3/2 GPR/TPS 残差场，含解析 LOOCV 防过拟合门禁与 Kriging Believer 主动采样）并全链路接入配方、K-流形、DeviceLink 与软打样；升级 `app/services/displays.py` 支持多色块 `RGB→XYZ` 建模、校色 `.cube` 3D LUT 导出与时间序列亮度漂移预测；升级 `app/services/evaluations.py` 新增 2AFC 主观盲评与 Bradley–Terry 场景 GMA 偏好学习；新增 `benchmarks/run_flywheel_ablation.py` 1,000 色块离线消融验证。
- **M4 · 四面板色彩工程工作台重构**：重构前端为 ISO 3664 中性灰四工作区（输入↔输出映射 / 分色与 K-流形 / 飞轮与校准闭环 / 设备与光谱实验室），新增全局上下文天头、零依赖 Canvas 工程图表（K-流形、飞轮收敛、TVI、CIE `xy`/`u'v'`、CIE 15:2018 SPD）与默认停靠/可弹出拖拽缩放最小化的 3D 色域视口及 CIECAM16 色貌探针；新增 `GET /api/spectral/conditions`。

### 修复（Fixed）
- 修复 `app/services/cgats.py` 中 `lab_from_xyz` 历史 2× `b*` 系数缺陷（`100` → CIE 15 标准 `200`）。
- 修复 `app/services/recipe.py` 中 `device_bias` 仅作用于初值而被精搜抵消的根因缺陷。
- 修复 `app/services/icc/tags.py` 中 v4 `mAB`/`mBA` CLUT 精度字节偏移对齐 ICC.1:2022 Clause 10.10（`+16`）。

### 移除（Removed）
- 裁剪非色彩工程核心的印前 ERP/PDF-X/拼版/签样/交付包/护照模块（`pypdf`/`pypdfium2` 依赖已移除，原版完整留存于 `v0.13-prepress-archive` 标签）与旧版冗余前端视图。

---

## [0.13.0] - 2026-12-12

### 新增（Added）
- **工程化打包、统一 CLI 与运行时自诊断**：新增 PEP 621 `pyproject.toml` 与统一命令行入口 `color-workshop`（`app/cli.py`，支持 `serve` / `launch` / `doctor` / `audit` / `inspect-icc` / `backup` / `verify-backup` / `verify-package`）；抽离单一版本源 `app/version.py` 与集中配置 `app/config.py`；新增环境自诊断引擎 `app/services/doctor.py` 与 `GET /api/doctor`（核查 Python、核心/可选依赖、LittleCMS2、数据目录读写与磁盘空间、数据完整性摘要及可选外部印前 CLI 探测，零 AGPL 源码耦合）。
- **跨进程文件锁、可观测性与数据灾备**：`JsonStore` 写路径升级为「进程内路径锁 + 跨平台跨进程文件锁（Windows `msvcrt.locking` / POSIX `fcntl.flock`，带线程重入防护）」，消除 Web 服务与 CLI 并发写踩踏；FastAPI 层新增 `X-Request-ID`、`X-Process-Time-Ms`、安全响应头与结构化 500 兜底；新增原子数据快照备份与防篡改验真 `app/services/backup.py`（`GET /api/integrity/backup`、`POST /api/integrity/backup/verify`，含 Zip Slip 路径穿越防护）。
- **ISO 17972-1 CxF3 / CSV 专色光谱引擎（P1-2）**：新增零第三方 XML 依赖的 `app/services/cxf.py`（防 XXE/DOCTYPE 注入，支持 CxF3 `ColorCIELab` / `ReflectanceSpectrum` / `ColorCMYK` / `ColorRGB` 与 CSV/TSV），接入 `check_spot_colors` 与 `POST /api/files/spot-check/cxf`——含光谱的专色自动积分 D50 Lab 并计算 D50/D65/A/CIE F11 四光源偏移。
- **3D Lab 精确半空间交色域重合与软打样越界掩图**：`compare_gamuts` 新增基于 `HalfspaceIntersection` + 切比雪夫内点（`scipy.optimize.linprog`）的精确 3D Lab 交集/并集体积与 Jaccard 重合率（单位立方体解析解 `0.125` 锁定）；`convert_image` 新增线程局部有界 LRU 变换缓存及真实 Lab 往返色差越界诊断（占比、均值/P95/最大 ΔE 与品红高亮越界掩图 `mask_b64`）。
- **PDF 矢量色彩空间审计与纯矢量 N-up 拼版（P1-1）**：`_pdf_preflight` 扩展内容流矢量色彩操作符扫描（检出无位图纯矢量 `DeviceRGB` 及 `ExtGState` 透明度）；新增 `app/services/imposition.py` 与 `POST /api/files/impose`，基于 `pypdf` 坐标变换实现纯矢量 2/4/6/8/9/12/16 拼及单页多拼，自动绘制 CMYK 套准黑裁切线、套准十字标与 CMYK 控墨条，并联动 `verify_pdf_render` 验证非空白大版。
- **离线可打印 HTML 护照与签样门禁标准化交付包（P2-1）**：`PassportStore.to_html` 与 `GET /api/processes/{pid}/passport/{version}/export?format=html` 输出自包含离线打印报告；新增 `app/services/delivery.py`、`GET /api/signoffs/release-package` 与 `POST /api/signoffs/release-package/verify`（严格受签样/ICC/护照/归档/渲染门禁保护，打包 XJDF 语义对齐 `manifest.json`、`CHECKSUMS.sha256`、`package_content_sha256`、ICC、护照、配方与校准数据，支持离线防篡改验真）。
- **前端工程能力与跨平台 CI 升级**：新增全站 `@media print` 打印排版样式；工艺库接入 HTML 护照、交付包 ZIP 下载与 3D Lab 重合率；印前转换接入矢量色彩展示、软打样越界热图切换与纯矢量 N-up 拼版；工具箱新增「专色 CxF 核验」与「系统诊断 · 验真」面板；GitHub Actions 升级为 Ubuntu + Windows 双平台矩阵，覆盖包安装、CLI 自检、全量测试与精度基线门禁。

---

## [0.12.0] - 2026-12-11

### 新增（Added）
- **零依赖 ICC 二进制深度解析与 HDR（CICP / PQ / HLG）能力**：新增纯标准库 ICC 解析与校验包 `app/services/icc/`（支持 128B 头部解析、v2/v4/v5-iccMAX 版本族识别、Tag 表防御式解码、A2B/B2A LUT 精度探测、19 条结构校验规则含 Monochrome `GRAY/kTRC` 规范、ICC.1:2022 CICP/ADGC/HAGC 检测与纯 NumPy ST 2084 PQ / BT.2100 HLG 传输特性曲线）；增强 `ProcessStore.parse_meta` 元数据，新增 `GET /api/processes/{pid}/icc/inspect`、`POST /api/icc/inspect`、`POST /api/icc/validate` 与 `GET /api/icc/hdr/curves` 接口；前端新增工艺详情「深度体检 / HDR」弹窗与工具箱「ICC 体检 · HDR」标签页（含 log-x 坐标 OETF 对比曲线）。
- **动态端口快启动器与跨平台规范**：新增 `scripts/launch.py`（`port=0` 套接字先绑后传防端口冲突、`data/.runtime.json` 单实例复用与服务身份校验、通配地址回环映射、Edge/Chrome `--app=` 独立窗口拉起及默认浏览器回退）、根目录 `启动色彩工坊.bat`、单元测试 `tests/test_launch.py` 及 `.gitattributes` 换行符规范，并在 `README.md` 补充与 `PackStudio` / `printguard-pro` 的定位边界说明。
- **仓库工程化与 CI 维护**：新增 GitHub Actions 自动化测试工作流（`.github/workflows/ci.yml`，Ubuntu + Python 3.12）、`.editorconfig` 统一编码与缩进规范、`CHANGELOG.md` 及 README 实时 CI/技术栈徽章。
- **跨项目印前联动（`dcaeb29`）**：打通 PrintGuard 机读预检报告消费接口（`POST /api/files/preflight/printguard`）、工艺护照 ICC 指纹门禁与专色色域 $\Delta E_{00}$ 核验（`POST /api/files/spot-check`）。
- **PDF 渲染内容核验与签样门禁（`cc3e6e2`）**：基于 `pypdfium2` 72 DPI 光栅化新增空白页告警（`blank_page_suspect`）及 PDF/X-4 封装墨量漂移门禁（`ink_drift_suspect`）。
- **模块启动入口（`9a36700`）**：新增 `python -m app.main` 启动方式，并将默认服务端口统一调整为 `2354`（支持 `COLORFORGE_HOST` / `COLORFORGE_PORT` 配置）。

### 变更（Changed）
- **全项目审计与性能优化（`609c456`）**：加固存储层跨实例路径锁与原子持久化、向量化色彩核心算法并消除警告、完善 ICC 纸白校验/复测 QA/校准幂等与漂移公式、补齐路由流控与 N+1 查询优化，并修正前端 Display-P3 OETF 与内存泄漏。
- **隐私脱敏与文档重构（`136ca0c`）**：全仓库隐私脱敏检查并重写 `README.md`。

### 修复（Fixed）
- **工艺色域采样与凸包修复（`3dfb8b7`）**：修复工艺色域采样越界与凸包错位问题，并开放多参考色域与渲染意图切换。

---

## [0.11.0] - 2026-11-23

### 新增（Added）
- **归档优先生命周期（`2bba635`）**：工艺删除改为归档优先（只读可恢复，写操作统一返回 `409 PROCESS_ARCHIVED`）；显式永久清理支持派生数据删除、测量/评价解绑保留及签样孤儿标记。
- **数据完整性审计与修复**：新增完整性扫描与 Dry Run 预览/修复能力（API 端点、前端界面与 `scripts/audit_data.py` CLI）。
- **护照历史与签样引用**：保留版本化工艺护照历史快照并建立与签样记录的可追溯引用。
- **前端无障碍增强**：补充键盘焦点管理、语义化标签与窄屏响应式交互优化。

---

## [0.10.0] - 2026-11-23

### 新增（Added）
- **工艺护照与光谱证据闭环（`536f83e`）**：引入版本化不可变工艺护照（规范化 JSON SHA-256 指纹与 `valid/incomplete/stale/invalid` 状态机）、明确 `recipe_kind="device_values"` 分色语义、新增四光源（D50 / D65 / A / CIE F11，2°）工程同色异谱风险评估与签样护照门禁。

---

## [0.9.0] - 2026-11-18

### 新增（Added）
- **印前 P0 闭环（`1578b74`）**：新增 PDF 深度预检（字体真嵌入、TrimBox/BleedBox 出血、CTM 有效 DPI、标准开本）、PDF/X-4 结构封装（OutputIntent + XMP + 页面盒）、签样状态机与放行门禁，以及显示器校准档案与软打样可信门禁。

---

## [0.7.0] - 2026-11-15

### 新增（Added）
- **印刷校准闭环（`24b85a0`，含 V0.7–V0.8 能力）**：新增 ISO 12647-7 风格编号校准样张生成、双基准（工艺 ICC 预期 + ISO 12647-2 涂布纸固体参考）差距报告、Lab 有效网点反演校正曲线（ISO 10128 变体）、逐通道墨量修正建议与多轮收敛追踪。

---

## [0.6.0] - 2026-11-15

### 新增（Added）
- **印刷 QC 闭环后半环（`915b796`）**：补全 GATF 油墨指标与 Murray–Davies TVI / 反差率 $K$ / 叠印率 $T$、R1–R8 规则诊断引擎、双会话对比与趋势分析、主观评价检查单。

### 修复（Fixed）
- 修复网格容器内 `.card` 与 `stat-grid` 首卡上边距对齐偏差（`41a85ec`、`da25d36`）。

---

## [0.5.0] - 2026-11-15

### 新增（Added）
- **可信测量管线与五规则门禁（`9a8e8e4` – `b64fee8`）**：支持 CGATS.17 与 Status-T 密度 TSV 解析、五规则测量可靠性分级（`verified` / `warning` / `rejected`）、仅消费 `verified` 的密度与油墨质量面板、A4 双点验证样张生成器、$\Delta E$ 分量分解及补偿模型 `verified` 门禁。

### 修复（Fixed）
- 修复 `rejected` 复测隔离逻辑与工艺卡片指标行高对齐（`ef4aa84`、`b64fee8`）。

---

## [0.4.0] - 2026-11-15

### 新增（Added）
- **配方反查与 3D 色域升级（`6225c2a` – `3d197b0`）**：引入多线性插值精搜层（打破 8-bit 平台期）、工艺级 EMA 补偿模型沉淀与重置、本地 vendored Three.js r187 真 3D 色域体积（Qhull 凸包 + $L^*$ 切片 + WebGL 回退链）、$\Delta E$ 监控面板与多工艺色域对比，以及基于 `pypdf` / `pypdfium2` 的 PDF 预检与缩略图。

### 修复（Fixed）
- 修复 V0.3 遗留凸包索引错位问题（`3b63848`）。

---

## [0.3.0] - 2026-11-15

### 新增（Added）
- **工程底座与测试体系（`f9c8550` – `6a6077c`）**：建立工艺库与 ICC 视觉交互基建、去平台化测试体系（内置 MIT 测试 ICC 与精度基线回归门禁）、API 层集成测试，并补充 MIT 开源许可证。
