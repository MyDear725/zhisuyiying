"""Local, user-defined MRI datasets for the imaging workbench."""
import json
import re
from typing import Literal
from uuid import uuid4

import nibabel as nib
import numpy as np
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from . import db, imaging_workspace as ws, sample_surfaces, store, target_volume
from .imaging import PLANES, extract_slice, pack_label_layers
from .segmentation_methods import ours_medsam2


class DatasetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    series: str = Field(default="MRI", min_length=1, max_length=100)
    region: Literal["head", "thorax", "abdomen", "pelvis", "other"] | None = None
    labels: dict[str, str] = Field(min_length=1, max_length=65536)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)


def _task(row):
    tid = row["task_id"]
    task = {
        "task_id": tid, "name": row["name"], "series": row["series"], "labels": json.loads(row["labels_json"]),
        "compatible_datasets": [tid], "private": True, "modality": "MRI", "protocol": "exclusive",
        "label_schema_id": tid + "_v1", "plane": "axial", "methods": ["seeded_region_growing"],
        "source": "", "license": "私有数据", "coordinate_system": "RAS+",
        "reference_scope": "用户可为每个样本配对独立参考标签。", "require_task_reference": True,
    }
    pediatric_brain = ours_medsam2.supports(task)
    region = row["region"] if "region" in row.keys() else None
    task["region"] = region or ("head" if pediatric_brain else "other")
    sequence = re.sub(r"[\s_-]+", "", task["series"]).upper()
    task["ours_t1"] = pediatric_brain and sequence in {"T1", "T1W", "T1WI", "T1MRI", "MRIT1", "T1加权"}
    if pediatric_brain:
        task["methods"].insert(0, ours_medsam2.METHOD)
    return task


def tasks(conn):
    return [_task(r) for r in conn.execute("SELECT * FROM imaging_private_datasets ORDER BY rowid")]


def find_task(conn, task_id):
    row = conn.execute("SELECT * FROM imaging_private_datasets WHERE task_id=?", (task_id,)).fetchone()
    return _task(row) if row else None


def require_task(conn, task_id):
    task = find_task(conn, task_id)
    if not task:
        ws.fail(404, "未找到私有数据集")
    return task


# The newest version is also the editor's resume point after a completed version is reopened.
_SAMPLES = """
    SELECT c.dataset_id AS task_id, c.case_id, c.image_file AS name, c.label_file != '' AS has_reference,
           v.id AS label_version_id, v.revision,
           CASE WHEN v.id IS NULL THEN 'unstarted'
                WHEN v.completed THEN 'completed' ELSE 'in_progress' END AS status
    FROM cases c
    JOIN imaging_private_datasets d ON d.task_id=c.dataset_id
    LEFT JOIN imaging_versions v ON v.id=(
        SELECT id FROM imaging_versions WHERE case_id=c.case_id AND task_id=c.dataset_id ORDER BY id DESC LIMIT 1
    )
"""


def summaries(conn, task_id=None):
    query = f"""SELECT d.*, MIN(s.case_id) AS cover_case_id, COUNT(s.case_id) AS sample_count,
                       COUNT(*) FILTER (WHERE s.status='completed') AS completed_count,
                       COUNT(*) FILTER (WHERE s.status='in_progress') AS in_progress_count
                FROM imaging_private_datasets d LEFT JOIN ({_SAMPLES}) s ON d.task_id=s.task_id"""
    args = ()
    if task_id is not None:
        query += " WHERE d.task_id=?"
        args = (task_id,)
    query += " GROUP BY d.task_id ORDER BY d.rowid DESC"
    return [_task(r) | {k: r[k] for k in ("created_at", "cover_case_id", "sample_count", "completed_count", "in_progress_count")}
            for r in conn.execute(query, args)]


def _sample(row, profiles=None):
    sample = dict(row) | {"has_reference": bool(row["has_reference"])}
    profile = (profiles or {}).get(row["case_id"], {})
    if isinstance(profile, dict) and profile.get("sequence") == "T1":
        group = ours_medsam2.age_group(profile.get("age_months"))
        if group:
            sample.update(age_months=profile["age_months"], weight_group=group)
    return sample


def register(conn, body):
    labels = {"0": "背景"}
    for key, name in body.labels.items():
        if not re.fullmatch(r"0|[1-9][0-9]{0,4}", key) or int(key) > 65535:
            ws.fail(422, "类别编号须为 0 至 65535 的整数，0 表示背景")
        if not 1 <= len(name.strip()) <= 100:
            ws.fail(422, "每个类别须有 1 至 100 字的名称")
        labels[key] = name.strip()
    if len(labels) < 2:
        ws.fail(422, "至少需要一个非背景类别")
    identity = ["private_dataset", body.name, body.series, labels]
    if body.region is not None:  # Preserve receipts created before body regions were introduced.
        identity.append(body.region)
    sig = ws.signature(identity)
    with ws.write(conn):
        if body.request_id:
            previous = ws.replay(conn, body.request_id, sig)
            if previous:
                return summaries(conn, previous["task_id"])[0]
        tid = "private_" + uuid4().hex
        conn.execute("INSERT INTO imaging_private_datasets(task_id,name,series,labels_json,region,created_at) VALUES(?,?,?,?,?,?)",
                     (tid, body.name, body.series, json.dumps(labels, ensure_ascii=False), body.region, db.now_iso()))
        if body.request_id:
            ws.record(conn, body.request_id, sig, {"task_id": tid})
        return summaries(conn, tid)[0]


def mount(admin, conn_dep, settings_dep):
    router = APIRouter(prefix="/imaging/private-datasets")

    @router.get("")
    def catalog(conn=Depends(conn_dep)):
        return {"datasets": summaries(conn)}

    @router.get("/templates/ours")
    def infant_template():
        return {"labels": ours_medsam2.LABELS, "ages": ours_medsam2.AGES}

    @router.post("")
    def create(body: DatasetInput, conn=Depends(conn_dep)):
        return register(conn, body)

    @router.get("/{task_id}")
    def detail(task_id: str, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        matching = summaries(conn, task_id)
        if not matching:
            ws.fail(404, "未找到私有数据集")
        rows = conn.execute(_SAMPLES + " WHERE c.dataset_id=? ORDER BY c.rowid", (task_id,))
        profiles = ours_medsam2.sample_index(settings, task_id, conn) if matching[0]["ours_t1"] else {}
        return matching[0] | {"cases": [_sample(row, profiles) for row in rows]}

    @router.post("/{task_id}/samples")
    def add_sample(task_id: str, image: UploadFile = File(...), reference: UploadFile | None = File(None),
                   name: str | None = Form(None, max_length=160),
                   age_months: str | None = Form(None, max_length=3),
                   request_id: str = Form(..., min_length=1, max_length=128),
                   conn=Depends(conn_dep), settings=Depends(settings_dep)):
        task = require_task(conn, task_id)
        months = None
        if task["ours_t1"]:
            if not age_months or not re.fullmatch(r"[0-9]{1,2}", age_months):
                ws.fail(422, "请填写扫描时的整数月龄（6–24 月）")
            months = int(age_months)
            if not ours_medsam2.age_group(months):
                ws.fail(422, "Ours 当前支持 6–24 月龄的 T1 影像")
        elif age_months is not None:
            ws.fail(422, "请先选择 Ours 婴幼儿脑 T1 预设，核对影像序列与 26 类标签")
        meta = target_volume.register(image, task, conn, settings, reference=reference,
                                      sample_name=(name or "").strip(), request_id=request_id, age_months=months)
        profiles = ours_medsam2.sample_index(settings, task_id, conn) if months is not None else {}
        return _sample(conn.execute(_SAMPLES + " WHERE c.case_id=?", (meta["case_id"],)).fetchone(), profiles)

    @router.get("/{task_id}/samples/{case_id}/reference")
    def reference_slice(task_id: str, case_id: str, plane: Literal["axial", "coronal", "sagittal"],
                        slice_index: int, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        row = conn.execute(_SAMPLES + " WHERE c.dataset_id=? AND c.case_id=?", (task_id, case_id)).fetchone()
        if not row or not row["has_reference"]:
            ws.fail(404, "样本没有配对参考标签")
        ref = nib.load(settings.data_dir / "evaluation" / task_id / (case_id + ".nii.gz"))
        axis = PLANES[plane].fixed_axis
        if not 0 <= slice_index < ref.shape[axis]:
            ws.fail(422, "切片索引超出参考标签范围")
        key = [slice(None)] * 3
        key[axis] = slice(slice_index, slice_index + 1)
        layer = extract_slice(ref.dataobj[tuple(key)], plane, 0)
        return {"plane": plane, "slice_index": slice_index, "height": layer.shape[0], "width": layer.shape[1],
                "label_layers": pack_label_layers(layer)}

    @router.get("/{task_id}/samples/{case_id}/surface")
    def surface(task_id: str, case_id: str, source: Literal["image", "reference", "version"], response: Response,
                version_id: int | None = Query(default=None, ge=1),
                level: float | None = Query(default=None, ge=0, le=100),
                conn=Depends(conn_dep), settings=Depends(settings_dep)):
        row = conn.execute("""SELECT c.affine_json, c.label_file, c.p_low, c.p_high
                              FROM cases c JOIN imaging_private_datasets d ON d.task_id=c.dataset_id
                              WHERE c.dataset_id=? AND c.case_id=?""", (task_id, case_id)).fetchone()
        if not row:
            ws.fail(404, "未找到数据集中的样本")
        if (source == "version") != (version_id is not None):
            ws.fail(422, "仅标注版本表面需要 version_id")
        if source != "image" and level is not None:
            ws.fail(422, "灰度阈值仅用于原图表面")
        revision = None
        if source == "version":
            version = ws.version(conn, version_id)
            if version["task_id"] != task_id or version["case_id"] != case_id:
                ws.fail(404, "未找到样本的标注版本")
            revision = version["revision"]
        if source == "reference" and not row["label_file"]:
            ws.fail(404, "样本没有配对参考标签")
        affine = np.asarray(json.loads(row["affine_json"]), dtype=float)
        with sample_surfaces.surface_slots:
            if source == "image":
                level = sample_surfaces.DEFAULT_LEVEL if level is None else level
                try:
                    case = store.load_image_case(case_id, settings.data_dir / "derived" / task_id / "cases")
                except FileNotFoundError:
                    ws.fail(404, "未找到样本的原图文件")
                if case.meta["dataset_id"] != task_id:
                    ws.fail(404, "未找到数据集中的影像")
                meshes = sample_surfaces.image_meshes(case.image, affine, row["p_low"], row["p_high"], level)
            else:
                if source == "reference":
                    path = settings.data_dir / "evaluation" / task_id / (case_id + ".nii.gz")
                    if not path.is_file():
                        ws.fail(404, "未找到样本的参考标签文件")
                    arrays = {0: np.asanyarray(nib.load(path).dataobj)}
                else:
                    arrays = ws.volume(conn, version_id, revision)
                meshes = sample_surfaces.label_meshes(arrays, affine)
        response.headers["Cache-Control"] = "private, no-store"
        return {"source": source, "level": level, "version_id": version_id, "revision": revision,
                "coordinate_system": "RAS", "units": "mm", "meshes": meshes}

    admin.include_router(router)
