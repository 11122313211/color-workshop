# 色彩工坊（Color Workshop）

[![CI](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml/badge.svg)](https://github.com/11122313211/color-workshop/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab?logo=python&logoColor=white)](./requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)](./app/main.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](./LICENSE)

> 面向印前工程的**色彩数值优化与光谱证据闭环平台**（FastAPI + 原生 ES Module + Three.js，零前端构建，MIT 许可）。

以 CIEDE2000（$\Delta E_{00}$）为统一度量，以**工艺 ICC 数值优化 + 方法学测量门禁 + 不可变工艺护照**为主线，打通从目标色反查分色值、实测验证与误差补偿、印刷质量诊断与校准收敛，到印前预检、PDF/X-4 封装与签样放行的完整印前闭环。

---

## 核心闭环工作流

```mermaid
flowchart LR
    A["工艺建档<br/>ICC + 纸张/墨水 + 3D 色域"] --> B["目标 LAB 反查<br/>粗查表 + 插值精搜 → 分色值"]
    B --> C["打印与仪器测量<br/>CGATS.17 / Status-T"]
    C --> D{"五规则测量门禁<br/>verified / warning / rejected"}
    D -- "仅 verified 放行" --> E["实测补偿与印刷校准<br/>EMA 偏置 / 校正曲线 / 收敛判定"]
    D -- "warning / rejected 隔离" --> F["QC 诊断与复测指引<br/>GATF / TVI / R1-R8 规则"]
    E --> G["工艺护照 & 光谱风险<br/>不可变快照 + SHA-256 + 四光源 ΔE00"]
    G --> H["印前预检 · PDF/X-4 · 签样放行<br/>ICC & 护照指纹门禁"]
```

---

## 核心能力一览

| 业务域 | 核心功能 |
|---|---|
| **工艺库与 2D/3D 色域** | 以“打印机 + 纸张 + 墨水 + ICC”为一等实体；内置**零依赖二进制 ICC 深度解析**（v2 / v4 / v5-iccMAX、19 条结构校验、A2B/B2A LUT 精度探测与 **ICC.1:2022 HDR CICP / PQ / HLG / ADGC / HAGC** 能力识别与 OETF 对比曲线）、ICC 替换/下载、2D CIE 1931 色度图、WebGL 真 3D 色域体积（Qhull 包络 + $L^*$ 切片 + 回退链）、双工艺 2D xy 与 **3D Lab 半空间交精确体积/Jaccard 重合率**对比。 |
| **LAB → CMYK 配方反查** | 支持 CMYK / RGB / GRAY 通道泛化；17⁴ 粗查表 + 多线性插值精搜层（插值引导、真实 `lcms2` 正向变换定夺，打破 8-bit 平台期）；明确标注 `recipe_kind="device_values"`（分色设备值），支持批量 CSV 与 JSON/Markdown 配方单导出。 |
| **实测验证与补偿学习** | 回填分光光度计实测 Lab 后做模型误差补偿并重新反查；通过 `verified` 测量门禁的修正结果按 EMA（$\alpha=0.35$，通道截幅 $\pm 15\%$）沉淀为工艺级偏置，ICC 变更自动失效。 |
| **可信测量闭环与印刷 QC** | 解析 CGATS.17（光谱/Lab/XYZ/RGB 乱序容错）与 Status-T 密度 TSV；五条规则自动分级（复测一致性、纸白比对、Lab↔XYZ/光谱交叉校验、物理量程、梯尺 3σ MAD 离群）；仅消费 `verified` 计算 GATF 四指标、Murray–Davies TVI、反差率 $K$、叠印率 $T$、灰平衡与均匀性，输出 R1–R8 规则诊断、双会话 Δ 对比、A4 双点验证样张与主观评价检查单。 |
| **印刷校准与收敛追踪** | 生成 ISO 12647-7 风格编号校准版（28 色块 × 双点）；输出「工艺 ICC 预期 + ISO 12647-2 涂布纸固体参考」双基准差距报告、Lab 有效网点反演校正曲线（ISO 10128 变体）、逐通道墨量建议（幂等落库轮次并判定收敛趋势）与特性数据 CGATS 导出。 |
| **印前预检、拼版、专色与软打样** | 图像/PDF 深度预检（字体真嵌入、TrimBox/BleedBox 出血、内容流 CTM 有效 DPI、**矢量色彩空间/RGB 指令审计**、标准开本、缩略图与渲染验证防线）；PDF/X-4 结构封装；**纯矢量 N-up 拼版**（裁切线/套准标/CMYK 控墨条）；**ISO 17972-1 CxF3 / CSV 专色光谱色域核验**；软打样（线程隔离 LRU 变换缓存 + **Lab 往返色域越界热图**）与显示器校准门禁。 |
| **工艺护照、交付包与签样放行** | 版本化不可变工艺护照（聚合 ICC、补偿、校准、测量、配方与光谱覆盖，规范化 JSON SHA-256，支持 JSON / MD / **离线可打印 HTML** 导出）；四光源（D50 / D65 / A / CIE F11，2°）工程同色异谱风险评估；签样状态机与放行门禁，支持一键打包**签样门禁标准化制版交付包（ZIP + XJDF 语义清单 + CHECKSUMS.sha256）**与离线防篡改验真。 |
| **工程底座与数据灾备** | PEP 621 打包（`pyproject.toml`）与统一 `color-workshop` CLI；`JsonStore` **进程内 + 跨进程文件锁**原子持久化；请求追踪（`X-Request-ID`）与安全响应头；环境自诊断（`/api/doctor`）；归档优先生命周期、完整性审计与 Dry Run 修复、以及**原子数据快照备份与防篡改验真**。 |

---

## 技术栈与项目结构

- **后端**：Python 3.12+、FastAPI、Uvicorn、Pydantic v2、JSON 原子持久化（进程内路径锁 + 跨进程文件锁 + 读缓存 + `fsync` + 坏库自动隔离）
- **色彩与印前引擎**：`lcms2`（经 Pillow `ImageCms`）、`colour-science`、`coloraide`、`numpy`、`scipy`（Qhull / HalfspaceIntersection）、`pypdf`、`pypdfium2`
- **前端**：原生 ES Module + HTML5 Canvas + Three.js r187（本地 vendored，无 Node 构建链），亮/暗主题自适应、`@media print` 报告打印、移动端响应式布局与键盘无障碍支持

```text
color-workshop/
├── app/
│   ├── version.py                   # 单一版本与产品标识真理源（v0.13.0）
│   ├── config.py                    # 集中式 COLORFORGE_* 环境变量配置与校验
│   ├── cli.py                       # 统一工程 CLI（color-workshop serve/launch/doctor/audit/inspect-icc/backup/verify-*）
│   ├── main.py                      # FastAPI 入口、可观测性/安全头中间件、CORS 与静态挂载
│   ├── algorithms/core.py           # 色彩空间转换、批量 ΔE、色域体积与覆盖率
│   ├── ai/color_checker.py          # 色卡检测与闭环校正工具
│   ├── models/schemas.py            # 严格 Pydantic 模型（拒绝 NaN/Inf、边界校验）
│   ├── routers/
│   │   ├── _http.py                 # 流式体积限流、RFC 5987 下载头、缺失 ICC 409 工具
│   │   ├── processes.py             # 工艺库 CRUD / 归档 / 恢复 / 永久清理 / 色域与 3D Lab 对比
│   │   ├── recipes.py               # 配方预测 / 正查 / 实测验证 / 趋势与漂移监控
│   │   ├── qc.py                    # 测量导入 / QC 指标 / 对比趋势 / 评价 / 校准闭环
│   │   ├── files.py                 # 印前预检 / CxF3 专色核验 / 软打样越界掩图 / PDF/X-4 / N-up 拼版
│   │   ├── signoffs.py              # 签样状态机 / 放行门禁 / 交接清单 / 标准化交付包 ZIP 与验真
│   │   ├── displays.py              # 显示器校准档案 / 软打样门禁 / 屏幕测量
│   │   ├── passport.py              # 工艺护照生成 / 版本历史 / JSON·MD·HTML 导出
│   │   ├── spectral.py              # 多光源同色异谱风险与会话光谱比对
│   │   ├── icc.py                   # 零依赖 ICC 二进制深度体检、19 条校验与 HDR OETF 曲线
│   │   ├── integrity.py             # 数据完整性扫描、Dry Run 修复、原子备份与验真
│   │   └── main.py                  # 基础色彩计算、健康检查与 /api/doctor 环境自诊断
│   └── services/                    # 领域服务层（icc/ · filedb / doctor / backup / cxf / imposition /
│                                    #   delivery / recipe / cgats / measurement_qa / density / diagnosis /
│                                    #   calibration / pdfx / passport / spectral / lifecycle / integrity 等）
├── static/
│   ├── index.html                   # SPA 外壳（桌面侧边栏 + 窄屏底部导航与主题切换）
│   ├── css/app.css                  # 设计令牌、组件样式、暗色主题、@media print 与响应式适配
│   ├── vendor/three/                # Three.js r187 本地依赖（MIT，含完整性校验记录）
│   └── js/                          # 路由、API 客户端、Canvas/WebGL 色域、ICC/HDR 体检组件与各业务视图
├── .github/workflows/ci.yml         # GitHub Actions 双平台 CI（Ubuntu + Windows · Python 3.12）
├── scripts/                         # 快启动器（launch.py）、完整性审计 CLI、数据清理、HTTP E2E 与截图脚本
├── tests/                           # 326 项自动化测试（含 MIT 测试 ICC 与精度基线）
├── docs/                            # 架构设计与版本演进文档
├── pyproject.toml                   # PEP 621 打包配置与 color-workshop 命令行入口
├── CHANGELOG.md                     # Keep a Changelog 版本变更记录
├── pytest.ini                       # Pytest 测试配置与标记（precision / slow / api）
├── requirements.txt
├── .editorconfig                    # 跨平台编码、缩进与换行符规范
├── .gitattributes                   # 跨平台文本换行符（含 .bat CRLF）与二进制资产声明
├── 启动色彩工坊.bat                  # Windows 一键双击快启动入口
└── LICENSE
```

---

## 快速开始

### 1. 环境准备与启动

```bash
# 克隆仓库并进入项目目录
git clone https://github.com/11122313211/color-workshop.git
cd color-workshop

# 安装 Python 依赖并注册统一 CLI（推荐 Python 3.12+）
pip install -r requirements.txt
pip install --no-deps -e .

# 方式一：日常快启动（推荐，自动申请空闲端口并打开独立应用窗口，避免 2354 端口冲突）
# Windows 可直接双击根目录的 启动色彩工坊.bat，或命令行运行：
color-workshop launch
# 或无需安装直接运行：python scripts/launch.py

# 方式二：固定端口服务模式（默认 2354，适合接口调试、E2E 与外部系统联动）
color-workshop serve --host 127.0.0.1 --port 2354
# 或：python -m app.main

# 常用工程运维 CLI
color-workshop doctor              # 环境、LittleCMS2、磁盘与数据完整性自诊断
color-workshop audit --dry-run     # 数据完整性只读审计
color-workshop inspect-icc a.icc   # 零依赖二进制 ICC 19 条校验与 HDR 探测
color-workshop backup snap.zip     # 运行时数据目录原子快照备份
color-workshop verify-package pkg.zip  # 离线核验签样交付包防篡改 SHA-256
```

启动后访问：
- **方式一（日常快启动）**：服务就绪后自动拉起独立应用窗口，并在终端输出本次动态分配的访问地址与 `/docs` 接口文档地址
- **方式二（固定端口模式）**：**Web 应用** `http://127.0.0.1:2354/` · **交互式 API 文档（Swagger UI）** `http://127.0.0.1:2354/docs`

### 2. 可选环境变量

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `COLORFORGE_HOST` | `127.0.0.1` | `python -m app.main` 与 `scripts/launch.py` 的默认监听地址 |
| `COLORFORGE_PORT` | `2354` | `python -m app.main` 启动时的默认监听端口 |
| `COLORFORGE_DATA_DIR` | `./data` | 运行时 JSON 与 ICC 存储目录（用于多环境/测试隔离） |
| `COLORFORGE_CORS_ORIGINS` | 本地 `localhost`/`127.0.0.1` | 逗号分隔的允许跨域来源列表 |
| `COLORFORGE_LOG_LEVEL` | `INFO` | 服务端日志级别（`CRITICAL`/`ERROR`/`WARNING`/`INFO`/`DEBUG`） |
| `COLORFORGE_E2E_BASE_URL` | `http://127.0.0.1:2354` | HTTP E2E 脚本指向的目标服务地址 |

---

## 测试与 CI

项目内置 326 项跨平台自动化测试（包含 MIT 许可测试 ICC、API 集成测试与精度基线回归门禁，配置见 [pytest.ini](pytest.ini) / [pyproject.toml](pyproject.toml)），并通过 GitHub Actions（[.github/workflows/ci.yml](.github/workflows/ci.yml)）在每次推送或拉取请求至 `main` 分支时自动在 **Ubuntu + Windows 双平台矩阵**执行包安装、CLI 自检、`pytest -q` 与精度基线门禁。

```bash
# 全量自动化测试（326 项，内置 MIT 测试 ICC，跨平台可直接运行）
python -m pytest -q

# 仅运行精度基线回归门禁（算法重构或依赖升级前后推荐）
python -m pytest -m precision -q

# 数据完整性审计（默认只读 Dry Run，不写盘）
python scripts/audit_data.py --dry-run

# 应用完整性修复（删除孤儿派生记录、解绑测量/评价、标记孤儿签样、隔离未引用 ICC）
python scripts/audit_data.py --apply

# HTTP 端到端验证（需先启动服务）
python scripts/e2e_http.py
```

---

## 核心 API 速查

| 模块 | 主要端点 |
|---|---|
| **工艺与生命周期** | `GET/POST /api/processes`、`GET/PATCH/DELETE /api/processes/{id}`、`GET/PUT /api/processes/{id}/icc`、`GET /api/processes/{id}/icc/inspect`、`GET /api/processes/{id}/gamut`、`GET /api/processes/{id}/gamut/compare`、`POST /api/processes/{id}/archive\|restore`、`DELETE /api/processes/{id}/permanent?confirm={id}`、`GET /api/processes/{id}/dependencies` |
| **ICC 体检与 HDR** | `POST /api/icc/inspect`（零依赖二进制头/Tag/LUT/19 条校验/HDR CICP·ADGC·HAGC）、`POST /api/icc/validate`、`GET /api/icc/hdr/curves`（PQ ST 2084 / HLG BT.2100 / sRGB / γ2.2 对比曲线） |
| **配方预测与监控** | `POST /api/recipes/predict`、`POST /api/recipes/verify`、`POST /api/recipes/forward`、`GET /api/recipes`、`GET /api/recipes/stats`、`GET /api/recipes/{rid}/export?format=json\|md` |
| **测量、QC 与校准** | `POST/GET/DELETE /api/qc/measurements`、`POST /api/qc/measurements/import`、`GET /api/qc/ink-quality`、`GET /api/qc/compare`、`GET /api/qc/trend`、`POST /api/qc/testform`、`GET/POST/DELETE /api/qc/evaluations`、`POST /api/qc/calibration/form`、`GET /api/qc/calibration`、`POST /api/qc/calibration/apply`、`GET /api/qc/calibration/history` |
| **印前与软打样** | `POST /api/files/preflight`（图像/PDF 矢量色彩审计、工艺护照门禁与 PrintGuard 消费）、`POST /api/files/preflight/printguard`、`POST /api/files/spot-check`、`POST /api/files/spot-check/cxf`（ISO 17972 CxF3 / CSV 专色光谱色域核验）、`POST /api/files/convert`（含软打样越界掩图）、`POST /api/files/pdfx`、`POST /api/files/impose`（纯矢量 N-up 拼版）、`GET/POST /api/displays`、`GET /api/displays/active-status` |
| **护照、光谱与签样** | `GET/POST /api/processes/{pid}/passport`、`GET /api/processes/{pid}/passport/versions`、`GET /api/processes/{pid}/passport/{v}/export?format=json\|md\|html`、`POST /api/spectral/metamerism`、`POST /api/spectral/compare`、`GET/POST /api/signoffs`、`POST /api/signoffs/{id}/submit\|approve\|reject\|withdraw\|lock`、`GET /api/signoffs/gate`、`GET /api/signoffs/release-manifest`、`GET /api/signoffs/release-package`、`POST /api/signoffs/release-package/verify` |
| **运维、灾备与基础工具** | `GET /api/doctor`、`GET /api/integrity/report`、`POST /api/integrity/repair`、`GET /api/integrity/backup`、`POST /api/integrity/backup/verify`、`POST /api/convert`、`POST /api/delta-e/lab`、`GET /api/visualization/gamut`、`GET /api/health` |

---

## 算法口径、安全边界与数据合规

- **诚实预测口径**：正向变换基于 `lcms2` CMM，所有返回的 `predicted_lab` 与 $\Delta E_{00}$ 均为真实变换结果；插值精搜层仅做候选引导，须经真实正向评估严格更优才接受；色域外目标如实返回最优可印分色值并标注超差，不伪造收敛。
- **测量与光谱边界**：
  - 光谱积分覆盖 `380–730 nm` 网格，四光源（D50 / D65 / A / CIE F11，2°）独立积分不强行重采样；风险分级（$\le 1.0$ 低 / $\le 2.0$ 中 / $> 2.0$ 高）明确为**工程同色异谱风险筛查指标，不等同 CIE 15 特殊同色异谱指数 MI**。
  - 所有色彩转换端点对无 ICC 语义的通用 `"cmyk"` 返回 `422`，CMYK 转换统一经工艺 ICC 执行。
- **印前结构预检与渲染验证边界**：结构预检（OutputIntent / XMP / 页面盒 / 字体嵌入）不证明页面存在可见内容；PDF 预检与 PDF/X-4 封装后经 `pypdfium2` 按 72 DPI（可配置，超 20 页采用首 2 + 尾 2 + 中间均匀抽样）光栅化统计非白像素占比（RGB 任一通道 `< 250`）：单页 `< 0.1%` 报警 `blank_page_suspect`（`warning`，保留产物不静默通过），封装前后相对偏差 `> 5%` 报警 `ink_drift_suspect`（`rejected`，保留产物并在签样门禁拦截）；本防线仅做墨量级内容核验（不做像素级视觉 diff），**不等同亦不替代** Acrobat Preflight / callas pdfToolbox / PitStop 等商业 PDF/X 合规认证。
- **并发与安全防护**：
  - 存储层支持进程内跨实例路径锁、读缓存、`allow_nan=False` 严格 JSON 写入及原子替换；单机轻量部署适用，多 Worker 生产部署建议替换为外置锁或数据库事务。
  - 全部上传接口施加流式体大小上限与后台线程卸载，文件下载统一使用 RFC 5987 编码头，前端模板全量转义防 XSS 并支持路由切换自动中止在途请求。
- **数据合规声明**：本仓库不包含任何真实业务生产数据或个人隐私信息；所有内置测试资产均为开源许可测试 profile（见 [THIRD-PARTY-LICENSES.md](tests/fixtures/icc/THIRD-PARTY-LICENSES.md)）或代码生成的合成样本；运行时 `data/` 目录已被 `.gitignore` 排除。

---

## 与配套项目的定位边界

在包装与印刷印前工具矩阵中，三个核心仓库按 **「定标准 → 做装配 → 做审稿」** 分工协作，通过 ICC 档案、CGATS.17 实测文件与不可变工艺护照松耦合衔接：

| 项目 | 一句话定位 | 核心能力与专属壁垒 |
|---|---|---|
| **color-workshop**（本仓库） | **色彩工程与工艺中枢**（持久化 · 管设备与标准） | 工艺 ICC 生命周期库、零依赖二进制体检与 iccMAX/HDR（CICP·PQ·HLG）、LAB→CMYK 数值配方反查与 EMA 补偿、真 3D 色域体积对比、五规则测量 QC、ISO 12647-7/10128 多轮校准收敛、四光源光谱同色异谱、PDF/X-4 封装、工艺护照与签样放行门禁 |
| **[PackStudio](https://github.com/11122313211/PackStudio)** | **单件包装印前装配台**（无状态 · 4 依赖轻量出片） | 18 类参数化刀版、14 项机械校验、3D 折叠、图稿拖放落位与轻量化单次 ICC 体检/软打样/CMYK 转档、五格式矢量刀版与高清展平图交付 |
| **[printguard-pro](https://github.com/11122313211/printguard-pro)** | **纯前端审稿打样与 AI 桥接台**（零构建 · 即开即用） | DXF 任意刀模逆向折叠、Adobe Illustrator CEP 联动、FOGRA39 像素级软打样、CIP3 墨区/损耗估算，并通过桥接模块消费本仓库的工艺护照与专色色域门禁 |

---

## 版本演进

完整变更明细请查阅 [CHANGELOG.md](CHANGELOG.md)。

- **V0.13（当前版）**：工程化全栈升级——PEP 621 `pyproject.toml` 与统一 `color-workshop` CLI、单一版本源与集中配置、跨平台跨进程文件锁、可观测性/安全响应头、环境自诊断 `/api/doctor`、原子数据备份与离线验真；印前闭环补齐 ISO 17972-1 CxF3/CSV 专色光谱核验、3D Lab 精确半空间交色域重合、软打样越界热图、PDF 矢量 RGB 审计、纯矢量 N-up 拼版、离线可打印 HTML 护照与签样门禁标准化交付包（ZIP + XJDF 清单 + SHA-256 验真），CI 升级为 Ubuntu + Windows 双平台矩阵。
- **V0.12**：零依赖 ICC 二进制深度解析（v2/v4/v5-iccMAX）、19 条结构校验与 ICC.1:2022 HDR（CICP / PQ / HLG）能力；动态端口快启动器与 Windows 一键入口；PrintGuard 预检报告消费与专色色域联动、PDF 渲染内容核验与墨量漂移签样门禁；全项目并发/算法/安全/前端审计优化与 CI 体系。
- **V0.11**：归档优先生命周期、完整性扫描与 Dry Run 修复、护照历史与签样引用、无障碍增强。
- **V0.10**：版本化不可变工艺护照、`device_values` 配方语义、四光源光谱同色异谱风险评估与签样护照门禁。
- **V0.9**：PDF 深度预检（字体嵌入/出血/有效 DPI/开本）、PDF/X-4 结构封装、签样状态机与显示器软打样门禁。
- **V0.7 – V0.8**：ISO 12647-7 风格编号校准版、双基准校准报告、Lab 有效网点反演校正曲线与多轮收敛追踪。
- **V0.5 – V0.6**：CGATS.17 / Status-T 解析、五规则测量可靠性闭环、GATF 油墨指标与 TVI、R1–R8 规则诊断、主观评价检查单。
- **V0.1 – V0.4**：工艺库、LAB→CMYK 反查引擎与插值精搜、EMA 补偿模型、Three.js 真 3D 色域体积与 ΔE 监控趋势。

---

## 开源许可

本项目采用 [MIT License](LICENSE) 开源。第三方资产许可单独注明：
- 测试 ICC 资产：[tests/fixtures/icc/THIRD-PARTY-LICENSES.md](tests/fixtures/icc/THIRD-PARTY-LICENSES.md)
- 本地内嵌 Three.js r187：`static/vendor/three/`（MIT 许可，含 SHA-512 校验记录）
