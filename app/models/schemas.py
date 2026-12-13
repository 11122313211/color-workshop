"""Pydantic 数据模型：定义各模块的请求/响应结构。"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel as _PydanticBaseModel, ConfigDict, Field


class BaseModel(_PydanticBaseModel):
    """全局严格模型基类：禁止非标准 JSON 浮点 NaN/Infinity 进入请求与响应。"""

    model_config = ConfigDict(allow_inf_nan=False)


# Base64 请求体最大字符数（约对应 45MB 原始文件）
MAX_B64_CHARS = 60_000_000


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------

class RenderingIntent(str, Enum):
    perceptual = "perceptual"
    saturation = "saturation"
    relative_colorimetric = "relative_colorimetric"
    absolute_colorimetric = "absolute_colorimetric"


class DeltaEMethod(str, Enum):
    cie1976 = "cie1976"
    cie1994 = "cie1994"
    cie2000 = "cie2000"
    cmc = "cmc"


# ---------------------------------------------------------------------------
# 色彩转换与 ΔE 检测
# ---------------------------------------------------------------------------

class ConvertRequest(BaseModel):
    rgb: tuple[float, float, float]
    from_space: str
    to_space: str
    intent: RenderingIntent = RenderingIntent.relative_colorimetric


class ConvertResponse(BaseModel):
    result: list[float]
    from_space: str
    to_space: str


class DeltaERequest(BaseModel):
    rgb1: tuple[float, float, float]
    rgb2: tuple[float, float, float]
    space: str = "srgb"
    method: DeltaEMethod = DeltaEMethod.cie2000


class DeltaEResponse(BaseModel):
    delta_e: float
    method: str
    lab1: list[float]
    lab2: list[float]
    passed: bool
    tolerance: float = 2.0


class LabDeltaERequest(BaseModel):
    lab1: tuple[float, float, float] = Field(..., description="CIELAB [L, a, b]")
    lab2: tuple[float, float, float] = Field(..., description="CIELAB [L, a, b]")
    method: DeltaEMethod = DeltaEMethod.cie2000
    tolerance: float = Field(2.0, gt=0.0, le=100.0)


# ---------------------------------------------------------------------------
# 色域可视化
# ---------------------------------------------------------------------------

class GamutVisualizationResponse(BaseModel):
    spaces: list[str]
    volumes: dict[str, float]
    coverages: dict[str, float]
    cie_spectrum: list[dict] = Field(..., description="CIE 1931 光谱轨迹点（wavelength/x/y/u_prime/v_prime/hex）")
    gamut_polygons: dict[str, list[list[float]]]


class SpectrumLocusResponse(BaseModel):
    locus: list[dict]
    purple_line: list[list[float]]
    purple_line_uv: list[list[float]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 工艺库（v0.2 印前配方工作流）
# ---------------------------------------------------------------------------

class ProcessOut(BaseModel):
    id: str
    name: str
    paper: str = ""
    ink: str = ""
    notes: str = ""
    measurement_condition: str = ""
    icc_size: int = 0
    icc_original_name: str = ""
    icc_meta: dict = {}
    created_at: str = ""
    archived_at: Optional[str] = None
    archive_reason: Optional[str] = None
    archived_by: Optional[str] = None
    is_archived: bool = False


class ProcessArchiveRequest(BaseModel):
    """归档工艺请求体。"""

    reason: str = Field("manual_archive", max_length=120)
    actor: str = Field("", max_length=80)


class RecipeTarget(BaseModel):
    label: str = ""
    lab: tuple[float, float, float] = Field(..., description="目标 CIELAB [L, a, b]")


class RecipePredictRequest(BaseModel):
    process_id: str
    targets: list[RecipeTarget] = Field(..., max_length=50, description="目标色列表（单次最多 50 个）")
    tolerance: float = Field(2.0, gt=0.0, le=100.0)
    method: DeltaEMethod = DeltaEMethod.cie2000
    max_rounds: int = Field(6, ge=1, le=20)
    #: M2 印刷分色约束（仅 CMYK 工艺生效；缺省保持无约束反查）
    tac_limit: Optional[float] = Field(None, ge=0.0, le=400.0, description="总墨量上限 TAC%（如 300/260/240）")
    gcr_strategy: Optional[str] = Field(
        None,
        description="GCR 策略：none / light / medium / heavy / max_k / min_sensitivity / custom",
    )
    k_target: Optional[float] = Field(None, ge=0.0, le=100.0, description="custom 策略下的目标黑版 K%")
    k_max: float = Field(100.0, ge=0.0, le=100.0, description="最大黑版上限 K_max%")


class KManifoldRequest(BaseModel):
    process_id: str
    lab: tuple[float, float, float] = Field(..., description="目标 CIELAB [L, a, b]")
    n_steps: int = Field(21, ge=5, le=51, description="K 轴扫描点数")
    tolerance: float = Field(2.0, gt=0.0, le=50.0)
    tac_limit: float = Field(300.0, ge=0.0, le=400.0)
    k_max: float = Field(100.0, ge=0.0, le=100.0)
    method: DeltaEMethod = DeltaEMethod.cie2000


class RecipeResult(BaseModel):
    label: str = ""
    target_lab: list[float]
    predicted_lab: list[float]
    recipe: dict[str, float] = Field(..., description="配方：通道名 -> 百分比")
    #: V0.10：这里的 recipe 明确为设备分色值，不是基础油墨调墨配方
    recipe_kind: str = "device_values"
    recipe_meta: dict = Field(
        default_factory=lambda: {
            "unit": "percent",
            "basis": "device_channels",
            "note": "分色值（设备值），不是基础油墨调墨配方",
        },
        description="配方语义：单位/基准/说明",
    )
    #: V0.10：本次预测落库后的记录 id（用于导出配方单）
    recipe_id: str = ""
    delta_e: float
    method: str
    tolerance: float
    converged: bool
    iterations: list[float]
    predictions: int
    lut_points: int
    refine_predictions: int = 0
    compensation: dict | None = Field(None, description="{n, applied} 工艺补偿模型应用状态")
    flywheel: dict | None = Field(None, description="M3 生产校准飞轮应用状态 {applied, version, n_patches}")
    constraints: dict | None = Field(None, description="M2 TAC/GCR 分色约束与灵敏度摘要")


class RecipePredictResponse(BaseModel):
    process_id: str
    process_name: str
    device_space: str
    results: list[RecipeResult]
    total_predictions: int
    elapsed_ms: int


class RecipeVerifyRequest(BaseModel):
    recipe_id: str
    measured_lab: tuple[float, float, float]
    #: 关联测量会话（V0.5 补偿门禁）：提供时仅当会话含 verified 记录才沉淀补偿
    measurement_session_id: str = ""


class RecipeVerifyResponse(BaseModel):
    recipe_id: str
    delta_e_measured: float
    delta_e_model_error: float
    delta_e_corrected: float
    corrected_recipe: dict[str, float]
    corrected_predicted_lab: list[float]
    improved: bool
    verification: dict
    #: V0.5：ΔE 分量分解（dL/da/db/dC/dh/dE76，实测−预测）
    components: Optional[dict] = None
    #: V0.5：补偿门禁结果 {applied, n, skipped_reason}
    compensation_status: Optional[dict] = None


class PreflightRequest(BaseModel):
    image_b64: Optional[str] = Field(None, max_length=MAX_B64_CHARS)
    filename: str = ""


class PreflightIssue(BaseModel):
    level: str = Field(..., description="info / warn / error")
    message: str


class PreflightReport(BaseModel):
    filename: str = ""
    format: Optional[str] = None
    mode: str = ""
    size: list[int] = []
    dpi: Optional[float] = None
    has_embedded_icc: bool = False
    embedded_icc: dict = {}
    dominant_colors: list[str] = []
    issues: list[PreflightIssue] = []
    status: str = "pass"


class SpotCheckRequest(BaseModel):
    process_id: str
    spots: list = Field(default_factory=list, max_length=64, description="专色名或 {name, lab?, cmyk?, rgb?, hex?, spectral?} 列表")
    tolerance: float = Field(2.0, gt=0.0, le=20.0, description="色域内判定 ΔE00 容差（默认 2.0）")


class SpotCheckResponse(BaseModel):
    process_id: str
    process_name: str = ""
    device_space: str = ""
    icc_sha256: str = ""
    flywheel_applied: bool = False
    tolerance: float = 2.0
    verdict: str = "verified"
    summary: dict = {}
    items: list[dict] = []
    note: str = ""


class FileConvertRequest(BaseModel):
    image_b64: str = Field(..., max_length=MAX_B64_CHARS)
    process_id: str
    intent: str = "relative_colorimetric"
    display_id: str = ""


class FileConvertResponse(BaseModel):
    preview_b64: str
    file_b64: str
    file_format: str
    output_mode: str
    source_profile: str = ""
    softproof: dict = {}
    gamut_warning: dict = {}


# V0.9 P0-4 · 显示器档案与软打样门禁
class DisplayTargets(BaseModel):
    white_point: str = "D50"
    luminance_cd_m2: float = 120.0
    contrast_ratio: float = 1000.0
    gamut_coverage: dict = {}


class DisplayCalibrationRequest(BaseModel):
    calibrated_at: str = ""
    valid_months: int = 6
    calibrator: str = ""
    software: str = ""
    luminance_cd_m2: Optional[float] = None
    black_luminance_cd_m2: Optional[float] = None
    contrast_ratio: Optional[float] = None
    white_point: str = "D50"
    gamut_coverage: dict = {}
    profile_name: str = ""
    profile_sha256: str = ""
    notes: str = ""


class DisplayCreateRequest(BaseModel):
    name: str
    model: str = ""
    serial: str = ""
    notes: str = ""
    is_active: bool = True
    targets: DisplayTargets = Field(default_factory=DisplayTargets)
    calibration: Optional[DisplayCalibrationRequest] = None


class DisplayUpdateRequest(BaseModel):
    name: Optional[str] = None
    model: Optional[str] = None
    serial: Optional[str] = None
    notes: Optional[str] = None
    is_active: Optional[bool] = None
    targets: Optional[dict] = None


# ---------------------------------------------------------------------------
# 光谱同色异谱
# ---------------------------------------------------------------------------

class SpectralMetamerismRequest(BaseModel):
    spectral_a: dict[str, float] = Field(..., description="样本 A：波长(nm) -> 反射率")
    spectral_b: dict[str, float] = Field(..., description="样本 B：波长(nm) -> 反射率")
    label_a: str = ""
    label_b: str = ""
    conditions: list[str] = Field(
        default_factory=lambda: ["D50", "D65", "A", "FL11"],
        description="D50/D65/A/FL11（CIE F11），均为 2° 观察者",
    )


class SpectralConditionOut(BaseModel):
    condition: str
    label: str
    illuminant: str
    observer: str = "2"
    lab_a: list[float]
    lab_b: list[float]
    delta_e: float
    risk: str


class SpectralMetamerismResponse(BaseModel):
    label_a: str = ""
    label_b: str = ""
    conditions: list[SpectralConditionOut]
    max_delta_e: float
    worst_condition: str
    risk: str
    risk_label: str
    warnings: list[str] = []
    disclaimer: str = "工程同色异谱风险指标，不等同 CIE 15 特殊同色异谱指数 MI"


class SpectralCompareRequest(BaseModel):
    session_a: str
    session_b: str
    top_n: int = Field(12, ge=1, le=50)


class SpectralCompareResponse(BaseModel):
    session_a: dict
    session_b: dict
    matched: int
    top: list[dict]
    max_delta_e: Optional[float] = None
    worst_condition: str = ""
    risk: str = "none"
    risk_label: str = "无可比光谱"
    warnings: list[str] = []
    disclaimer: str = "工程同色异谱风险指标，不等同 CIE 15 特殊同色异谱指数 MI"


# ---------------------------------------------------------------------------
# V0.11 归档依赖 / 完整性审计与修复
# ---------------------------------------------------------------------------

class DependencyBlocker(BaseModel):
    code: str
    message: str


class DependencyReport(BaseModel):
    process_id: str
    name: str = ""
    archived: bool = False
    archived_at: str = ""
    archive_reason: str = ""
    archived_by: str = ""
    counts: dict = {}
    blockers: list[DependencyBlocker] = []
    can_permanent_delete: bool = False


class IntegrityRepairRequest(BaseModel):
    """默认 dry_run；actions 为空表示全部修复动作。"""

    dry_run: bool = True
    actions: list = Field(default_factory=list)


class IntegrityReport(BaseModel):
    generated_at: str = ""
    summary: dict = {}
    details: dict = {}
    actions: list[dict] = []


class IntegrityRepairResult(IntegrityReport):
    dry_run: bool = True
    applied: bool = False
    planned: dict = {}
    counts: dict = {}
    after: Optional[dict] = None
