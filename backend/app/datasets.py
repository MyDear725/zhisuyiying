"""多数据集注册表：人体部位目录、数据集导入配置（spec）、按数据集划分的存储路径。

概念
  catalog   config/catalog.json：人体部位与数据集信息（首页“人体部位导航”的数据来源）。
  spec      一个数据集的导入配置（结构同 config/dataset_config.json），决定格式适配器、标签、
            训练目标、切面、切片筛选、分组、检索与评分参数。来源有两种：
              1. catalog 条目的 "spec" 字段指向 config/ 下的文件（随源码发布）；
              2. 教师通过 POST /api/admin/datasets 注册，保存在数据库 dataset_specs 表。
  安装      某数据集已运行 scripts/init_data.py --dataset <id> 导入，数据库中存在该数据集的病例。

存储：默认数据集（spec 中 "storage": "legacy"）沿用 data/raw、data/derived；
其他数据集使用 data/raw/<id>、data/derived/<id>，互不覆盖。病例编号在全部数据集中必须唯一。
"""
from __future__ import annotations

import copy
import json
import re
import sqlite3
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from .config import PROJECT_ROOT, Settings

DEFAULT_DATASET_ID = "msd_task04_hippocampus"
CONFIG_DIR = PROJECT_ROOT / "config"
ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
PLANES = ("sagittal", "coronal", "axial")

# 新注册的数据集缺省字段时使用的通用默认值
SPEC_DEFAULTS: dict = {
    "format": "msd",
    "slice_selection": {"min_area_px": 40, "min_fraction_of_max": 0.5, "targets_per_case": 3, "min_target_spacing": 2},
    "split": {"seed": 20261105, "reference": 0.6, "practice": 0.25, "eval": 0.15,
              "note": "按影像文件随机分组；未提供受试者映射时，分组不保证受试者独立，分数仅为功能演示。"},
    "retrieval": {"method_id": "intensity_hog_cosine_v1", "resize_hw": [32, 48], "hog_orientations": 9,
                  "hog_pixels_per_cell": [8, 8], "hog_cells_per_block": [2, 2], "weight_intensity": 0.5,
                  "weight_hog": 0.5, "top_k": 4},
    "scoring": {"boundary_tolerance_px": 1.5, "mistake_dice_threshold": 0.7},
}


class SpecError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors


# ------------------------------------------------------------------ catalog

def catalog_path() -> Path:
    return CONFIG_DIR / "catalog.json"


@lru_cache(maxsize=4)
def _catalog_cached(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def catalog() -> dict:
    p = catalog_path()
    if not p.is_file():
        return {"regions": [], "datasets": []}
    return _catalog_cached(str(p), p.stat().st_mtime)


def catalog_entry(ds_id: str) -> dict | None:
    return next((d for d in catalog()["datasets"] if d["id"] == ds_id), None)


# ------------------------------------------------------------------ spec

@lru_cache(maxsize=32)
def _spec_file_cached(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _registered_spec(conn: sqlite3.Connection | None, ds_id: str) -> dict | None:
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT spec_json FROM dataset_specs WHERE id=?", (ds_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return json.loads(row["spec_json"] if isinstance(row, sqlite3.Row) else row[0]) if row else None


def spec_file(settings: Settings, ds_id: str) -> Path | None:
    if ds_id == "uploaded_brain":
        return CONFIG_DIR / "datasets" / "uploaded_brain.json"
    if ds_id == DEFAULT_DATASET_ID:
        return settings.config_path  # 可用 ZSYY_CONFIG_PATH 覆盖
    entry = catalog_entry(ds_id)
    if entry and entry.get("spec"):
        p = (CONFIG_DIR / entry["spec"]).resolve()
        if CONFIG_DIR.resolve() in p.parents and p.is_file():
            return p
    return None


def load_spec(settings: Settings, ds_id: str, conn: sqlite3.Connection | None = None) -> dict:
    p = spec_file(settings, ds_id)
    if p is not None:
        spec = _spec_file_cached(str(p), p.stat().st_mtime)
    else:
        spec = _registered_spec(conn, ds_id)
        if spec is None:
            raise KeyError(f"数据集 {ds_id} 没有导入配置（spec）")
    spec = dict(spec)
    spec.setdefault("id", ds_id)
    return spec


def settings_for(settings: Settings, ds_id: str, conn: sqlite3.Connection | None = None) -> Settings:
    """返回指向某个数据集存储目录与配置的 Settings（数据库仍为同一个）。"""
    if not ds_id or ds_id == settings.dataset_id:
        return settings
    if not ID_RE.match(ds_id):
        raise KeyError(f"非法数据集编号：{ds_id!r}")
    p = spec_file(settings, ds_id)
    if p is None:
        # 通过接口注册的数据集：把 spec 物化为数据目录下的文件，使流水线与在线服务读取同一份配置
        p = settings.data_dir / "specs" / f"{ds_id}.json"
        spec = _registered_spec(conn, ds_id)
        if spec is not None:
            p.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(spec, ensure_ascii=False, indent=2)
            if not p.is_file() or p.read_text(encoding="utf-8") != text:
                p.write_text(text, encoding="utf-8")
        elif not p.is_file():  # 无数据库连接时使用已物化的配置文件
            raise KeyError(f"数据集 {ds_id} 没有导入配置（spec）")
    spec = _spec_file_cached(str(p), p.stat().st_mtime)
    layout = "" if spec.get("storage") == "legacy" else ds_id
    return replace(settings, config_path=p, layout=layout, dataset_id=ds_id)


def default_settings(settings: Settings) -> Settings:
    return replace(settings, layout="", dataset_id=DEFAULT_DATASET_ID)


def validate_spec(raw: dict) -> dict:
    """校验并补全数据集 spec；返回补全后的副本，错误时抛出 SpecError（列出全部问题）。"""
    from .adapters import ADAPTERS
    errs: list[str] = []
    if not isinstance(raw, dict):
        raise SpecError(["spec 必须是 JSON 对象"])
    spec = copy.deepcopy(raw)
    for k, v in SPEC_DEFAULTS.items():
        if k not in spec:
            spec[k] = copy.deepcopy(v)
        elif isinstance(v, dict) and isinstance(spec[k], dict):
            spec[k] = {**v, **spec[k]}
    sid = spec.get("id")
    if not isinstance(sid, str) or not ID_RE.match(sid):
        errs.append("id 必须为 3–48 位小写字母、数字或下划线，且以字母开头")
    if spec.get("format") not in ADAPTERS:
        errs.append(f"format 必须是已注册的适配器之一：{sorted(ADAPTERS)}")
    ds = spec.get("dataset")
    if not isinstance(ds, dict):
        errs.append("缺少 dataset 对象")
        ds = {}
    if not ds.get("name"):
        errs.append("dataset.name 不能为空")
    allowed = ds.get("allowed_label_values")
    if not (isinstance(allowed, list) and allowed and all(isinstance(x, int) and 0 <= x < 256 for x in allowed) and 0 in allowed):
        errs.append("dataset.allowed_label_values 必须是包含 0 的整数列表（0–255）")
        allowed = [0]
    names = ds.get("label_names")
    if not isinstance(names, dict) or not all(str(x) in names for x in allowed):
        errs.append("dataset.label_names 必须为每个允许的标签值提供名称")
    if spec.get("format") == "msd" and not (ds.get("url") or ds.get("local_archive")):
        errs.append("msd 格式需要 dataset.url（下载地址）或 dataset.local_archive（本地数据包）")
    if spec.get("format") == "msd" and not ds.get("root_dir_in_archive"):
        errs.append("msd 格式需要 dataset.root_dir_in_archive（数据包内的根目录名）")
    if spec.get("format") == "nifti_folder" and not ds.get("local_dir"):
        errs.append("nifti_folder 格式需要 dataset.local_dir（包含 imagesTr/ 与 labelsTr/ 的目录）")
    if not ds.get("license"):
        errs.append("dataset.license 不能为空（请注明数据许可）")
    tt = spec.get("training_target")
    if not isinstance(tt, dict) or not tt.get("id") or not tt.get("name"):
        errs.append("training_target 需要 id 与 name")
        tt = {}
    fg = tt.get("foreground_labels")
    if not (isinstance(fg, list) and fg and all(isinstance(x, int) and x in allowed and x != 0 for x in fg)):
        errs.append("training_target.foreground_labels 必须是非空列表，且只包含允许的非 0 标签值")
    tt.setdefault("description", f"数据集标签 {fg} 合并为同一前景" if isinstance(fg, list) else "")
    if spec.get("plane") not in PLANES:
        errs.append(f"plane 必须是 {list(PLANES)} 之一")
    sp = spec["split"]
    try:
        if abs(float(sp["reference"]) + float(sp["practice"]) + float(sp["eval"]) - 1.0) > 1e-6:
            errs.append("split.reference + practice + eval 之和必须为 1")
    except (KeyError, TypeError, ValueError):
        errs.append("split 需要数值字段 reference / practice / eval")
    if spec.get("storage") == "legacy" and sid != DEFAULT_DATASET_ID:
        errs.append("只有默认数据集可以使用 storage = legacy")
    if errs:
        raise SpecError(errs)
    return spec


# ------------------------------------------------------------------ 状态汇总

def installed_counts(conn: sqlite3.Connection) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in conn.execute(
            "SELECT c.dataset_id, COUNT(*) AS n_cases, SUM(c.split='reference') AS n_reference,"
            " (SELECT COUNT(*) FROM exercises e JOIN cases c2 ON c2.case_id=e.case_id"
            "   WHERE c2.dataset_id=c.dataset_id AND e.status='published') AS n_exercises"
            " FROM cases c GROUP BY c.dataset_id"):
        out[r["dataset_id"]] = {"n_cases": r["n_cases"], "n_reference": r["n_reference"] or 0,
                                "n_exercises": r["n_exercises"] or 0}
    return out


def list_datasets(conn: sqlite3.Connection, settings: Settings) -> dict:
    cat = catalog()
    counts = installed_counts(conn)
    regs = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM dataset_specs")}
    out = []
    seen = set()
    for d in cat["datasets"]:
        seen.add(d["id"])
        out.append(_describe(settings, d, counts.get(d["id"]), d["id"] in regs or spec_file(settings, d["id"]) is not None))
    for rid, r in regs.items():
        if rid in seen:
            continue
        spec = json.loads(r["spec_json"])
        entry = {"id": rid, "region": r["region"] or "other", "organ": r["organ"] or spec["training_target"]["name"],
                 "organ_en": r["organ_en"] or "", "name": spec["dataset"]["name"],
                 "modality": spec["dataset"].get("modality", ""), "task": spec["training_target"]["name"],
                 "license": spec["dataset"].get("license", ""), "url": spec["dataset"].get("url"),
                 "accent": r["accent"] or "#8E9AAF", "description": r["description"] or "",
                 "registered_at": r["registered_at"], "source": "registered"}
        out.append(_describe(settings, entry, counts.get(rid), True))
    regions = list(cat["regions"])
    if any(x["region"] == "other" for x in out) and not any(r["id"] == "other" for r in regions):
        regions.append({"id": "other", "name": "其他", "name_en": "Other"})
    return {"regions": regions, "datasets": out, "default": DEFAULT_DATASET_ID}


def _describe(settings: Settings, entry: dict, counts: dict | None, has_spec: bool) -> dict:
    d = {k: v for k, v in entry.items() if k != "spec"}
    d.setdefault("source", "catalog")
    if counts:
        d["status"] = "installed"
        d.update(counts)
    elif has_spec:
        d["status"] = "ready"
    else:
        d["status"] = "catalog"
    d["status_zh"] = {"installed": "已接入", "ready": "配置就绪，未导入", "catalog": "未接入（需编写导入配置）"}[d["status"]]
    d["install_command"] = (None if d["status"] == "installed" else
                            ("python scripts/init_data.py" if d["id"] == DEFAULT_DATASET_ID
                             else f"python scripts/init_data.py --dataset {d['id']}") if has_spec else None)
    return d
