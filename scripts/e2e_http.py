"""HTTP 端到端验证（v0.15）：健康/静态外壳 → 工艺与色域 → 配方与 K-流形 → M2 引擎与 .cube → M3 飞轮与主动采样 → 显示器/光谱/CxF3/2AFC → 归档清理与完整性。"""

import base64
import hashlib
import io
import math
import os
import sys
from datetime import date as _date
from pathlib import Path

import httpx
from PIL import Image

# 控制台可能为 GBK：check 标签含 −/× 等 Unicode 字符，固定 UTF-8 输出避免编码崩溃
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# 默认连接本机固定端口；可用环境变量改到隔离测试实例。
_base_url = os.environ.get("COLORFORGE_E2E_BASE_URL", "http://127.0.0.1:2354")
client = httpx.Client(base_url=_base_url.rstrip("/"), timeout=60.0)
ROOT = Path(__file__).resolve().parent.parent
ICC_FIXTURE = ROOT / "tests" / "fixtures" / "icc" / "testbed_cmyk.icc"


def check(label, cond, extra=""):
    mark = "[PASS]" if cond else "[FAIL]"
    print(f"{mark} {label} {extra}")
    return bool(cond)


ok = True


def cleanup_process(pid: str, label: str) -> bool:
    """V0.11 清理协议：先归档（DELETE），再按 id 确认永久清理。"""
    archived = client.delete(f"/api/processes/{pid}")
    ok_archive = check(f"{label} 归档", archived.status_code == 200, archived.text[:80])
    permanent = client.delete(
        f"/api/processes/{pid}/permanent", params={"confirm": pid}
    )
    ok_permanent = check(
        f"{label} 永久清理", permanent.status_code == 200, permanent.text[:80]
    )
    gone = client.get(f"/api/processes/{pid}")
    return bool(ok_archive and ok_permanent and gone.status_code == 404)


def process_payload(response):
    """归档/恢复响应统一为 {status, process}；兼容直接返回工艺对象的端点。"""
    body = response.json()
    if isinstance(body, dict) and isinstance(body.get("process"), dict):
        return body["process"]
    return body


# 0. 静态页与 API 健康
r = client.get("/api/health", headers={"X-Request-ID": "e2e-v15-check"})
ok &= check("健康检查", r.status_code == 200 and r.json()["status"] == "ok", r.text[:80])
ok &= check("版本号 v0.15.0", r.json().get("version") == "0.15.0", r.text[:80])
ok &= check(
    "可观测性与安全头",
    r.headers.get("X-Request-ID") == "e2e-v15-check"
    and r.headers.get("X-Content-Type-Options") == "nosniff",
)
r_doc = client.get("/api/doctor")
ok &= check(
    "环境自诊断 /api/doctor",
    r_doc.status_code == 200 and r_doc.json().get("verdict") in ("PASS", "WARN"),
    r_doc.text[:120],
)
r = client.get("/", follow_redirects=False)
ok &= check("根路径重定向", r.status_code == 307 and r.headers["location"] == "/static/index.html")
r = client.get("/static/index.html")
ok &= check(
    "前端首页（双工作域外壳）",
    r.status_code == 200
    and "色彩工坊" in r.text
    and "工厂生产" in r.text
    and "色彩实验室" in r.text
    and "wb-domain-switch" in r.text
    and "wb-subnav" in r.text
    and "wb-toolbar" in r.text
    and "wb-statusbar" in r.text
    and "wb-rail" in r.text,
)
for path in (
    "/static/css/app.css",
    "/static/js/main.js",
    "/static/js/router.js",
    "/static/js/state.js",
    "/static/js/terminology.js",
    "/static/js/workspace-cache.js",
    "/static/js/inspector.js",
    "/static/js/float-widget.js",
    "/static/js/charts.js",
    "/static/js/gamut-three.js",
    "/static/vendor/three/three.module.js",
    "/static/js/views/factory/softproof.js",
    "/static/js/views/factory/separation.js",
    "/static/js/views/factory/calibration.js",
    "/static/js/views/factory/processes.js",
    "/static/js/views/lab/gamut.js",
    "/static/js/views/lab/gma.js",
    "/static/js/views/lab/diagnostics.js",
    "/static/js/views/lab/hardware.js",
):
    r = client.get(path)
    ok &= check(f"静态资源 {path}", r.status_code == 200)

# 1. 创建工艺（raw bytes 上传；跨平台内置测试 ICC）
icc = ICC_FIXTURE.read_bytes()
r = client.post(
    "/api/processes",
    params={
        "name": "E2E-SWOP",
        "paper": "铜版纸",
        "ink": "四色",
        "filename": "testbed_cmyk.icc",
    },
    content=icc,
    headers={"Content-Type": "application/octet-stream"},
)
ok &= check(
    "创建工艺（ICC 上传）",
    r.status_code == 200 and r.json()["icc_meta"]["device_space"] == "CMYK",
    str(r.json().get("icc_meta", {}).get("description", ""))[:40],
)
pid = r.json()["id"]

r = client.get("/api/processes")
ok &= check("工艺列表", r.status_code == 200 and any(p["id"] == pid for p in r.json()))

r = client.get(f"/api/processes/{pid}/gamut?levels=5")
g = r.json()
ok &= check(
    "工艺色域采样与非凸三角面",
    r.status_code == 200
    and len(g["xy_points"]) == 5**4
    and g.get("grid", {}).get("channels") == 4
    and bool(g.get("surface", {}).get("triangles")),
)

# 2. 批量配方预测 + K-流形 + 实测验证闭环 + 正查
r = client.post(
    "/api/recipes/predict",
    json={
        "process_id": pid,
        "targets": [
            {"label": "专色红", "lab": [50.0, 20.0, 5.0]},
            {"label": "青", "lab": [50.0, -20.0, -25.0]},
        ],
        "tolerance": 2.0,
        "tac_limit": 280.0,
        "gcr_strategy": "medium",
    },
)
data = r.json()
ok &= check(
    "批量配方预测（TAC/GCR）",
    r.status_code == 200 and len(data["results"]) == 2 and all(x["converged"] for x in data["results"]),
    f"总预测={data['total_predictions']} 耗时={data['elapsed_ms']}ms",
)

r = client.post(
    "/api/recipes/k-manifold",
    json={"process_id": pid, "lab": [50.0, 0.0, 0.0], "tac_limit": 280.0, "tolerance": 1.5},
)
ok &= check(
    "1D K-流形扫描",
    r.status_code == 200 and r.json().get("feasible_count", 0) >= 8,
    f"feasible={r.json().get('feasible_count')}",
)

records = client.get("/api/recipes", params={"process_id": pid}).json()
rid = next(x["id"] for x in records if x["label"] == "专色红")
pred = next(x for x in records if x["id"] == rid)["predicted_lab"]
r = client.post(
    "/api/recipes/verify",
    json={"recipe_id": rid, "measured_lab": [pred[0] + 3.0, pred[1] - 2.0, pred[2] + 1.5]},
)
v = r.json()
ok &= check(
    "实测验证闭环",
    r.status_code == 200 and v["improved"] and v["delta_e_corrected"] < v["delta_e_measured"],
    f"实测ΔE={v['delta_e_measured']} 修正后={v['delta_e_corrected']}",
)

r = client.get(f"/api/recipes/{rid}/export?format=md")
ok &= check("配方单导出", r.status_code == 200 and "分色值（设备值）" in r.text)

r = client.post("/api/recipes/forward", json={"process_id": pid, "values": [0, 100, 100, 0]})
ok &= check(
    "CMYK→LAB 正查",
    r.status_code == 200 and r.json()["hex"].startswith("#"),
    f"{r.json()['lab']} {r.json()['hex']}",
)

# 3. M2 / V0.15 现代色貌（含 D4 lab_d50）、GMA 对比、跨媒介软打样与 .cube LUT
r = client.post(
    "/api/engine/appearance",
    json={"rgb": [1.0, 1.0, 1.0], "rgb_space": "srgb", "src_vc": "display_srgb_d65", "dst_vc": "print_booth_d50"},
)
app_white = r.json() if r.status_code == 200 else {}
ok &= check(
    "M2/V0.15 色貌评估返回 lab_d50（sRGB 白点≈[100,0,0]）",
    r.status_code == 200
    and isinstance(app_white.get("lab_d50"), list)
    and abs(app_white["lab_d50"][0] - 100.0) < 0.5
    and abs(app_white["lab_d50"][1]) < 0.5
    and abs(app_white["lab_d50"][2]) < 0.5,
    str(app_white.get("lab_d50")),
)

r = client.post("/api/engine/gma/compare", json={"process_id": pid, "probe_space": "dci-p3"})
ok &= check(
    "M2 四种感知 GMA 对比",
    r.status_code == 200 and len(r.json().get("methods", {})) == 4,
)

buf = io.BytesIO()
Image.new("RGB", (32, 32), (180, 130, 85)).save(buf, format="PNG")
b64 = base64.b64encode(buf.getvalue()).decode()

r = client.post(
    "/api/engine/softproof",
    json={"image_b64": b64, "process_id": pid, "gma": "cam16_ucs", "grid_size": 9, "tac_limit": 280.0},
)
sp = r.json() if r.status_code == 200 else {}
ok &= check(
    "M2 跨媒介软打样与分色",
    r.status_code == 200 and sp.get("output_mode") == "CMYK" and sp.get("preview_b64", "").startswith("data:image/png"),
)

r = client.post(
    "/api/engine/devicelink/cube",
    json={"process_id": pid, "src_space": "srgb", "gma": "cam16_ucs", "grid_size": 9, "download": False},
)
ok &= check(
    "M2 导出 .cube 3D LUT",
    r.status_code == 200 and "LUT_3D_SIZE 9" in r.json().get("cube_text", ""),
)

# 4. 图像预检 + 传统转换 + 色彩工具接口
r = client.post("/api/files/preflight", json={"image_b64": b64, "filename": "e2e.png"})
rep = r.json()
ok &= check("图像预检（无嵌入 ICC → warn）", r.status_code == 200 and rep["status"] == "warn" and rep["size"] == [32, 32])

r = client.post("/api/files/convert", json={"image_b64": b64, "process_id": pid, "intent": "relative_colorimetric"})
c = r.json()
ok &= check("ICC 转换（CMYK TIFF）", r.status_code == 200 and c["output_mode"] == "CMYK" and c["file_format"] == "TIFF")

r = client.post("/api/delta-e/lab", json={"lab1": [50, 20, 5], "lab2": [52, 18, 7]})
ok &= check("LAB 色差", r.status_code == 200 and r.json()["delta_e"] > 0)
r = client.get("/api/visualization/gamut", params={"spaces": "srgb,dci-p3"})
ok &= check("色域可视化", r.status_code == 200 and "gamut_polygons" in r.json())

# 5. M3 飞轮校准 + 主动采样 + 重置
cal_form = client.post("/api/qc/calibration/form", params={"process_id": pid, "dpi": 300}).json()
ok &= check(
    "28 块校准样张生成",
    len(cal_form.get("patches", [])) == 28 and "CMYK_C" in cal_form.get("reference", {}).get("reference_cgats", ""),
)
ref_cgats = cal_form["reference"]["reference_cgats"]
r = client.post(
    "/api/engine/flywheel/fit",
    json={"process_id": pid, "cgats_text": ref_cgats, "residual_mode": "gpr", "merge_existing": False},
)
fw = r.json() if r.status_code == 200 else {}
ok &= check(
    "M3 飞轮拟合（28 块 CGATS）",
    r.status_code == 200 and fw.get("active") is True and fw.get("version") >= 1,
    f"v{fw.get('version')} n={fw.get('n_unique')}",
)

r = client.post(f"/api/engine/flywheel/{pid}/active-patches", json={"n_patches": 8, "tac_limit": 280.0})
ok &= check(
    "M3 Kriging Believer 主动采样",
    r.status_code == 200 and r.json().get("count") == 8,
)

r = client.delete(f"/api/engine/flywheel/{pid}")
ok &= check("M3 飞轮重置", r.status_code == 200 and r.json().get("reset") is True)

# 6. 显示器档案 + 屏幕测量 + 特征化 + 软打样门禁
_today = _date.today().isoformat()
r = client.post(
    "/api/displays",
    json={
        "name": "E2E 显示器",
        "is_active": True,
        "targets": {"white_point": "D50", "luminance_cd_m2": 120, "contrast_ratio": 1000},
        "calibration": {
            "calibrated_at": _today,
            "valid_months": 6,
            "calibrator": "i1Display Pro",
            "profile_name": "e2e-display.icc",
        },
    },
)
disp = r.json()
ok &= check("显示器档案创建", r.status_code == 200 and disp["status"]["status"] == "ok")
r = client.get("/api/displays/active-status")
ok &= check("显示器软打样门禁可信", r.status_code == 200 and r.json()["calibrated"] is True)

E2E_DISPLAY_CGATS = b"""CGATS.17
NUMBER_OF_FIELDS 4
NUMBER_OF_SETS 2
BEGIN_DATA_FORMAT
SAMPLE_NAME XYZ_X XYZ_Y XYZ_Z
END_DATA_FORMAT
BEGIN_DATA
White 95.05 100.0 108.90
Black 0.0100 0.0100 0.0100
END_DATA
"""
r = client.post(
    f"/api/displays/{disp['id']}/measurements",
    params={"filename": "e2e-screen.cgats", "white_luminance_cd_m2": 120},
    content=E2E_DISPLAY_CGATS,
    headers={"Content-Type": "text/plain"},
)
ok &= check("屏幕测量导入", r.status_code == 200 and r.json()["measurement"]["xyz_patches"] == 2)
r = client.get(f"/api/displays/{disp['id']}/measurements/latest")
ok &= check(
    "屏幕测量原样导出（sha256 一致）",
    r.status_code == 200
    and r.content == E2E_DISPLAY_CGATS
    and r.headers.get("x-content-sha256") == hashlib.sha256(E2E_DISPLAY_CGATS).hexdigest()[:16],
)
client.delete(f"/api/displays/{disp['id']}")

# 7. 光谱条件 + CxF3 专色核验 + 2AFC 主观盲评 + 测量会话可靠性
r = client.get("/api/spectral/conditions", params={"include_spd": "true"})
ok &= check(
    "CIE 15:2018 光谱照明体目录",
    r.status_code == 200 and len(r.json().get("conditions", [])) >= 10,
)

cxf_sample = b"""<?xml version="1.0" encoding="UTF-8"?>
<CxF><Resources><ObjectCollection>
  <Object Name="E2E Brand Red" Id="s1"><ColorValues><ColorCIELab><L>48</L><A>62</A><B>45</B></ColorCIELab></ColorValues></Object>
</ObjectCollection></Resources></CxF>"""
r = client.post(
    "/api/files/spot-check/cxf",
    params={"process_id": pid, "filename": "e2e.cxf", "tolerance": "2.5"},
    content=cxf_sample,
    headers={"Content-Type": "application/xml"},
)
ok &= check("CxF3 专色色域核验", r.status_code == 200 and r.json().get("summary", {}).get("total") == 1)

r = client.post(
    "/api/qc/preferences/2afc",
    json={"method_a": "cam16_ucs", "method_b": "sgck", "winner": "a", "scene_type": "portrait", "process_id": pid},
)
ok &= check("2AFC 盲评投票与 Bradley–Terry 排名", r.status_code == 200 and r.json().get("ranking", {}).get("total_trials", 0) >= 1)
client.delete("/api/qc/preferences/2afc", params={"process_id": pid})


def _spectral_text() -> bytes:
    fields = "\t".join(["SampleID", "SAMPLE_NAME"] + [f"nm{w}" for w in range(380, 731, 10)])

    def row(label, base):
        vals = [round(min(1.0, base + 0.35 / (1 + math.exp(-(w - 520) / 40))), 4) for w in range(380, 731, 10)]
        return f"1\t{label}\t" + "\t".join(str(v) for v in vals)

    head = (
        'INSTRUMENTATION\t"Eye-One Pro"\n'
        'ILLUMINATION_NAME\t"D50"\n'
        'OBSERVER_ANGLE\t"2"\n'
        "NUMBER_OF_FIELDS\t38\n"
        "BEGIN_DATA_FORMAT\n" + fields + "\nEND_DATA_FORMAT\n"
        "NUMBER_OF_SETS\t2\nBEGIN_DATA\n"
    )
    return (head + row("A1", 0.05) + "\n" + row("A2", 0.02) + "\nEND_DATA\n").encode("utf-8")


r = client.post(
    "/api/qc/measurements/import",
    params={"filename": "e2e_v1.txt", "instrument": "E2E-Probe", "condition": "M1", "calibrated_at": "2026-01-01T08:00:00", "repeat_mode": "single", "process_id": pid},
    content=_spectral_text(),
    headers={"Content-Type": "application/octet-stream"},
)
qc_sid = r.json()["session"]["id"]
r2 = client.post(
    "/api/qc/measurements/import",
    params={"filename": "e2e_v2.txt", "session_id": qc_sid, "repeat_mode": "repeat"},
    content=_spectral_text(),
    headers={"Content-Type": "application/octet-stream"},
)
ok &= check("测量复测配对 → verified", r2.status_code == 200 and r2.json()["session"]["stats"]["verified"] == 2)
client.delete("/api/qc/measurements", params={"session_id": qc_sid})

# 8. 归档/恢复/永久清理 + 完整性报告与备份验真
r = client.post(f"/api/processes/{pid}/archive", json={"reason": "E2E 归档验证", "actor": "E2E"})
ok &= check("工艺显式归档", r.status_code == 200 and bool(process_payload(r).get("archived_at")))
r = client.post("/api/recipes/predict", json={"process_id": pid, "targets": [{"label": "归档写", "lab": [50, 20, 5]}]})
ok &= check("归档工艺写操作 409", r.status_code == 409 and r.json().get("detail", {}).get("code") == "PROCESS_ARCHIVED")
r = client.post(f"/api/processes/{pid}/restore")
ok &= check("工艺恢复", r.status_code == 200 and not r.json().get("archived_at"))

r = client.get("/api/integrity/report")
ok &= check("完整性报告", r.status_code == 200 and isinstance(r.json(), dict))
r_bak = client.get("/api/integrity/backup")
ok &= check(
    "数据快照备份与验真",
    r_bak.status_code == 200
    and client.post("/api/integrity/backup/verify", content=r_bak.content, headers={"Content-Type": "application/zip"}).json().get("valid") is True,
)

# 清理主工艺（先归档再永久清理）
ok &= cleanup_process(pid, "E2E 主工艺")
r = client.get("/api/recipes", params={"process_id": pid})
ok &= check("配方记录清理", r.status_code == 200 and r.json() == [])

print()
print("E2E ALL OK" if ok else "E2E HAS FAILURES")
sys.exit(0 if ok else 1)
