"""主观评价检查单（V0.6 · M4，GB/T 34053 方法论）。

评价体系：标准观测环境（D65 光源、无杂光）下多名评价人**独立**按统一 5 级
尺度打分（1 非常差 … 5 非常好），统计各指标算术平均与标准差——标准差反映
评价人打分一致性，离散过大提示评价尺度失稳（需重新统一打分规则）。

三套模板（书刊 / 纸包装 / 塑料包装）按材质评价要点差异化：
- 书刊以阅读性为核心：文字清晰度、阶调层次、装订牢固
- 纸包装侧重成型加工：裁切、粘合、盒体规整
- 塑料包装侧重热封与附着：封边、拉伸变形、墨层附着

数据落盘 ``data/evaluations.json``（复用 JsonStore 原子写）。
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime

from .filedb import JsonStore
from .processes import get_data_dir

#: 5 级打分制说明（GB/T 34053 精神）
SCORE_SCALE = {"1": "非常差", "2": "较差", "3": "一般", "4": "较好", "5": "非常好"}

#: 打分一致性预警：单项指标标准差超过该值提示评价人分歧
SCORE_STD_WARN = 0.8

#: 检查单模板：维度 → 指标列表（通用行业指标组，非特定产品指标）
TEMPLATES: dict[str, dict] = {
    "book": {
        "name": "书刊",
        "groups": [
            {"group": "色彩", "items": ["颜色无明显偏色", "色彩还原准确", "色彩过渡自然"]},
            {"group": "阶调", "items": ["明暗部细节完整", "阶调过渡平顺"]},
            {"group": "清晰度", "items": ["文字清晰不发虚", "图案边缘顺滑", "网点还原干净"]},
            {"group": "墨色", "items": ["墨色均匀无深浅差异", "墨层洁净无脏点"]},
            {"group": "装订", "items": ["书页平整无皱褶", "装订牢固无散页"]},
        ],
    },
    "paper_pack": {
        "name": "纸包装",
        "groups": [
            {"group": "色彩", "items": ["颜色无明显偏色", "色彩鲜艳饱满", "色彩过渡自然"]},
            {"group": "阶调", "items": ["明暗部细节完整", "阶调过渡平顺"]},
            {"group": "清晰度", "items": ["图案边缘顺滑无毛刺", "小字细线清晰不发虚"]},
            {"group": "墨色", "items": ["墨色均匀无深浅差异", "墨层洁净无脏点晕染"]},
            {"group": "成型", "items": ["裁切整齐无毛边", "套印精准无错位", "粘合牢固无开胶", "盒体规整无歪斜"]},
        ],
    },
    "plastic_pack": {
        "name": "塑料包装",
        "groups": [
            {"group": "色彩", "items": ["颜色无明显偏色", "色彩鲜艳饱满", "色彩过渡自然"]},
            {"group": "阶调", "items": ["明暗部细节完整", "阶调过渡平顺"]},
            {"group": "清晰度", "items": ["图案边缘顺滑无毛刺", "小字细线清晰不发虚"]},
            {"group": "墨色", "items": ["墨色均匀无深浅差异", "墨层洁净无脏点晕染", "墨层附着无脱落"]},
            {"group": "成型", "items": ["封边整齐无锯齿漏封", "套印对齐无拉伸变形", "袋体牢固无脱层", "袋身平整无歪斜"]},
        ],
    },
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def template_items(template: str) -> list[str]:
    """模板的扁平指标列表。"""
    doc = TEMPLATES.get(template)
    if doc is None:
        raise ValueError(f"未知评价模板: {template}")
    return [item for g in doc["groups"] for item in g["items"]]


def validate_scores(template: str, scores: dict) -> dict[str, int]:
    """校验打分：指标必须属于模板，分值必须为 1-5 整数。非法则抛 ValueError。"""
    items = template_items(template)
    if not scores:
        raise ValueError("打分不能为空")
    out: dict[str, int] = {}
    for key, val in scores.items():
        if key not in items:
            raise ValueError(f"指标不在模板中: {key}")
        if isinstance(val, bool):
            raise ValueError(f"分值必须为 1-5 整数: {key}")
        if isinstance(val, int):
            v = val
        elif isinstance(val, float):
            if not math.isfinite(val) or not val.is_integer():
                raise ValueError(f"分值必须为 1-5 整数: {key}")
            v = int(val)
        elif isinstance(val, str) and val.strip().lstrip("+-").isdigit():
            v = int(val.strip())
        else:
            raise ValueError(f"分值必须为 1-5 整数: {key}")
        if not 1 <= v <= 5:
            raise ValueError(f"分值超出 1-5: {key}={v}")
        out[key] = v
    return out


def evaluation_stats(evaluation: dict) -> dict:
    """统计：每指标 mean/std（样本标准差，≥2 条时）、综合分、一致性预警。"""
    template = evaluation.get("template", "book")
    try:
        items = template_items(template)
    except ValueError:
        items = []
    entries = evaluation.get("entries") or []
    rows = []
    warn_items = []
    raw_means = []
    for item in items:
        vals = [float(e["scores"][item]) for e in entries
                if item in (e.get("scores") or {})]
        n = len(vals)
        raw_mean = sum(vals) / n if n else None
        mean = round(raw_mean, 2) if raw_mean is not None else None
        std = round(math.sqrt(sum((v - raw_mean) ** 2 for v in vals) / (n - 1)), 3) if (n >= 2 and raw_mean is not None) else None
        if std is not None and std > SCORE_STD_WARN:
            warn_items.append(item)
        if raw_mean is not None:
            raw_means.append(raw_mean)
        rows.append({"item": item, "n": n, "mean": mean, "std": std})
    return {
        "rows": rows,
        "entries": len(entries),
        "overall": round(sum(raw_means) / len(raw_means), 2) if raw_means else None,
        "consistency_warn": warn_items,
    }


class EvaluationStore:
    """主观评价存储（data/evaluations.json）。"""

    def __init__(self, path=None) -> None:
        self._store = JsonStore(path if path is not None else (lambda: get_data_dir() / "evaluations.json"))

    def create_evaluation(self, template: str, title: str = "",
                          process_id: str = "") -> dict:
        if template not in TEMPLATES:
            raise ValueError(f"未知评价模板: {template}")
        eid = _new_id("ev")
        doc = {
            "id": eid,
            "template": template,
            "template_name": TEMPLATES[template]["name"],
            "title": title.strip() or f"{TEMPLATES[template]['name']}主观评价",
            "process_id": process_id,
            "created_at": _now(),
            "entries": [],
        }
        self._store.put(eid, doc)
        return doc

    def get(self, eid: str) -> dict | None:
        return self._store.get(eid)

    def list_evaluations(self) -> list[dict]:
        docs = list(self._store.all().values())
        docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
        return docs

    def add_entry(self, eid: str, evaluator: str, scores: dict) -> dict:
        name = evaluator.strip()
        if not name:
            raise ValueError("评价人姓名不能为空")

        def _mutate(doc):
            if doc is None:
                raise KeyError("评价不存在")
            clean = validate_scores(doc.get("template", ""), scores)
            doc = dict(doc)
            entry = {
                "id": _new_id("ent"),
                "evaluator": name,
                "scores": {k: int(v) for k, v in clean.items()},
                "submitted_at": _now(),
            }
            doc["entries"] = list(doc.get("entries") or []) + [entry]
            return doc

        return self._store.mutate_key(eid, _mutate)

    def delete_evaluation(self, eid: str) -> bool:
        return self._store.delete(eid)


# ---------------------------------------------------------------------------
# M3 · 2AFC 主观盲评两两对比与 Bradley–Terry 偏好学习（场景自适应 GMA 推荐）
# ---------------------------------------------------------------------------

SCENE_TYPES: tuple[str, ...] = ("general", "portrait", "packaging", "landscape", "graphic")
SCENE_LABELS: dict[str, str] = {
    "general": "通用综合",
    "portrait": "人像与肤色",
    "packaging": "包装与专色品牌",
    "landscape": "风光与高饱和自然色",
    "graphic": "矢量图表与商业海报",
}


def fit_bradley_terry(
    trials: list[dict],
    *,
    candidates: tuple[str, ...] = ("hpmin_de", "cusp", "sgck", "cam16_ucs"),
    prior: float = 0.25,
    max_iters: int = 200,
    tol: float = 1e-8,
) -> dict:
    """用正则化 MM 迭代法（Hunter 2004）拟合 2AFC 两两对比数据的 Bradley–Terry 偏好模型。

    模型：``P(i ≻ j) = π_i / (π_i + π_j) = σ(s_i - s_j)``，其中 ``s_i = ln(π_i)`` 居中归一化。
    引入弱对称伪计数先验 ``prior=0.25`` 保证稀疏小样本下解唯一有限，同时由 Fisher 信息矩阵
    近似计算各算法偏好得分的 95% 置信区间与胜率矩阵。
    """
    import numpy as np

    # 汇总实际参与的候选方法（保持 candidates 顺序）
    seen = list(candidates)
    for t in trials:
        for key in ("method_a", "method_b"):
            m = str(t.get(key) or "").strip()
            if m and m not in seen:
                seen.append(m)
    k = len(seen)
    idx = {m: i for i, m in enumerate(seen)}

    wins = np.zeros((k, k), dtype=np.float64)
    total_trials = 0
    for t in trials:
        ma = str(t.get("method_a") or "").strip()
        mb = str(t.get("method_b") or "").strip()
        w = str(t.get("winner") or "").strip().lower()
        if ma not in idx or mb not in idx or ma == mb:
            continue
        ia, ib = idx[ma], idx[mb]
        if w == "a":
            wins[ia, ib] += 1.0
            total_trials += 1
        elif w == "b":
            wins[ib, ia] += 1.0
            total_trials += 1
        elif w == "tie":
            wins[ia, ib] += 0.5
            wins[ib, ia] += 0.5
            total_trials += 1

    # 正则化胜负矩阵（每对加 prior 伪胜场防零除与无界得分）
    w_reg = wins.copy()
    if prior > 0.0:
        for i in range(k):
            for j in range(k):
                if i != j:
                    w_reg[i, j] += prior

    n_mat = w_reg + w_reg.T
    w_tot = np.sum(w_reg, axis=1)
    pi = np.ones(k, dtype=np.float64) / k

    for _ in range(max_iters):
        denom = np.zeros(k, dtype=np.float64)
        for i in range(k):
            for j in range(k):
                if i != j and n_mat[i, j] > 0:
                    denom[i] += n_mat[i, j] / (pi[i] + pi[j])
        pi_new = w_tot / np.maximum(denom, 1e-12)
        pi_new = pi_new / np.sum(pi_new)
        if float(np.max(np.abs(pi_new - pi))) < tol:
            pi = pi_new
            break
        pi = pi_new

    scores = np.log(np.maximum(pi, 1e-12))
    scores = scores - float(np.mean(scores))

    # 对角 Fisher 信息估计近似标准误 SE(s_i)
    fisher_diag = np.zeros(k, dtype=np.float64)
    n_raw = wins + wins.T
    for i in range(k):
        for j in range(k):
            if i != j:
                p_ij = pi[i] / (pi[i] + pi[j])
                fisher_diag[i] += n_mat[i, j] * p_ij * (1.0 - p_ij)
    se = 1.0 / np.sqrt(np.maximum(fisher_diag, 1e-6))

    ranking: list[dict] = []
    for i, m in enumerate(seen):
        played = float(np.sum(n_raw[i]))
        won = float(np.sum(wins[i]))
        ranking.append({
            "method": m,
            "strength": round(float(pi[i]), 4),
            "bt_score": round(float(scores[i]), 3),
            "ci95": [round(float(scores[i] - 1.96 * se[i]), 3), round(float(scores[i] + 1.96 * se[i]), 3)],
            "wins": round(won, 1),
            "trials": int(round(played)),
            "win_rate": round(won / played, 4) if played > 0 else None,
        })
    ranking.sort(key=lambda r: (-r["strength"], r["method"]))

    # 两两预测胜率矩阵 P(row ≻ col)
    pairwise_prob = {
        seen[i]: {
            seen[j]: (round(float(pi[i] / (pi[i] + pi[j])), 4) if i != j else 0.5)
            for j in range(k)
        }
        for i in range(k)
    }

    recommended = ranking[0]["method"] if total_trials > 0 else "cam16_ucs"
    confidence = (
        round(float(ranking[0]["strength"] / (ranking[0]["strength"] + ranking[1]["strength"])), 4)
        if len(ranking) >= 2 and total_trials > 0
        else 0.5
    )
    return {
        "total_trials": total_trials,
        "recommended_gma": recommended,
        "top_vs_second_prob": confidence,
        "ranking": ranking,
        "pairwise_prob": pairwise_prob,
    }


class PairwisePreferenceStore:
    """2AFC 主观盲评两两对比存储（data/gma_preferences.json）。"""

    def __init__(self, path=None) -> None:
        self._store = JsonStore(path if path is not None else (lambda: get_data_dir() / "gma_preferences.json"))

    def add_trial(
        self,
        method_a: str,
        method_b: str,
        winner: str,
        *,
        scene_type: str = "general",
        observer: str = "",
        process_id: str = "",
        notes: str = "",
    ) -> dict:
        ma = str(method_a or "").strip().lower()
        mb = str(method_b or "").strip().lower()
        w = str(winner or "").strip().lower()
        sc = str(scene_type or "general").strip().lower()
        if not ma or not mb or ma == mb:
            raise ValueError("method_a 与 method_b 必须为两个不同的 GMA 算法标识")
        if w not in ("a", "b", "tie"):
            raise ValueError("winner 必须为 a / b / tie")
        if sc not in SCENE_TYPES:
            raise ValueError(f"scene_type 仅支持 {' / '.join(SCENE_TYPES)}")
        tid = _new_id("pref")
        doc = {
            "id": tid,
            "method_a": ma,
            "method_b": mb,
            "winner": w,
            "scene_type": sc,
            "observer": str(observer or "").strip(),
            "process_id": str(process_id or "").strip(),
            "notes": str(notes or "").strip(),
            "created_at": _now(),
        }
        self._store.put(tid, doc)
        return doc

    def list_trials(self, *, scene_type: str = "", process_id: str = "") -> list[dict]:
        docs = list(self._store.all().values())
        if scene_type:
            docs = [d for d in docs if d.get("scene_type") == scene_type.strip().lower()]
        if process_id:
            docs = [d for d in docs if d.get("process_id") == process_id]
        docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
        return docs

    def ranking(self, *, scene_type: str = "", process_id: str = "") -> dict:
        trials = self.list_trials(scene_type=scene_type, process_id=process_id)
        fitted = fit_bradley_terry(trials)
        return {
            "scene_type": scene_type or "all",
            "scene_label": SCENE_LABELS.get(scene_type, "全部场景"),
            "process_id": process_id or None,
            **fitted,
        }

    def delete_trial(self, trial_id: str) -> bool:
        return self._store.delete(trial_id)

    def clear(self, *, process_id: str = "") -> int:
        if not process_id:
            keys = list(self._store.all().keys())
        else:
            keys = [k for k, v in self._store.all().items() if v.get("process_id") == process_id]
        return self._store.delete_many(keys)
