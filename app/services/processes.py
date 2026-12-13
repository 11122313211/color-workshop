"""工艺库：工艺实体（打印机/纸张/墨水组合）与其绑定的 ICC 特性文件。

工艺是一等实体——不同工艺的 ICC 文件不一样，配方预测、印前转换
均以工艺为上下文。ICC 文件上传后落盘 data/processes/，注册表存
data/processes.json（重启不丢）。

V0.11：工艺删除改为归档优先。``archived_at`` 非空即只读；旧数据缺字段按
active 处理。``delete()`` 仍保留为内部硬删除，仅供永久清理与测试清理使用。
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import ImageCms

from ..algorithms.core import _rgb_cube_surface_mesh, _signed_mesh_volume, xy_to_uv_prime, xyz_to_uv_prime
from ..config import resolve_data_dir
from .filedb import JsonStore, MAINTENANCE_LOCK
from .icc import IccInspectError, get_evaluator, inspect_and_validate, parse_header


class ProcessArchivedError(Exception):
    """尝试对已归档工艺执行只读门禁拒绝的写操作。"""


def get_data_dir(override: str | Path | None = None) -> Path:
    """动态解析当前运行时数据目录（显式覆盖 > COLORFORGE_DATA_DIR > 仓库 data/）。"""
    return resolve_data_dir(override)


def get_profile_dir(data_dir: str | Path | None = None) -> Path:
    """动态解析工艺 ICC 落盘目录。"""
    return get_data_dir(data_dir) / "processes"


# 兼容常量：保留模块导入期快照，供既有外部调用与测试断言读取；内部写/读路径均走动态解析
DATA_DIR = get_data_dir()
PROFILE_DIR = DATA_DIR / "processes"

# 设备类签名 -> 中文说明（ICC 头部 device class）
DEVICE_CLASS_NAMES = {
    "prtr": "输出设备（打印机/印刷机）",
    "mntr": "显示设备",
    "scnr": "输入设备（扫描/相机）",
    "spac": "色彩空间转换",
}

# 设备色彩空间 -> 通道数
SPACE_CHANNELS = {"CMYK": 4, "RGB": 3, "GRAY": 1, "Lab": 3, "XYZ": 3}

#: V0.10 工艺可登记的测量条件（ISO 13655）；空串表示未登记
PROCESS_MEASUREMENT_CONDITIONS = ("", "M0", "M1", "M2")


def detect_device_space(icc: bytes) -> str:
    """从 ICC 头部探测设备色彩空间。

    优先经标准 128 字节头偏移 16–19 解析；仅当非标准测试片段无 acsp 魔数时，
    退回旧式签名扫描以保持向后兼容。
    """
    try:
        space = parse_header(icc).color_space.strip().upper()
        if space in SPACE_CHANNELS:
            return space
    except IccInspectError:
        pass
    for cls in (b"prtr", b"mntr", b"scnr", b"spac", b"link", b"abst"):
        i = icc.find(cls, 0, 64)
        if i >= 0:
            sig = icc[i + 4 : i + 8].decode("ascii", "replace").strip()
            if sig in SPACE_CHANNELS:
                return sig
    return "RGB"


class ProcessStore:
    """工艺存储：ICC 文件 + 元数据注册表。"""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self._data_dir = Path(data_dir).expanduser().resolve() if data_dir is not None else None
        if self._data_dir is not None:
            self._store = JsonStore(self._data_dir / "processes.json")
        else:
            self._store = JsonStore(lambda: get_data_dir() / "processes.json")

    def _profile_dir(self) -> Path:
        return get_profile_dir(self._data_dir)

    # -- 元数据 ---------------------------------------------------------

    @staticmethod
    def parse_meta(icc_bytes: bytes) -> dict:
        """解析 ICC 元数据：描述、版权、设备类/色彩空间、版本族、结构校验与 HDR 摘要。"""
        prof = ImageCms.getOpenProfile(io.BytesIO(icc_bytes))
        space = detect_device_space(icc_bytes)
        meta: dict = {
            "description": ImageCms.getProfileDescription(prof).strip(),
            "copyright": ImageCms.getProfileCopyright(prof).strip()[:200],
            "device_space": space,
            "channels": SPACE_CHANNELS.get(space, 3),
        }
        try:
            inspected = inspect_and_validate(icc_bytes)
            hdr = inspected["hdr"]
            val = inspected["validation"]
            meta.update({
                "version": inspected["header"]["version"]["label"],
                "version_family": inspected["version_family"],
                "device_class": inspected["header"]["device_class"],
                "device_class_label": inspected["header"]["device_class_label"],
                "pcs": inspected["header"]["pcs"].strip(),
                "tag_count": inspected["tag_count"],
                "validation": {
                    "valid": val["valid"],
                    **val["counts"],
                },
                "hdr": {
                    "is_hdr": hdr["is_hdr"],
                    "transfer_label": hdr["transfer_label"],
                    "primaries_label": hdr["primaries_label"],
                    "has_adgc": hdr["has_adgc"],
                    "has_hagc": hdr["has_hagc"],
                },
            })
        except IccInspectError:
            pass
        return meta

    # -- CRUD -----------------------------------------------------------

    def create(
        self,
        name: str,
        icc_bytes: bytes,
        paper: str = "",
        ink: str = "",
        notes: str = "",
        filename: str = "",
        measurement_condition: str = "",
    ) -> dict:
        if measurement_condition not in PROCESS_MEASUREMENT_CONDITIONS:
            raise ValueError("measurement_condition 仅支持空串 / M0 / M1 / M2")
        # 先解析校验 ICC，再持全局维护锁原子落盘 ICC 与注册表，避免合法 ICC 被并发审计误隔离
        meta = self.parse_meta(icc_bytes)
        pid = uuid.uuid4().hex[:12]
        icc_file = f"{pid}.icc"
        sha = hashlib.sha256(icc_bytes).hexdigest()[:16]
        doc = {
            "id": pid,
            "name": name,
            "paper": paper,
            "ink": ink,
            "notes": notes,
            "measurement_condition": measurement_condition,
            "icc_file": icc_file,
            "icc_original_name": Path(filename).name if filename else icc_file,
            "icc_size": len(icc_bytes),
            "icc_sha256": sha,
            "icc_meta": meta,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "archived_at": "",
            "archive_reason": "",
            "archived_by": "",
        }
        with MAINTENANCE_LOCK:
            pdir = self._profile_dir()
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / icc_file).write_bytes(icc_bytes)
            self._store.put(pid, doc)
        return self._with_defaults(doc)

    def get(self, pid: str) -> dict | None:
        doc = self._store.get(pid)
        return self._with_defaults(doc) if doc else None

    def list(self, include_archived: bool = True) -> list[dict]:
        """工艺列表；``include_archived=False`` 时仅返回 active 工艺。"""
        docs = [self._with_defaults(d) for d in self._store.all().values()]
        if not include_archived:
            docs = [d for d in docs if not d.get("archived_at")]
        docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
        return docs

    @staticmethod
    def _with_defaults(doc: dict) -> dict:
        """旧工艺读取兼容：不写盘，补齐测量条件与 V0.11 归档字段。"""
        out = {**doc}
        out.setdefault("measurement_condition", "")
        out.setdefault("archived_at", "")
        out.setdefault("archive_reason", "")
        out.setdefault("archived_by", "")
        out["is_archived"] = bool(out.get("archived_at"))
        return out

    def _evict_sha_if_unused(self, sha: str) -> None:
        if not sha:
            return
        in_use = any(
            isinstance(d, dict) and d.get("icc_sha256") == sha
            for d in self._store.all().values()
        )
        if not in_use:
            evict_gamut_cache(sha)
            try:
                from .recipe import evict_icc_cache
                evict_icc_cache(sha)
            except Exception:
                pass
            try:
                from .devicelink import evict_devicelink_cache
                evict_devicelink_cache(sha)
            except Exception:
                pass
            try:
                from .flywheel import evict_flywheel_cache
                evict_flywheel_cache(sha)
            except Exception:
                pass

    def archive(self, pid: str, reason: str = "manual_archive", actor: str = "") -> dict:
        """归档工艺（可逆）。已归档时幂等返回，不刷新归档时间。"""
        def _mutate(doc):
            if not doc:
                raise KeyError(pid)
            if doc.get("archived_at"):
                return doc
            doc = dict(doc)
            doc["archived_at"] = datetime.now().isoformat(timespec="seconds")
            doc["archive_reason"] = (reason or "").strip() or "manual_archive"
            doc["archived_by"] = (actor or "").strip()
            return doc

        with MAINTENANCE_LOCK:
            updated = self._store.mutate_key(pid, _mutate)
        return self._with_defaults(updated)

    def restore(self, pid: str) -> dict:
        """恢复归档工艺为 active。未归档时幂等返回。"""
        def _mutate(doc):
            if not doc:
                raise KeyError(pid)
            if not doc.get("archived_at"):
                return doc
            doc = dict(doc)
            doc["archived_at"] = ""
            doc["archive_reason"] = ""
            doc["archived_by"] = ""
            return doc

        with MAINTENANCE_LOCK:
            updated = self._store.mutate_key(pid, _mutate)
        return self._with_defaults(updated)

    def delete(self, pid: str) -> bool:
        """内部硬删除：删除工艺元数据与 ICC 文件（API 不直接暴露）。"""
        with MAINTENANCE_LOCK:
            doc = self._store.get(pid)
            if not doc:
                return False
            self._store.delete(pid)
            icc_name = Path(str(doc.get("icc_file") or "")).name
            if icc_name:
                try:
                    (self._profile_dir() / icc_name).unlink(missing_ok=True)
                except OSError:
                    pass
            self._evict_sha_if_unused(str(doc.get("icc_sha256") or ""))
            return True

    def update(
        self,
        pid: str,
        name=None,
        paper=None,
        ink=None,
        notes=None,
        measurement_condition=None,
        *,
        require_active: bool = False,
    ) -> dict | None:
        """编辑工艺元数据（None 字段保持不变）。"""
        if measurement_condition is not None and measurement_condition not in PROCESS_MEASUREMENT_CONDITIONS:
            raise ValueError("measurement_condition 仅支持空串 / M0 / M1 / M2")

        missing = object()

        def _mutate(doc):
            if not doc:
                return missing
            if require_active and doc.get("archived_at"):
                raise ProcessArchivedError("工艺已归档，只读")
            doc = dict(doc)
            if name is not None:
                doc["name"] = name
            if paper is not None:
                doc["paper"] = paper
            if ink is not None:
                doc["ink"] = ink
            if notes is not None:
                doc["notes"] = notes
            if measurement_condition is not None:
                doc["measurement_condition"] = measurement_condition
            return doc

        with MAINTENANCE_LOCK:
            def _update_all(data: dict):
                cur = data.get(pid)
                nxt = _mutate(cur)
                if nxt is missing:
                    return None
                data[pid] = nxt
                return nxt

            updated = self._store.update(_update_all)
        return self._with_defaults(updated) if updated else None

    def replace_icc(
        self,
        pid: str,
        icc_bytes: bytes,
        filename: str = "",
        *,
        require_active: bool = False,
    ) -> dict:
        """替换 ICC 文件：覆盖落盘 + 重解析元数据 + 更新 sha 指纹。

        sha 变更会天然击穿 LUT/变换/色域的按内容哈希缓存，并主动回收旧缓存。
        """
        meta = self.parse_meta(icc_bytes)
        new_sha = hashlib.sha256(icc_bytes).hexdigest()[:16]
        clean_name = Path(filename).name if filename else ""

        with MAINTENANCE_LOCK:
            doc = self._store.get(pid)
            if not doc:
                raise KeyError(pid)
            if require_active and doc.get("archived_at"):
                raise ProcessArchivedError("工艺已归档，只读")
            old_sha = str(doc.get("icc_sha256") or "")
            icc_name = Path(str(doc.get("icc_file") or "")).name
            if not icc_name:
                icc_name = f"{pid}.icc"
                doc["icc_file"] = icc_name
            pdir = self._profile_dir()
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / icc_name).write_bytes(icc_bytes)
            doc.update(
                {
                    "icc_original_name": clean_name or doc.get("icc_original_name") or icc_name,
                    "icc_size": len(icc_bytes),
                    "icc_sha256": new_sha,
                    "icc_meta": meta,
                }
            )
            self._store.put(pid, doc)
            if old_sha and old_sha != new_sha:
                self._evict_sha_if_unused(old_sha)
        return self._with_defaults(doc)

    def icc_bytes(self, pid: str) -> bytes:
        doc = self.get(pid)
        if not doc:
            raise KeyError(pid)
        icc_name = Path(str(doc.get("icc_file") or "")).name
        if not icc_name:
            raise FileNotFoundError(f"工艺 {pid} 缺少 ICC 文件名")
        return (self._profile_dir() / icc_name).read_bytes()


# ---------------------------------------------------------------------------
# 工艺色域采样（供 CIE 色度图展示）
# ---------------------------------------------------------------------------

_GAMUT_CACHE_MAX = 48
_gamut_lock = threading.RLock()
_gamut_cache: OrderedDict[str, dict] = OrderedDict()


def evict_gamut_cache(icc_sha256: str) -> None:
    """按 ICC 内容哈希清理对应的色域采样缓存。"""
    prefix = f"{icc_sha256}:"
    with _gamut_lock:
        for key in [k for k in _gamut_cache if k.startswith(prefix)]:
            _gamut_cache.pop(key, None)

# 标准 D65 参考色域原色 xy 色度坐标（与前端标准参考色域绘制保持一致）
_REFERENCE_GAMUTS_XY: dict[str, tuple[tuple[float, float], ...]] = {
    "srgb": ((0.6400, 0.3300), (0.3000, 0.6000), (0.1500, 0.0600)),
    "dci-p3": ((0.6800, 0.3200), (0.2650, 0.6900), (0.1500, 0.0600)),
    "adobe-rgb": ((0.6400, 0.3300), (0.2100, 0.7100), (0.1500, 0.0600)),
    "rec2020": ((0.7080, 0.2920), (0.1700, 0.7970), (0.1310, 0.0460)),
}
_REFERENCE_GAMUTS_UV: dict[str, np.ndarray] = {
    k: xy_to_uv_prime(np.asarray(v, dtype=np.float64))
    for k, v in _REFERENCE_GAMUTS_XY.items()
}


def _sample_cmyk_boundary(k: int = 9) -> np.ndarray:
    """对 4D CMYK 超立方体的全部 24 个 2D 外表面（高密）+ 8 个 3D 超面（补脊）采样。

    仅用稀疏 3D 超面采样会在高纬度（接近白点 L*=100）留下大片角向空洞，使极区 SMGBD 扇区
    误拾取内点形成深坑；用 24 个 2D 外表面高密网格覆盖可彻底消除极区空洞与自交毛刺。
    """
    n2 = max(17, min(27, k * 2 + 7))
    t2 = np.linspace(0.0, 1.0, n2, dtype=np.float64)
    u2, v2 = np.meshgrid(t2, t2, indexing="ij")
    uf, vf = u2.ravel(), v2.ravel()
    m2 = len(uf)
    faces: list[np.ndarray] = []
    for c1 in range(4):
        for c2 in range(c1 + 1, 4):
            other = [c for c in range(4) if c not in (c1, c2)]
            for val1 in (0.0, 1.0):
                for val2 in (0.0, 1.0):
                    arr = np.empty((m2, 4), dtype=np.float64)
                    arr[:, c1] = val1
                    arr[:, c2] = val2
                    arr[:, other[0]] = uf
                    arr[:, other[1]] = vf
                    faces.append(arr)

    # 补充 8 个 3D 超面粗网，确保非 2D 边界棱脊上的极值点同样被捕获
    k3 = max(5, min(k, 7))
    axes = np.linspace(0.0, 1.0, k3, dtype=np.float64)
    g0, g1, g2 = np.meshgrid(axes, axes, axes, indexing="ij")
    tri = np.stack([g0.ravel(), g1.ravel(), g2.ravel()], axis=1)
    n3 = len(tri)
    for fixed_ch in range(4):
        other = [c for c in range(4) if c != fixed_ch]
        for fixed_val in (0.0, 1.0):
            pts = np.empty((n3, 4), dtype=np.float64)
            pts[:, fixed_ch] = fixed_val
            for idx, ch in enumerate(other):
                pts[:, ch] = tri[:, idx]
            faces.append(pts)
    return np.vstack(faces)


def build_smgbd_surface(
    boundary_labs: np.ndarray,
    *,
    n_alpha: int = 36,
    n_theta: int = 18,
) -> dict | None:
    """Morovič 分段极大值非凸 3D 色域边界描述子（SMGBD，水密平滑三角网格 + 精确非凸体积）。

    参数:
        boundary_labs: 色域外边界 Lab 采样点集 ``(M, 3)``。
        n_alpha: 色相角 α ∈ [0, 2π) 划分扇区数（默认 36 = 10°/扇区）。
        n_theta: 仰角 θ ∈ [-π/2, π/2] 划分扇区数（默认 18 = 10°/扇区）。
    """
    pts = np.asarray(boundary_labs, dtype=np.float64).reshape(-1, 3)
    pts = pts[np.isfinite(pts).all(axis=1)]
    if len(pts) < 16:
        return None

    south_pole = pts[int(np.argmin(pts[:, 0]))]
    north_pole = pts[int(np.argmax(pts[:, 0]))]
    # 遵循 Morovič SMGBD 规范：以黑白轴中点为星形中心，避免 4D 暗部超面把中心拉偏至 L*≈36 造成极区凹坑
    center = 0.5 * (north_pole + south_pole)
    delta = pts - center[None, :]
    r = np.linalg.norm(delta, axis=1)
    chroma = np.hypot(delta[:, 1], delta[:, 2])
    alpha = np.mod(np.arctan2(delta[:, 2], delta[:, 1]), 2.0 * np.pi)
    theta = np.arctan2(delta[:, 0], chroma)

    ai = np.clip((alpha / (2.0 * np.pi) * n_alpha).astype(np.int64), 0, n_alpha - 1)
    ti = np.clip(((theta + 0.5 * np.pi) / np.pi * n_theta).astype(np.int64), 0, n_theta - 1)

    best_r = np.full((n_theta, n_alpha), -1.0, dtype=np.float64)
    grid_pts = np.zeros((n_theta, n_alpha, 3), dtype=np.float64)
    filled = np.zeros((n_theta, n_alpha), dtype=bool)

    for idx in range(len(pts)):
        j, i = int(ti[idx]), int(ai[idx])
        if r[idx] > best_r[j, i]:
            best_r[j, i] = r[idx]
            grid_pts[j, i] = pts[idx]
            filled[j, i] = True

    if not filled.any():
        return None

    # 1) 对空扇区按环形 (theta, alpha) 邻域迭代球面半径插补，避免直接复制远端顶点引起折叠
    r_grid = best_r.copy()
    valid = filled.copy()
    for _ in range(max(n_theta, n_alpha)):
        if valid.all():
            break
        new_r = r_grid.copy()
        new_v = valid.copy()
        for j in range(n_theta):
            for i in range(n_alpha):
                if valid[j, i]:
                    continue
                nbrs = []
                for dj, di in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    jj = j + dj
                    ii = (i + di) % n_alpha
                    if 0 <= jj < n_theta and valid[jj, ii]:
                        nbrs.append(r_grid[jj, ii])
                if nbrs:
                    new_r[j, i] = float(np.mean(nbrs))
                    new_v[j, i] = True
        r_grid, valid = new_r, new_v

    # 2) 剔除仅误拾取内部点的孤立深坑毛刺（r 显著低于 8 邻域中位数时以球面平滑插补修复）
    for _ in range(3):
        for j in range(n_theta):
            for i in range(n_alpha):
                nbrs = []
                for dj in (-1, 0, 1):
                    for di in (-1, 0, 1):
                        if dj == 0 and di == 0:
                            continue
                        jj = j + dj
                        ii = (i + di) % n_alpha
                        if 0 <= jj < n_theta:
                            nbrs.append(r_grid[jj, ii])
                med = float(np.median(nbrs))
                if r_grid[j, i] < 0.78 * med:
                    r_grid[j, i] = med
                    filled[j, i] = False

    # 空扇区与修复扇区沿扇区中心方向重建平滑星形顶点，保留真实外表面扇区的精确测量顶点
    th_centers = -0.5 * np.pi + (np.arange(n_theta, dtype=np.float64) + 0.5) * (np.pi / n_theta)
    al_centers = (np.arange(n_alpha, dtype=np.float64) + 0.5) * (2.0 * np.pi / n_alpha)
    for j in range(n_theta):
        ct, st = float(np.cos(th_centers[j])), float(np.sin(th_centers[j]))
        for i in range(n_alpha):
            if not filled[j, i]:
                ca, sa = float(np.cos(al_centers[i])), float(np.sin(al_centers[i]))
                rr = float(r_grid[j, i])
                grid_pts[j, i] = center + np.array([rr * st, rr * ct * ca, rr * ct * sa], dtype=np.float64)

    verts = np.vstack([
        grid_pts.reshape(n_theta * n_alpha, 3),
        south_pole.reshape(1, 3),
        north_pole.reshape(1, 3),
    ])
    south_idx = n_theta * n_alpha
    north_idx = n_theta * n_alpha + 1

    tris: list[tuple[int, int, int]] = []
    for j in range(n_theta - 1):
        for i in range(n_alpha):
            inext = (i + 1) % n_alpha
            v00 = j * n_alpha + i
            v01 = j * n_alpha + inext
            v10 = (j + 1) * n_alpha + i
            v11 = (j + 1) * n_alpha + inext
            tris.append((v00, v01, v11))
            tris.append((v00, v11, v10))
    for i in range(n_alpha):
        inext = (i + 1) % n_alpha
        tris.append((south_idx, inext, i))
        top_row = (n_theta - 1) * n_alpha
        tris.append((top_row + i, top_row + inext, north_idx))

    tri_arr = np.asarray(tris, dtype=np.int64)
    vol = _signed_mesh_volume(verts - center[None, :], tri_arr)
    return {
        "method": "smgbd",
        "grid": {"n_alpha": n_alpha, "n_theta": n_theta},
        "center": [round(float(v), 2) for v in center],
        "vertices": [[round(float(x), 2), round(float(y), 2), round(float(z), 2)] for x, y, z in verts],
        "triangles": [[int(a), int(b), int(c)] for a, b, c in tri_arr],
        "volume_lab": round(vol, 2),
    }

# 工艺色域采样支持的 ICC 色度渲染意图（默认相对色度，读取真实测量色度表 A2B1）
GAMUT_INTENTS: dict[str, ImageCms.Intent] = {
    "relative": ImageCms.Intent.RELATIVE_COLORIMETRIC,
    "absolute": ImageCms.Intent.ABSOLUTE_COLORIMETRIC,
}


def _convex_hull_indices(points) -> list[int]:
    """xy 平面凸包顶点在原数组的索引（Andrew 单调链，逆时针闭合）。

    仅依赖 numpy，不引入 scipy。共线点会被剔除；点数 < 3 时退化为全部索引。
    """
    pts = np.asarray(points, dtype=np.float64)
    n = len(pts)
    if n < 3:
        return list(range(n))
    idx = np.lexsort((pts[:, 1], pts[:, 0]))
    sx, sy = pts[idx, 0], pts[idx, 1]

    def half(seq_i):
        stack: list[int] = []
        for i in seq_i:
            while len(stack) >= 2:
                ox, oy = sx[stack[-2]], sy[stack[-2]]
                ax, ay = sx[stack[-1]], sy[stack[-1]]
                if (ax - ox) * (sy[i] - oy) - (ay - oy) * (sx[i] - ox) <= 0:
                    stack.pop()
                else:
                    break
            stack.append(i)
        return stack

    lower = half(range(n))
    upper = half(range(n - 1, -1, -1))
    hull = lower[:-1] + upper[:-1]
    return [int(idx[i]) for i in hull] if len(hull) >= 3 else []


def sample_process_gamut(process: dict, levels: int = 6, intent: str = "relative") -> dict:
    """经工艺 ICC 采样设备空间网格 -> Lab，返回色域数据。

    参数:
        process: 工艺文档（含 icc_file / icc_sha256 / icc_meta）
        levels: 每通道采样阶数（如 CMYK 下 levels=7 采样 7⁴=2401 点）
        intent: ICC 色度渲染意图（"relative" 相对色度默认 / "absolute" 绝对色度含纸白）

    返回:
        xy_points: CIE 1931 xy 色度点集（PCS D50 Lab 经 Bradford 色适应至 D65，与参考色域同基准）
        lab_points: 与 xy_points 等长对齐的 Lab 点集（前端 L* 着色 / 3D 投影用）
        hull: 凸包顶点在 xy_points/lab_points 中的索引（闭合顺序，仅统计物理有效色度点）
        coverage_srgb: 工艺凸包与 sRGB 三角形的交集面积占 sRGB 面积的比例
        coverages: 工艺凸包对 srgb / dci-p3 / adobe-rgb / rec2020 的 xy 面积覆盖率字典
        intent: 本次采样使用的渲染意图（"relative" | "absolute"）
        volume: Lab 包围盒体积估计
        L_range/a_range/b_range: 各维范围
        sampled: 采样点数
    """
    if intent not in GAMUT_INTENTS:
        raise ValueError(f"不支持的渲染意图: {intent}（仅支持 relative / absolute）")

    # 缓存键必须含 levels 与 intent：同工艺不同采样密度或渲染意图是不同结果
    key = f"{process['icc_sha256']}:{levels}:{intent}"
    with _gamut_lock:
        cached = _gamut_cache.get(key)
        if cached is not None:
            _gamut_cache.move_to_end(key)
            return cached

    import colour
    from PIL import Image, ImageCms

    icc_name = Path(str(process.get("icc_file") or "")).name
    icc_bytes = (get_profile_dir() / icc_name).read_bytes()
    channels = process["icc_meta"]["channels"]

    axes = np.linspace(0.0, 1.0, levels)
    grids = np.meshgrid(*([axes] * channels), indexing="ij")
    pts = np.stack([g.ravel() for g in grids], axis=1)

    precision = "float64"
    eval_fn = None
    try:
        ev = get_evaluator(icc_bytes)
        if ev.supports_forward and ev.channels == channels:
            eval_fn = lambda arr: ev.device_to_lab(arr, intent=intent, interpolation="simplex")  # noqa: E731
    except Exception:  # noqa: BLE001
        eval_fn = None

    if eval_fn is not None:
        lab = eval_fn(pts)
    else:
        precision = "8bit_fallback"
        in_modes = {1: ["L", "GRAY"], 3: ["RGB"], 4: ["CMYK"]}.get(channels, ["CMYK"])
        prof_dev = ImageCms.getOpenProfile(io.BytesIO(icc_bytes))
        prof_lab = ImageCms.createProfile("LAB")
        xform = None
        last_err: Exception | None = None
        cms_intent = GAMUT_INTENTS[intent]
        for in_mode in in_modes:
            try:
                xform = ImageCms.buildTransform(
                    prof_dev,
                    prof_lab,
                    in_mode,
                    "LAB",
                    renderingIntent=cms_intent,
                )
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
        if xform is None:
            raise ValueError(f"无法构建色域采样变换: {last_err}")

        def _pil_eval(dev_pts: np.ndarray) -> np.ndarray:
            arr8 = (np.clip(dev_pts, 0.0, 1.0) * 255.0).round().astype("uint8")
            shape = (-1, channels) if in_modes[0] == "L" else (-1, 1, channels)
            img = Image.fromarray(arr8.reshape(shape), mode=in_modes[0])
            out = ImageCms.applyTransform(img, xform)
            raw8 = np.asarray(out, dtype=np.uint8).reshape(-1, 3)
            out_lab = np.empty(raw8.shape, dtype=np.float64)
            out_lab[:, 0] = raw8[:, 0] / 2.55
            out_lab[:, 1:] = raw8[:, 1:].astype(np.int8)
            return out_lab

        eval_fn = _pil_eval
        lab = eval_fn(pts)

    # Lab(D50 PCS) -> XYZ(D50) -> Bradford 色适应至 XYZ(D65)，对齐 D65 白点与标准色域三角形
    d50_xy = colour.CCS_ILLUMINANTS["CIE 1931 2 Degree Standard Observer"]["D50"]
    d65_xy = colour.CCS_ILLUMINANTS["CIE 1931 2 Degree Standard Observer"]["D65"]
    d65_uv = xy_to_uv_prime(np.asarray(d65_xy, dtype=np.float64))
    xyz_d50 = colour.Lab_to_XYZ(lab, illuminant=d50_xy)
    xyz_d65 = colour.chromatic_adaptation(
        xyz_d50,
        colour.xy_to_XYZ(d50_xy),
        colour.xy_to_XYZ(d65_xy),
        transform="Bradford",
    )

    # 物理有效色度掩码：排除 Y≈0 暗部奇异点及非物理负 XYZ，避免 0/0 噪声拉歪凸包
    valid_mask = (xyz_d65[:, 0] >= 0.0) & (xyz_d65[:, 1] > 1e-4) & (xyz_d65[:, 2] >= 0.0)

    # 保持 xy_points / uv_points 与 lab_points 等长对齐
    xyz_safe = np.maximum(xyz_d65, 0.0)
    totals = xyz_safe.sum(axis=1)
    xy = np.empty((len(xyz_safe), 2), dtype=np.float64)
    nonzero = totals > 1e-6
    xy[nonzero, 0] = xyz_safe[nonzero, 0] / totals[nonzero]
    xy[nonzero, 1] = xyz_safe[nonzero, 1] / totals[nonzero]
    xy[~nonzero, 0] = float(d65_xy[0])
    xy[~nonzero, 1] = float(d65_xy[1])
    xy = np.clip(xy, 0.0, 0.8)

    uv = xyz_to_uv_prime(xyz_safe)
    uv[~nonzero, 0] = float(d65_uv[0])
    uv[~nonzero, 1] = float(d65_uv[1])
    uv = np.clip(uv, 0.0, 0.7)

    # 凸包仅统计物理有效色度点，并将局部索引映射回全量索引
    bright = np.where(valid_mask)[0]
    hull_idx = [int(bright[i]) for i in _convex_hull_indices(xy[bright])] if len(bright) >= 3 else []
    uv_hull_idx = [int(bright[i]) for i in _convex_hull_indices(uv[bright])] if len(bright) >= 3 else []

    # 标准参考色域 xy 与 CIE 1976 u'v' 面积覆盖率
    coverages: dict[str, float] = {}
    coverages_uv: dict[str, float] = {}
    if len(hull_idx) >= 3:
        hull_poly = xy[hull_idx]
        for ref_key, ref_prims in _REFERENCE_GAMUTS_XY.items():
            ref_poly = np.asarray(ref_prims, dtype=np.float64)
            ref_area = _polygon_area(ref_poly)
            inter = _clip_convex(hull_poly, ref_poly)
            cov = (
                _polygon_area(np.asarray(inter, dtype=np.float64)) / ref_area
                if len(inter) >= 3 and ref_area > 0
                else 0.0
            )
            coverages[ref_key] = round(min(max(float(cov), 0.0), 1.0), 4)
    else:
        for ref_key in _REFERENCE_GAMUTS_XY:
            coverages[ref_key] = 0.0

    if len(uv_hull_idx) >= 3:
        uv_hull_poly = uv[uv_hull_idx]
        for ref_key, ref_uv_poly in _REFERENCE_GAMUTS_UV.items():
            ref_area = _polygon_area(ref_uv_poly)
            inter = _clip_convex(uv_hull_poly, ref_uv_poly)
            cov = (
                _polygon_area(np.asarray(inter, dtype=np.float64)) / ref_area
                if len(inter) >= 3 and ref_area > 0
                else 0.0
            )
            coverages_uv[ref_key] = round(min(max(float(cov), 0.0), 1.0), 4)
    else:
        for ref_key in _REFERENCE_GAMUTS_UV:
            coverages_uv[ref_key] = 0.0
    coverage = coverages["srgb"]

    # 3D 色域包络：同时提供 Qhull 凸包与真实非凸表面（RGB 6 面三角网格 / CMYK SMGBD）
    surface = None
    surface_nonconvex = None
    volume_lab_hull = 0.0
    volume_lab_nonconvex = 0.0
    if channels >= 3 and len(lab) >= 4:
        try:
            from scipy.spatial import ConvexHull

            ch = ConvexHull(lab)
            surface = {"triangles": [[int(a), int(b), int(c)] for a, b, c in ch.simplices]}
            volume_lab_hull = round(float(ch.volume), 2)
        except Exception:  # noqa: BLE001
            surface = None
            volume_lab_hull = 0.0

        try:
            if channels == 3:
                rgb_v, rgb_t = _rgb_cube_surface_mesh(n=15)
                lab_v = eval_fn(rgb_v)
                center_v = np.mean(lab_v, axis=0)
                vol_nc = _signed_mesh_volume(lab_v - center_v[None, :], rgb_t)
                volume_lab_nonconvex = round(float(vol_nc), 2)
                surface_nonconvex = {
                    "method": "device_cube",
                    "center": [round(float(v), 2) for v in center_v],
                    "vertices": [[round(float(a), 2), round(float(b), 2), round(float(c), 2)] for a, b, c in lab_v],
                    "triangles": [[int(a), int(b), int(c)] for a, b, c in rgb_t],
                    "volume_lab": volume_lab_nonconvex,
                }
            elif channels == 4:
                bnd_pts = _sample_cmyk_boundary(k=min(max(levels + 2, 7), 9))
                bnd_labs = eval_fn(bnd_pts)
                smgbd = build_smgbd_surface(bnd_labs, n_alpha=36, n_theta=18)
                if smgbd is not None:
                    surface_nonconvex = smgbd
                    volume_lab_nonconvex = float(smgbd["volume_lab"])
        except Exception:  # noqa: BLE001
            surface_nonconvex = None
            volume_lab_nonconvex = 0.0

    # 若凸包与非凸体积均有效，计算凸包高估比（直观反映印刷色域内凹程度）
    convex_overestimate_ratio = None
    if volume_lab_nonconvex > 0.0 and volume_lab_hull > 0.0:
        convex_overestimate_ratio = round(
            (volume_lab_hull - volume_lab_nonconvex) / volume_lab_nonconvex, 4
        )

    # 主体积字段统一输出真实 3D Lab 体积（非凸优先，退化时回退凸包，淘汰 AABB 盒估算）
    effective_volume = volume_lab_nonconvex if volume_lab_nonconvex > 0.0 else volume_lab_hull

    result = {
        "xy_points": [[round(float(x), 4), round(float(y), 4)] for x, y in xy],
        "uv_points": [[round(float(u), 4), round(float(v), 4)] for u, v in uv],
        "lab_points": [
            [round(float(l), 2), round(float(a), 2), round(float(b), 2)]
            for l, a, b in lab
        ],
        "grid": {"levels": levels, "channels": channels},
        "intent": intent,
        "precision": precision,
        "surface": surface,
        "surface_nonconvex": surface_nonconvex,
        "hull": hull_idx,
        "uv_hull": uv_hull_idx,
        "coverage_srgb": coverage,
        "coverages": coverages,
        "coverages_uv": coverages_uv,
        "volume": float(effective_volume),
        "volume_lab_hull": volume_lab_hull,
        "volume_lab_nonconvex": volume_lab_nonconvex,
        "convex_overestimate_ratio": convex_overestimate_ratio,
        "L_range": [round(float(lab[:, 0].min()), 2), round(float(lab[:, 0].max()), 2)],
        "a_range": [round(float(lab[:, 1].min()), 2), round(float(lab[:, 1].max()), 2)],
        "b_range": [round(float(lab[:, 2].min()), 2), round(float(lab[:, 2].max()), 2)],
        "sampled": int(len(lab)),
    }
    with _gamut_lock:
        _gamut_cache[key] = result
        _gamut_cache.move_to_end(key)
        while len(_gamut_cache) > _GAMUT_CACHE_MAX:
            _gamut_cache.popitem(last=False)
    return result


def gamut_summary(process: dict) -> dict:
    """轻量色域摘要（列表卡片用）：低密度采样 → 体积 / sRGB 覆盖率 / 凸包坐标。

    levels=4（CMYK 256 点）足够画凸包缩略图，且命中同一缓存。
    """
    g = sample_process_gamut(process, levels=4)
    return {
        "volume": g["volume"],
        "coverage_srgb": g["coverage_srgb"],
        "hull_xy": [g["xy_points"][i] for i in g["hull"]] if g["hull"] else [],
    }


# ---------- 多工艺色域对比（V0.4） ----------

def _ensure_ccw(poly: np.ndarray) -> np.ndarray:
    poly = np.asarray(poly, dtype=np.float64)
    x, y = poly[:, 0], poly[:, 1]
    area2 = float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    return poly if area2 >= 0 else poly[::-1]


def _polygon_area(poly: np.ndarray) -> float:
    x, y = poly[:, 0], poly[:, 1]
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2.0


def _points_in_convex(points: np.ndarray, poly: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    """点在凸多边形内判定（全向量化；对 CCW 多边形，内部点叉积恒 ≥ -eps）。"""
    poly = _ensure_ccw(poly)
    x1, y1 = poly[:, 0], poly[:, 1]
    x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
    px = points[:, 0:1]
    py = points[:, 1:2]
    cross = (x2 - x1)[None, :] * (py - y1[None, :]) - (y2 - y1)[None, :] * (px - x1[None, :])
    return (cross >= -eps).all(axis=1)


def _line_intersect(p1, p2, a, b):
    d1 = (p2[0] - p1[0], p2[1] - p1[1])
    d2 = (b[0] - a[0], b[1] - a[1])
    denom = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(denom) < 1e-15:
        return p2
    t = ((a[0] - p1[0]) * d2[1] - (a[1] - p1[1]) * d2[0]) / denom
    return (p1[0] + t * d1[0], p1[1] + t * d1[1])


def _clip_convex(subject: np.ndarray, clip: np.ndarray) -> list:
    """Sutherland–Hodgman：subject 凸多边形被 clip 凸多边形逐边裁剪，返回交集顶点。"""
    clip = _ensure_ccw(np.asarray(clip, dtype=np.float64))
    out = [tuple(map(float, p)) for p in _ensure_ccw(np.asarray(subject, dtype=np.float64))]
    n = len(clip)
    for i in range(n):
        if not out:
            break
        a, b = clip[i], clip[(i + 1) % n]

        def side(p):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

        inp, out = out, []
        for j in range(len(inp)):
            cur, prev = inp[j], inp[j - 1]
            cs, ps = side(cur), side(prev)
            if cs >= 0:
                if ps < 0:
                    out.append(_line_intersect(prev, cur, a, b))
                out.append(tuple(cur))
            elif ps >= 0:
                out.append(_line_intersect(prev, cur, a, b))
    return out


def compute_3d_lab_overlap(lab_a: np.ndarray, lab_b: np.ndarray) -> dict:
    """精确计算两个 3D CIELAB 点云凸包的交集/并集体积与 Jaccard 共享率。

    算法：
    - 各自体积：``ConvexHull(lab).volume``（Lab³ 单位）；
    - 交集体积：两凸包半空间方程合集 + ``scipy.optimize.linprog(highs)`` 求切比雪夫内点 +
      ``HalfspaceIntersection`` 精确多面体凸包体积（非网格采样近似）；
    - 并集体积：合并点云凸包体积；
    - 退化/不相交（点数 < 4 或无公共内点）返回交集 0.0，不抛异常。
    """
    from scipy.optimize import linprog
    from scipy.spatial import ConvexHull, HalfspaceIntersection, QhullError

    pa = np.asarray(lab_a, dtype=np.float64).reshape(-1, 3)
    pb = np.asarray(lab_b, dtype=np.float64).reshape(-1, 3)
    pa = pa[np.isfinite(pa).all(axis=1)]
    pb = pb[np.isfinite(pb).all(axis=1)]

    def _safe_hull(pts: np.ndarray):
        if len(pts) < 4:
            return None
        try:
            return ConvexHull(pts)
        except (QhullError, ValueError):
            return None

    hull_a = _safe_hull(pa)
    hull_b = _safe_hull(pb)
    vol_a = float(hull_a.volume) if hull_a is not None else 0.0
    vol_b = float(hull_b.volume) if hull_b is not None else 0.0

    merged = np.vstack([pa, pb]) if (len(pa) and len(pb)) else (pa if len(pa) else pb)
    hull_union = _safe_hull(merged)
    vol_union = float(hull_union.volume) if hull_union is not None else 0.0

    vol_inter = 0.0
    if hull_a is not None and hull_b is not None:
        halfspaces = np.vstack([hull_a.equations, hull_b.equations])
        a_ub = np.hstack([halfspaces[:, :3], np.ones((halfspaces.shape[0], 1))])
        b_ub = -halfspaces[:, 3]
        res = linprog(
            c=[0.0, 0.0, 0.0, -1.0],
            A_ub=a_ub,
            b_ub=b_ub,
            bounds=[(None, None), (None, None), (None, None), (0.0, None)],
            method="highs",
        )
        if res.success and res.x is not None and float(res.x[3]) > 1e-9:
            try:
                hs = HalfspaceIntersection(halfspaces, res.x[:3])
                verts = np.asarray(hs.intersections, dtype=np.float64)
                hull_inter = _safe_hull(verts)
                if hull_inter is not None:
                    vol_inter = float(hull_inter.volume)
            except (QhullError, ValueError):
                vol_inter = 0.0

    vol_inter = min(vol_inter, vol_a, vol_b)
    if vol_union > 0.0:
        vol_union = max(vol_union, vol_a, vol_b, vol_inter)
    overlap_ratio = (vol_inter / vol_union) if vol_union > 0.0 else 0.0
    inter_over_a = (vol_inter / vol_a) if vol_a > 0.0 else None
    inter_over_b = (vol_inter / vol_b) if vol_b > 0.0 else None

    return {
        "volume_a": round(vol_a, 4),
        "volume_b": round(vol_b, 4),
        "intersection_volume": round(vol_inter, 4),
        "union_volume": round(vol_union, 4),
        "overlap_ratio": round(min(max(overlap_ratio, 0.0), 1.0), 4),
        "inter_over_a": round(min(max(inter_over_a, 0.0), 1.0), 4) if inter_over_a is not None else None,
        "inter_over_b": round(min(max(inter_over_b, 0.0), 1.0), 4) if inter_over_b is not None else None,
    }


def compare_gamuts(a_doc: dict, b_doc: dict, levels: int = 6) -> dict:
    """双工艺色域对比：xy 平面凸包归属与交集面积 + 3D CIELAB 半空间交精确体积。

    a_in_b/b_in_a：对方凸包覆盖的采样点索引（指向各自 lab_points/xy_points）；
    inter_poly：两凸包 xy 交集多边形；lab_overlap：精确 3D Lab 交集/并集/Jaccard 重合率。
    """
    ga = sample_process_gamut(a_doc, levels)
    gb = sample_process_gamut(b_doc, levels)
    a_xy = np.asarray(ga["xy_points"], dtype=np.float64)
    b_xy = np.asarray(gb["xy_points"], dtype=np.float64)

    hull_a = np.asarray([ga["xy_points"][i] for i in ga["hull"]]) if len(ga["hull"]) >= 3 else None
    hull_b = np.asarray([gb["xy_points"][i] for i in gb["hull"]]) if len(gb["hull"]) >= 3 else None
    a_in_b = b_in_a = None
    a_tested = b_tested = 0
    inter_poly: list = []
    area_a = area_b = area_inter = 0.0
    if hull_a is not None and hull_b is not None:
        # 归属判定只在有效色度点（排除 0/0 比值噪声）上进行；容差放宽到 1e-4，
        # 吸收响应 4dp 舍入在包络边界上的抖动
        a_keep = np.where((a_xy[:, 0] > 1e-3) & (a_xy[:, 1] > 1e-3))[0]
        b_keep = np.where((b_xy[:, 0] > 1e-3) & (b_xy[:, 1] > 1e-3))[0]
        a_tested, b_tested = len(a_keep), len(b_keep)
        a_in_b = _points_in_convex(a_xy[a_keep], hull_b)
        b_in_a = _points_in_convex(b_xy[b_keep], hull_a)
        inter = _clip_convex(hull_a, hull_b)
        if len(inter) >= 3:
            inter_poly = [[round(float(x), 6), round(float(y), 6)] for x, y in inter]
            area_inter = _polygon_area(np.asarray(inter))
        area_a = _polygon_area(hull_a)
        area_b = _polygon_area(hull_b)

    a_in_b_idx = [int(a_keep[i]) for i in np.where(a_in_b)[0]] if a_in_b is not None else []
    b_in_a_idx = [int(b_keep[i]) for i in np.where(b_in_a)[0]] if b_in_a is not None else []
    lab_overlap = compute_3d_lab_overlap(
        np.asarray(ga["lab_points"], dtype=np.float64),
        np.asarray(gb["lab_points"], dtype=np.float64),
    )

    return {
        "a": ga,
        "b": gb,
        "a_in_b": a_in_b_idx,
        "b_in_a": b_in_a_idx,
        "a_tested": a_tested,
        "b_tested": b_tested,
        "inter_poly": inter_poly,
        "area_a": round(area_a, 8),
        "area_b": round(area_b, 8),
        "area_inter": round(area_inter, 8),
        "area_inter_over_a": round(area_inter / area_a, 4) if area_a > 0 else None,
        "area_inter_over_b": round(area_inter / area_b, 4) if area_b > 0 else None,
        "lab_overlap": lab_overlap,
    }
