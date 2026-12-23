"""Multi-organ annotation API. Only the scoring endpoint has access to reference labels."""

import json
import threading
import time
from typing import Literal

import numpy as np
from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from . import db, imaging_workspace as ws, manual_drawing, sample_surfaces
from .imaging import PLANES, encode_mask, n_slices, extract_slice, normalize_intensity, pack_label_layers
from .method_registry import task_for
from .services import ServiceError
from .review_agent.slice_context import describe_slice
from .store import load_image_case

Plane = Literal["axial", "coronal", "sagittal"]
_engine_lock = threading.Lock()


class ManualDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    task_id: str
    request_id: str = Field(min_length=1, max_length=128)


class WholeVolumeRun(ManualDraft):
    method_id: str


class BrushPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    bbox: list[int] = Field(min_length=4, max_length=4)
    mask: str


class ManualEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(ge=0)
    plane: Plane
    slice_index: int = Field(ge=0)
    label_value: int = Field(gt=0)
    request_id: str = Field(min_length=1, max_length=128)
    manual_add: BrushPatch | None = None
    manual_remove: BrushPatch | None = None


class Run(WholeVolumeRun):
    model_config = ConfigDict(extra="ignore")
    prompt: dict = Field(default_factory=dict)


class ReviewFrame(BaseModel):
    case_id: str
    task_id: str
    label_version_id: int
    expected_revision: int = Field(ge=0)
    plane: Plane
    slice_index: int = Field(ge=0)
    label_value: int = Field(gt=0)
    consent_external: bool = Field(default=False, strict=True)


class SliceQuestion(ReviewFrame):
    message: str = Field(min_length=1, max_length=240)
    box: list[int] | None = Field(default=None, min_length=4, max_length=4)
    preview_id: str | None = None
    previous_advice: str | None = Field(default=None, max_length=2000)


class Preview(ReviewFrame):
    box: list[int] = Field(min_length=4, max_length=4)
    intent: Literal["add", "remove", "reshape"]
    edit_goal: Literal["widen", "remove_component"] | None = None
    mode: Literal["local", "vision"] = "local"
    source_edit_id: str | None = None


def case_task(conn, case_id, task_id):
    task = task_for(task_id, conn)
    row = conn.execute("SELECT dataset_id FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if not row:
        ws.fail(404, "病例不存在")
    if row[0] not in task["compatible_datasets"]:
        ws.fail(422, "病例与所选数据任务不一致")
    return task


def check_value(task, value):
    if int(value) <= 0 or str(value) not in {str(k) for k in task["labels"]}:
        ws.fail(422, "类别不属于当前任务")


def display_layers(arrays, plane, index):
    """Pack each visible label separately to preserve high IDs and channel overlap."""
    if 0 in arrays:
        return pack_label_layers(extract_slice(arrays[0], plane, index))
    masks = ((key, extract_slice(channel, plane, index)) for key, channel in sorted(arrays.items()))
    return {str(key): encode_mask(np.packbits(mask, bitorder="little")) for key, mask in masks if mask.any()}


def slice_context(case, version, task, plane, index, value):
    # A user-defined dataset name can contain identifiers. The same context may
    # accompany rendered views when the user consents to a single model call.
    if task.get("private"):
        task = task | {"name": "私有 MRI"}
    return describe_slice(task, value, plane, index, n_slices(case.image.shape, plane),
                          dataset_id=case.meta.get("dataset_id"), method_id=version["method_id"] if version else None)


def scope_mask(coverage, case, plane, index, value):
    hw = case.slice_hw(plane)
    targets = coverage.get("target_ids")
    if targets is not None and value not in targets:
        return np.zeros(hw, bool)
    if coverage.get("scope") in ("volume", "full", "full_volume"):
        return np.ones(hw, bool)
    # Crop coverage is defined in canonical volume space even if viewed in another plane.
    regions = coverage.get("regions", [])
    if not regions:
        return np.zeros(hw, bool)
    source = coverage.get("plane", plane)
    if source == plane:
        mask = np.zeros(hw, bool)
        for item in regions:
            if item["label_value"] == value and item["slice_index"] == index:
                x, y, r, b = item["box"]
                mask[y:b, x:r] = True
        return mask
    from .imaging import insert_slice

    native = np.zeros(case.image.shape, bool)
    for item in regions:
        if item["label_value"] == value:
            k = item["slice_index"]
            layer = extract_slice(native, source, k)
            x, y, r, b = item["box"]
            layer[y:b, x:r] = True
            insert_slice(native, source, k, layer)
    return extract_slice(native, plane, index)


def original_arrays(conn, v):
    while v["parent_id"]:
        v = ws.version(conn, v["parent_id"])
    return ws.volume(conn, v["id"], 0)


def bilateral_anchors(case, version, plane, index, value, labels):
    """Enable the renal side prior only with two explicitly named, still-valid seed marks."""
    if version["task_id"] not in ("amos_ct", "amos_mri") or value not in (2, 3):
        return {}
    coverage = json.loads(version["coverage"])
    if (
        plane not in ("axial", "coronal")
        or plane != coverage.get("plane")
        or index not in coverage.get("slice_indices", [])
    ):
        return {}
    spec = PLANES[plane]
    affine = np.asarray(case.meta["canonical_affine"])
    anchors = {k: np.zeros(labels.shape, bool) for k in (2, 3)}
    physical_x = {2: [], 3: []}
    for seed in json.loads(version["metadata"]).get("seeds", []):
        k = seed["label_value"]
        if k not in anchors or seed.get("seed_source", {}).get("foreground") != "user":
            continue
        for x, y in seed["foreground_points"]:
            if labels[y, x] != k:
                continue
            voxel = np.ones(4)
            voxel[spec.fixed_axis] = index
            voxel[spec.col_axis] = labels.shape[1] - 1 - x if spec.col_flip else x
            voxel[spec.row_axis] = labels.shape[0] - 1 - y if spec.row_flip else y
            physical_x[k].append(float(affine[0] @ voxel))
            anchors[k][y, x] = True
    if not all(physical_x.values()) or min(physical_x[2]) <= max(physical_x[3]):
        return {}
    return {"trusted_target_mask": anchors[value], "trusted_contralateral_mask": anchors[5 - value]}


def run_status(conn, rid):
    row = conn.execute("SELECT * FROM imaging_versions WHERE run_id=?", (rid,)).fetchone()
    if row:
        return ws.run_record(row)
    job = conn.execute("SELECT * FROM imaging_jobs WHERE run_id=?", (rid,)).fetchone()
    if not job:
        ws.fail(404, "分割任务不存在")
    status = job["status"]
    reason = job["reason"]
    if status in ("queued", "running") and time.time() - job["started"] > 7200:
        status, reason = "failed", "运行已中断或超时，可重新提交"
    return {"run_id": rid, "status": status, "reason": reason, "detail": reason}


def validate_whole_volume(result, shape, target_ids):
    coverage = result["coverage"]
    if coverage.get("scope") != "volume" or set(coverage.get("target_ids", [])) != set(target_ids):
        ws.fail(422, "返回结果没有覆盖所选方法声明的整卷范围和类别")
    volume = result["volume"]
    channels = {int(k): v for k, v in volume.items()} if isinstance(volume, dict) else {0: volume}
    if not channels or any(np.shape(arr) != shape for arr in channels.values()):
        ws.fail(422, "整卷初稿尺寸与原影像不一致")
    if set(channels) == {0}:
        labels = channels[0]
        if labels.dtype.kind not in "biu" or not np.isin(labels, [0, *target_ids]).all():
            ws.fail(422, "整卷结果包含未声明的标签")
    elif set(channels) != set(target_ids):
        ws.fail(422, "整卷结果的独立通道与所选方法不符")


def execute(settings, body, sig, whole_volume_targets=None):
    from .method_registry import run_method

    conn = db.connect(settings.db_path)
    try:
        with _engine_lock:
            with ws.write(conn):
                conn.execute(
                    "UPDATE imaging_jobs SET status='running', started=? WHERE run_id=?",
                    (time.time(), body.request_id),
                )
            task = case_task(conn, body.case_id, body.task_id)
            prompt = body.prompt.copy() if isinstance(body, Run) else {}
            if prompt.get("seed_xy") and not prompt.get("foreground_points"):
                prompt["foreground_points"] = [prompt["seed_xy"]]
            result = run_method(body.case_id, body.task_id, body.method_id, prompt, conn, settings)
            if whole_volume_targets is not None:
                shape = load_image_case(body.case_id).image.shape
                validate_whole_volume(result, shape, whole_volume_targets)
            ws.new_run(
                conn,
                body.request_id,
                body.case_id,
                body.task_id,
                body.method_id,
                prompt.get("plane") or task["plane"],
                result["volume"],
                result["coverage"],
                result["metadata"],
                sig,
            )
            with ws.write(conn):
                conn.execute(
                    "UPDATE imaging_jobs SET status='succeeded' WHERE run_id=?", (body.request_id,)
                )
    except Exception as exc:
        conn.rollback()
        msg = (
            exc.message
            if isinstance(exc, ServiceError)
            else str(exc)
            if isinstance(exc, ValueError)
            else "执行分割失败，请检查模型运行环境"
        )
        with ws.write(conn):
            conn.execute(
                "UPDATE imaging_jobs SET status='failed',reason=? WHERE run_id=?",
                (msg[:500], body.request_id),
            )
    finally:
        conn.close()


def suggest(body: Preview, conn, settings, frame):
    """Compute candidates without saving anything or selecting a target version."""
    from .review_agent import propose
    from .review_agent.vision import resolve_config

    if body.edit_goal == "widen" and body.intent != "add":
        ws.fail(422, "加宽当前轮廓必须使用补入操作")
    if body.edit_goal == "remove_component" and (body.intent != "remove" or body.mode != "local" or body.source_edit_id):
        ws.fail(422, "整块移除仅用于当前切片的本地删除预览")
    task, v, case, im, arrays = frame
    pl, i, val = body.plane, body.slice_index, body.label_value
    coverage = json.loads(v["coverage"])
    labels, mask, protected = ws.planes(arrays, pl, i, val)

    def known(k):
        measured = scope_mask(coverage, case, pl, k, val)
        if not measured.all():
            measured |= manual_drawing.observed_slice(conn, v, case.image.shape, pl, k, val, manual_only=False)
        return measured

    neighbors = []
    for k in (i - 1, i + 1):
        if 0 <= k < n_slices(case.image.shape, pl):
            ns, nt, _ = ws.planes(arrays, pl, k, val)
            neighbors.append(
                {
                    "image": case.image_slice(pl, k),
                    "labels": ns,
                    "target_mask": nt,
                    "valid_mask": known(k),
                    "offset": k - i,
                }
            )
    ctx = body.model_dump()
    ctx.update(
        task=task,
        slice_context=slice_context(case, v, task, pl, i, val),
        modality=task["modality"],
        protocol=task["protocol"],
        consent=body.consent_external,
    )
    if body.source_edit_id:
        src = conn.execute(
            "SELECT * FROM imaging_history WHERE edit_id=?", (body.source_edit_id,)
        ).fetchone()
        if (
            not src
            or src["version_id"] != v["id"]
            or src["plane"] != pl
            or src["label_value"] != val
            or abs(i - src["slice_index"]) != 1
            or not src["delta"]
            or json.loads(src["delta"]).get("observation_only")
        ):
            ws.fail(422, "仅可传播本版本同类的相邻片已保存修改")
        if conn.execute(
            "SELECT 1 FROM imaging_history WHERE version_id=? AND revision>? AND (action='restore' OR (plane=? AND slice_index=? AND label_value=?))",
            (v["id"], src["revision"], pl, src["slice_index"], val),
        ).fetchone():
            ws.fail(409, "来源修改已被更新，请重新选择")
        ctx["source_delta"] = json.loads(src["delta"]) | {"source_edit_id": body.source_edit_id}
    images = {
        "image": im,
        "labels": labels,
        "target_mask": mask,
        "protected_mask": protected,
        "neighbors": neighbors,
        "spacing": case.spacing2d(pl),
        "valid_mask": np.ones(im.shape, bool),
        "label_coverage": known(i),
    }
    anchors = bilateral_anchors(case, v, pl, i, val, labels)
    if anchors:
        ctx.update(verified_bilateral_localization=True, orientation_verified=True)
        images.update(anchors)
    if task.get("ours_t1"):
        from .review_agent import infant
        from .segmentation_methods import ours_medsam2 as ours
        if body.mode != "local":
            ws.fail(422, "请先在本机生成候选，再单次授权视觉复核。")
        group = json.loads(v["metadata"]).get("age_group")
        if group not in {entry[2] for entry in ours.AGES}:
            profile = ours.sample_index(settings, body.task_id, conn).get(body.case_id, {})
            group = ours.age_group(profile.get("age_months"))
        proposed = infant.refine(propose(ctx, images), ctx, images, group)
        return body.model_dump() | {"candidate_review": {
            "tool": "infant_local", "region_ids": proposed["recommended_ids"]}}, proposed
    proposed = propose(ctx, images, vision_config=resolve_config(conn))
    return body.model_dump(), proposed


def ask_about_frame(body, conn, frame, *, config=None, validate=None, scope=None):
    """Use the same visual review and pixel plan for personal and scoped assignment frames."""
    def check_current():
        if validate is not None:
            validate()
        else:
            ws.writable(ws.version(conn, body.label_version_id), body.expected_revision)

    from .review_agent.vision import ask_about_slice, resolve_config
    from .review_agent.edit_plan import execute_plan

    if not body.consent_external:
        ws.fail(403, "发送本次文字和影像前需要勾选同意。")
    if not body.message.strip():
        ws.fail(422, "请输入要问模型的问题。")
    task, v, case, im, arrays = frame
    pl, i, val = body.plane, body.slice_index, body.label_value
    labels, mask, protected = ws.planes(arrays, pl, i, val)
    if body.box is not None:
        ws.rect(body.box, im.shape)
    context = slice_context(case, v, task, pl, i, val)
    regions = []
    prior = None
    if body.preview_id:
        p = conn.execute("SELECT * FROM imaging_previews WHERE id=? AND version_id=? AND revision=?",
                         (body.preview_id, v["id"], v["revision"])).fetchone()
        if not p or p["expires"] < time.time():
            ws.fail(410, "候选预览已过期，请更新后再询问。")
        ctx = json.loads(p["context"])
        if (ctx["plane"], ctx["slice_index"], ctx["label_value"], ctx["box"]) != (pl, i, val, body.box):
            ws.fail(409, "候选预览与当前框、切片或类别不匹配。")
        prior = json.loads(p["result"])
        regions = prior["regions"][:12]
    neighbors = [{"offset":k-i, "image":case.image_slice(pl,k)} for k in (i-1, i+1)
                 if 0 <= k < n_slices(case.image.shape, pl)]
    if task.get("ours_t1"):
        from .review_agent import infant
        if not body.box or not prior or prior.get("run_mode") not in ("infant_local", "infant_vision"):
            ws.fail(422, "请先在本机生成婴幼儿脑候选，再请视觉模型复核。")
        result = infant.rank(prior, body.message, ctx, im, mask, neighbors, config or resolve_config(conn))
        check_current()
        reviewed = ctx | {"consent_external": True, "candidate_review": result["execution"]}
        result["preview"] = ws.remember(conn, reviewed, result["preview"], validate=check_current, scope=scope)
        return result | {"base_revision": v["revision"]}
    result = ask_about_slice(body.message, context, im, mask, body.box, neighbors, regions,
                             config=config or resolve_config(conn), previous_advice=body.previous_advice)
    # A provider call can outlive a concurrent save; never apply a plan to a newer draft.
    check_current()
    plan = result.get("edit_plan")
    if plan:
        intent = "add" if result["action"] == "widen" else "remove" if result["action"] == "remove_component" else result["action"]
        execution_context = body.model_dump() | {"box":plan["bbox"], "intent":intent,
            "mode":"local", "task":task, "slice_context":context,
            "modality":task["modality"], "protocol":task["protocol"], "model_plan":plan}
        if result["action"] in ("widen", "remove_component"):
            execution_context["edit_goal"] = result["action"]
        images = dict(image=im, labels=labels, target_mask=mask, protected_mask=protected,
                      neighbors=neighbors, spacing=case.spacing2d(pl), label_coverage=np.ones(im.shape, bool))
        try:
            proposed = execute_plan(plan, result["action"], execution_context, images, regions)
        except ValueError as exc:
            result["execution"] = {"status":"blocked", "reason":str(exc)}
        else:
            execution_context["model_execution"] = proposed["execution"]
            result["preview"] = ws.remember(conn, execution_context, proposed, validate=check_current, scope=scope)
            result["execution"] = proposed["execution"] | {"reason":proposed["reason"]}
    return result | {"base_revision":v["revision"]}

def mount(admin, conn_dep, settings_dep):
    from . import ours_learning
    router = APIRouter()
    ours_learning.mount(router, conn_dep, settings_dep, _engine_lock)

    @router.get("/imaging/tasks")
    def catalog(conn=Depends(conn_dep)):
        from .method_registry import tasks

        entries = tasks(conn)
        cases = [
            {
                "case_id": r[0],
                "dataset_id": r[1],
                "name": r[2] if r[0].startswith("target_") else r[0],
                "task_id": t["task_id"],
            }
            for r in conn.execute("SELECT case_id,dataset_id,image_file FROM cases ORDER BY case_id")
            for t in entries
            if r[1] in t["compatible_datasets"]
        ]
        runs = [
            ws.run_record(r) for r in conn.execute("SELECT * FROM imaging_versions ORDER BY id DESC")
        ]
        return {"tasks": entries, "cases": cases, "runs": runs}

    @router.post("/cases/import-target")
    def upload(
        task_id: str = Form(...),
        image: UploadFile = File(...),
        conn=Depends(conn_dep),
        settings=Depends(settings_dep),
    ):
        from .method_registry import import_target

        return import_target(image, task_id, conn, settings)

    @router.get("/methods")
    def methods(case_id: str, task_id: str, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        from .method_registry import list_methods

        case_task(conn, case_id, task_id)
        return {"methods": list_methods(case_id, task_id, conn, settings)}

    @router.post("/imaging/manual-drafts")
    def manual_draft(body: ManualDraft, conn=Depends(conn_dep)):
        task = case_task(conn, body.case_id, body.task_id)
        return manual_drawing.create(conn, load_image_case(body.case_id), task, body.request_id)

    @router.post("/imaging/versions/{vid}/manual-edits")
    def manual_edit(vid: int, body: ManualEdit, conn=Depends(conn_dep)):
        v = ws.version(conn, vid)
        check_value(task_for(v["task_id"], conn), body.label_value)
        return manual_drawing.save(conn, v, body.model_dump(exclude_none=True))

    def submit(body, background_tasks, conn, settings, *, whole_volume):
        from .method_registry import list_methods

        payload = body.model_dump()
        if whole_volume:
            payload["scope"] = "volume"
        sig = ws.signature(payload)
        case_task(conn, body.case_id, body.task_id)
        def existing():
            row = conn.execute("SELECT signature FROM imaging_jobs WHERE run_id=?", (body.request_id,)).fetchone()
            if row and row[0] != sig:
                ws.fail(409, "请求 ID 已用于其他输入")
            return run_status(conn, body.request_id) if row else None

        prior = existing()
        if prior:
            return prior
        # Model/runtime checks may take seconds on first load. Keep the database writable meanwhile.
        method = next((m for m in list_methods(body.case_id, body.task_id, conn, settings)
                       if m["method_id"] == body.method_id), None)
        if not method or not method["available"]:
            ws.fail(422, (method or {}).get("reason") or "该方法不适用")
        if whole_volume and (method["coverage"]["scope"] != "volume" or method["prompt_requirements"]):
            ws.fail(422, "请选择无需画框或种子即可分割整例的方法")
        with ws.write(conn):
            inserted = conn.execute(
                "INSERT INTO imaging_jobs VALUES(?,?,?,?,'') ON CONFLICT(run_id) DO NOTHING",
                (body.request_id, sig, "queued", time.time()),
            )
            if not inserted.rowcount:
                return existing()
        targets = method["target_ids"] if whole_volume else None
        background_tasks.add_task(execute, settings, body, sig, targets)
        return {"run_id": body.request_id, "status": "queued"}

    @router.post("/segmentation/whole-volume-runs")
    def start_whole_volume(
        body: WholeVolumeRun, background_tasks: BackgroundTasks,
        conn=Depends(conn_dep), settings=Depends(settings_dep),
    ):
        return submit(body, background_tasks, conn, settings, whole_volume=True)

    @router.post("/segmentation/runs")
    def start(
        body: Run, background_tasks: BackgroundTasks,
        conn=Depends(conn_dep), settings=Depends(settings_dep),
    ):
        return submit(body, background_tasks, conn, settings, whole_volume=False)

    @router.get("/segmentation/runs/{run_id}")
    def status(run_id: str, conn=Depends(conn_dep)):
        return run_status(conn, run_id)

    @router.get("/imaging/surface")
    def surface(
        response: Response,
        case_id: str,
        task_id: str,
        source: Literal["image", "version"],
        label_version_id: int | None = Query(default=None, ge=1),
        view_revision: int | None = Query(default=None, ge=0),
        level: float | None = Query(default=None, ge=0, le=100),
        conn=Depends(conn_dep),
    ):
        """Render the editor's image or an immutable saved revision, never the reference."""
        case_task(conn, case_id, task_id)
        revision = None
        if source == "version":
            if label_version_id is None or level is not None:
                ws.fail(422, "标注表面需要指定标注版本，不能指定灰度阈值")
            v = ws.version(conn, label_version_id)
            if (v["case_id"], v["task_id"]) != (case_id, task_id):
                ws.fail(422, "选中版本与病例不一致")
            revision = v["revision"] if view_revision is None else view_revision
            if revision > v["revision"]:
                ws.fail(422, "三维预览的修订编号无效")
        else:
            if label_version_id is not None or view_revision is not None:
                ws.fail(422, "原图表面不使用标注版本或修订编号")
            level = sample_surfaces.DEFAULT_LEVEL if level is None else level

        row = conn.execute("SELECT affine_json,p_low,p_high,dataset_id FROM cases WHERE case_id=?",
                           (case_id,)).fetchone()
        affine = np.asarray(json.loads(row["affine_json"]), dtype=float)
        with sample_surfaces.surface_slots:
            if source == "image":
                try:
                    case = load_image_case(case_id)
                except FileNotFoundError:
                    ws.fail(404, "未找到病例的原图文件")
                if case.case_id != case_id or case.meta.get("dataset_id", row["dataset_id"]) != row["dataset_id"]:
                    ws.fail(404, "未找到与所选病例匹配的影像")
                meshes = sample_surfaces.image_meshes(case.image, affine, row["p_low"], row["p_high"], level)
            else:
                meshes = sample_surfaces.label_meshes(ws.volume(conn, label_version_id, revision), affine)
        response.headers["Cache-Control"] = "private, no-store"
        return {"source": source, "level": level, "version_id": label_version_id, "revision": revision,
                "coordinate_system": "RAS", "units": "mm", "meshes": meshes}

    @router.get("/imaging/frame")
    def frame(
        case_id: str,
        task_id: str,
        plane: Plane | None = None,
        slice_index: int | None = None,
        label_version_id: int | None = None,
        label_value: int | None = None,
        include_labels: bool = False,
        display_only: bool = False,
        view_revision: int | None = None,
        conn=Depends(conn_dep),
    ):
        task = case_task(conn, case_id, task_id)
        case = load_image_case(case_id)
        v = ws.version(conn, label_version_id) if label_version_id is not None else None
        if v and (v["case_id"], v["task_id"]) != (case_id, task_id):
            ws.fail(422, "选中版本与病例不一致")
        if view_revision is not None and (not display_only or not v or not 0 <= view_revision <= v["revision"]):
            ws.fail(422, "只读切片请求的修订编号无效")
        revision = view_revision if view_revision is not None else v["revision"] if v else 0
        resume = (
            conn.execute(
                """SELECT plane,slice_index,label_value FROM imaging_history WHERE version_id=?
                   AND slice_index IS NOT NULL ORDER BY revision DESC LIMIT 1""",
                (label_version_id,),
            ).fetchone()
            if v
            else None
        )
        plane = plane or (resume and resume["plane"]) or (v and v["plane"]) or task["plane"]
        total = n_slices(case.image.shape, plane)
        coverage = json.loads(v["coverage"]) if v else {"scope": "none"}
        roi = next(iter(coverage.get("regions", [])), {}) if coverage.get("plane") == plane else {}
        index = (
            slice_index
            if slice_index is not None
            else resume["slice_index"]
            if resume and resume["plane"] == plane
            else roi.get("slice_index", total // 2)
        )
        value = (
            label_value
            or (resume and resume["label_value"])
            or roi.get("label_value")
            or next(iter(coverage.get("target_ids", [])), None)
            or next(int(k) for k in task["labels"] if int(k) > 0)
        )
        check_value(task, value)
        if not 0 <= index < total:
            ws.fail(422, "切片编号超出本切面范围")
        sl = case.image_slice(plane, index)
        lo, hi = case.meta.get("p_low"), case.meta.get("p_high")
        if lo is None or hi is None or hi <= lo:
            lo, hi = np.percentile(sl, [1, 99])
        gray = np.rint(normalize_intensity(sl, float(lo), float(hi)) * 255).astype(np.uint8)
        mask = np.zeros(sl.shape, bool)
        protected = initial = mask
        last_box = None
        layers = {}
        if v:
            arrays = ws.volume(conn, v["id"], revision)
            _, mask, protected = ws.planes(arrays, plane, index, value)
            if include_labels:
                layers = display_layers(arrays, plane, index)
        view = {
            "width": sl.shape[1], "height": sl.shape[0], "image": encode_mask(gray),
            "plane": plane, "slice_index": index, "total": total,
            "orientation": case.orientation(plane), "spacing": case.spacing2d(plane),
            "revision": revision, "mask": encode_mask(mask),
            "private_case": bool(task.get("private")),
            "infant_review": bool(task.get("ours_t1")),
        }
        if include_labels:
            view["label_layers"] = layers
        if display_only:
            return view
        if v:
            last_box = conn.execute(
                """SELECT json_extract(context,'$.box') FROM imaging_previews
                   WHERE version_id=? AND revision=? AND json_extract(context,'$.plane')=?
                     AND json_extract(context,'$.slice_index')=? AND json_extract(context,'$.label_value')=?
                   ORDER BY rowid DESC LIMIT 1""", (v["id"], v["revision"], plane, index, value)
            ).fetchone()
            initial = (
                ws.planes(original_arrays(conn, v), plane, index, value)[1]
                if v["revision"] or v["parent_id"]
                else mask
            )
        return {
            **view,
            "protected_mask": encode_mask(protected),
            "manual_coverage_mask": encode_mask(manual_drawing.observed_slice(conn, v, case.image.shape,
                plane, index, value) if v else np.zeros(sl.shape, bool)),
            "initial_mask": encode_mask(initial),
            "last_review_box": json.loads(last_box[0]) if last_box else None,
            "slice_context": slice_context(case, v, task, plane, index, value),
            "labels": task["labels"],
            "label_value": value,
            "completed": bool(v and v["completed"]),
            "coverage": coverage,
        }

    def review_frame(body, conn):
        task = case_task(conn, body.case_id, body.task_id)
        check_value(task, body.label_value)
        v = ws.version(conn, body.label_version_id)
        if (v["case_id"], v["task_id"]) != (body.case_id, body.task_id):
            ws.fail(422, "任务和标注版本不匹配")
        ws.writable(v, body.expected_revision)
        case = load_image_case(body.case_id)
        pl, i, val = body.plane, body.slice_index, body.label_value
        im = case.image_slice(pl, i)
        if body.box is not None:
            ws.rect(body.box, im.shape)
        arrays = ws.volume(conn, v["id"], v["revision"])
        return task, v, case, im, arrays

    @router.post("/corrections/ask")
    def ask(body: SliceQuestion, conn=Depends(conn_dep)):
        return ask_about_frame(body, conn, review_frame(body, conn))

    @router.post("/corrections/preview")
    def preview(body: Preview, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        context, result = suggest(body, conn, settings, review_frame(body, conn))
        return ws.remember(conn, context, result)

    @router.post("/corrections/score")
    def score(body: dict, conn=Depends(conn_dep), settings=Depends(settings_dep)):
        from .imaging_evaluation import score as evaluate

        edit = ws.compose(conn, body)
        v, ctx = edit["row"], edit["ctx"]
        task = case_task(conn, v["case_id"], v["task_id"])
        case = load_image_case(v["case_id"])
        plane, index, value = ctx["plane"], ctx["slice_index"], ctx["label_value"]
        initial = ws.planes(original_arrays(conn, v), plane, index, value)[1]
        valid = scope_mask(json.loads(v["coverage"]), case, plane, index, value)
        if not valid.all():
            valid |= manual_drawing.observed_slice(conn, v, case.image.shape, plane, index, value)
        return evaluate(
            settings,
            case,
            task,
            v,
            plane,
            index,
            value,
            (initial, edit["before_mask"], edit["after_mask"]),
            valid,
            edit["mask_digest"],
        )

    @router.post("/corrections/accept")
    def accept(body: dict, conn=Depends(conn_dep)):
        return ws.accept(conn, body)

    @router.get("/imaging/versions/{vid}/history")
    def history(vid: int, conn=Depends(conn_dep)):
        return {"history": ws.history(conn, vid)}

    @router.get("/imaging/versions/{vid}/export")
    def export(vid: int, conn=Depends(conn_dep)):
        from .imaging_export import export_revision

        v = ws.version(conn, vid)
        payload = export_revision(conn, v, load_image_case(v["case_id"]), task_for(v["task_id"], conn))
        return Response(
            payload,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="annotation-{vid}-r{v["revision"]}.zip"'
            },
        )

    @router.post("/imaging/versions/{vid}/restore")
    def restore(vid: int, body: dict, conn=Depends(conn_dep)):
        return ws.restore(conn, vid, body)

    @router.post("/imaging/versions/{vid}/finish")
    def finish(vid: int, body: dict = Body(default_factory=dict), conn=Depends(conn_dep)):
        return ws.finish(conn, vid, body.get("expected_revision"))

    @router.post("/imaging/versions/{vid}/reopen")
    def reopen(vid: int, body: dict, conn=Depends(conn_dep)):
        return ws.reopen(conn, vid, body)

    admin.include_router(router)
