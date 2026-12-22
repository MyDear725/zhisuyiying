"""FastAPI 应用入口：uvicorn app.main:app（工作目录 backend/）。"""
from __future__ import annotations

import json
import re
from typing import Iterator, Literal

from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import db as dbm
from . import orthogonal
from . import services as svc
from . import imaging_routes, private_datasets
from .collab import routes as collab_routes, runs as collab_runs
from .config import Settings, get_settings, load_dataset_config
from .imaging import PLANE_ZH

APP_VERSION = "0.2.0"
ROLE_NOTE = "演示角色切换仅用于本地演示，不是生产级权限控制：任何人都可以在请求中声明教师角色。"


# ------------------------------------------------------------------ 请求体大小限制（ASGI 中间件）

class BodySizeLimit:
    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = self.max_bytes
        if scope.get("method") == "POST":
            path = scope.get("path", "")
            if path == "/api/admin/cases/import-target":
                limit = 513 * 1024**2
            elif re.fullmatch(r"/api/admin/imaging/private-datasets/private_[0-9a-f]{32}/samples", path):
                limit = 1025 * 1024**2  # two 512 MiB NIfTIs plus multipart headers
        for k, v in scope.get("headers", []):
            if k == b"content-length" and v.isdigit() and int(v) > limit:
                return await self._reject(send, int(v), limit)
        seen = 0

        async def limited_receive():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited_receive, send)
        except _TooLarge:
            await self._reject(send, seen, limit)

    async def _reject(self, send, n: int, limit: int):
        body = json.dumps({"detail": f"请求体过大（{n} 字节），上限为 {limit} 字节"},
                          ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json; charset=utf-8")]})
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


# ------------------------------------------------------------------ 依赖

def settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def conn_dep(settings: Settings = Depends(settings_dep)) -> Iterator:
    conn = dbm.connect(settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def teacher_dep(request: Request, x_demo_role: str | None = Header(default=None)) -> None:
    if getattr(request.state, "library_admin", False):
        return
    if x_demo_role != "teacher":
        raise HTTPException(403, "该接口需要教师演示角色（请求头 X-Demo-Role: teacher）。" + ROLE_NOTE)


# ------------------------------------------------------------------ 请求模型

class DatasetIn(BaseModel):
    spec: dict
    region: str | None = Field(None, max_length=32)
    organ: str | None = Field(None, max_length=40)
    organ_en: str | None = Field(None, max_length=40)
    accent: str | None = Field(None, max_length=7)
    description: str | None = Field(None, max_length=400)


class MaskIn(BaseModel):
    slice_index: int = Field(ge=0)
    height: int = Field(gt=0, le=1024)
    width: int = Field(gt=0, le=1024)
    mask: str = Field(description="base64 编码的 uint8 数组（行优先，每像素 1 字节，取值 0/1）")


class MasksIn(BaseModel):
    label_version_id: int
    masks: list[MaskIn] = Field(max_length=64)


class StartIn(BaseModel):
    new: bool = False


class HintIn(BaseModel):
    level: Literal[1, 2, 3]
    slice_index: int | None = None


class ExercisePatch(BaseModel):
    status: Literal["draft", "published", "disabled"] | None = None
    teaching_note: str | None = None
    instructions: str | None = None
    title: str | None = None
    answer_label_version_id: int | None = None


class NoteIn(BaseModel):
    note: str = ""


class LabelSliceIn(BaseModel):
    height: int = Field(gt=0, le=1024)
    width: int = Field(gt=0, le=1024)
    mask: str


class ClassSliceIn(LabelSliceIn):
    label_value: int
    revision: int = Field(ge=0)


class CortexBoxIn(BaseModel):
    box: list[float] = Field(min_length=4, max_length=4)
    label_value: Literal[22]
    revision: int = Field(ge=0)
    height: int = Field(gt=0)
    width: int = Field(gt=0)


class WorkflowIn(BaseModel):
    case_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_]+$")
    instruction: str = Field(default="生成海马候选标注，人工复核后导出", min_length=1, max_length=1000)
    method: Literal["retrieval_label_transfer_v1", "bi_jros"] = "retrieval_label_transfer_v1"


class ReopenIn(BaseModel):
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")


class AssistantStartIn(ReopenIn):
    case_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_]+$")
    engine: Literal["medsam", "retrieval_label_transfer_v1", "bi_jros"]


class AssistantMessageIn(BaseModel):
    assistant: Literal["local", "llm", "active"] = "active"
    message: str = Field(min_length=1, max_length=2000)
    context: dict = Field(default_factory=dict)


class ModelBoxIn(BaseModel):
    box: list[float] = Field(min_length=4, max_length=4)
    label_value: int | None = Field(None, ge=1, le=255)
    operation: Literal["add", "remove", "reshape"] | None = None


class ToolReceiptIn(BaseModel):
    tool_call: dict
    result: str = Field(max_length=1000)


class PointCorrectionIn(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    value: int = Field(ge=1, le=255)
    revision: int = Field(ge=0)
    operation: Literal["add", "remove"]
    engine: Literal["multiverseg", "nninteractive"] = "multiverseg"


class BoxCorrectionIn(BaseModel):
    box: list[float] = Field(min_length=4, max_length=4)
    value: int = Field(ge=1, le=255)
    revision: int = Field(ge=0)
    operation: Literal["add", "remove", "reshape"]


# ------------------------------------------------------------------ 学生接口

api = APIRouter(prefix="/api")


@api.get("/meta")
def meta(settings: Settings = Depends(settings_dep)):
    cfg = load_dataset_config(settings)
    return {
        "app": "智溯医影", "version": APP_VERSION,
        "positioning": "医学影像标注与训练工作台：候选生成、人工复核、导出及验证；非临床诊断。",
        "dataset": {"name": cfg["dataset"]["name"], "license": "CC-BY-SA 4.0",
                    "citation": "Antonelli M., et al. The Medical Segmentation Decathlon. Nat Commun 13, 4128 (2022); "
                                "arXiv:1902.09063",
                    "label_names": cfg["dataset"]["label_names"],
                    "note": "影像为海马附近的局部裁剪 MRI（T1 加权），不是完整脑部影像；影像数量不等于受试者数量。"},
        "plane": cfg["plane"], "plane_zh": PLANE_ZH[cfg["plane"]],
        "training_target": cfg["training_target"],
        "split_note": "分组单位为影像文件；数据集无可靠受试者映射，分组不保证受试者独立，分数仅为功能演示。",
        "role_note": ROLE_NOTE,
        "segmentation_services": svc.segmentation_services(),
    }


@api.get("/home")
def home(conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return {"summary": svc.home_summary(conn, settings), "recommendations": svc.recommendations(conn, settings, 3)}


@api.get("/exercises")
def exercises(filter: Literal["all", "todo", "done", "favorite", "mistake"] = "all",
              mode: Literal["all", "practice", "exam"] = "all",
              dataset: str | None = Query(None, max_length=48),
              conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.list_exercises(conn, settings, filter_=filter, mode=mode, dataset=dataset)


@api.get("/exercises/{ex_id}")
def exercise(ex_id: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.exercise_detail(conn, settings, ex_id)


@api.get("/exercises/{ex_id}/slices/{index}")
def exercise_slice(ex_id: int, index: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    ex = svc.exercise_detail(conn, settings, ex_id)
    return svc.slice_payload(ex["case_id"], ex["plane"], index)


ViewPlane = Literal["axial", "coronal", "sagittal"]


@api.get("/exercises/{ex_id}/frames")
def exercise_view(ex_id: int, plane: ViewPlane, slice_index: int | None = Query(None, ge=0), conn=Depends(conn_dep)):
    return orthogonal.exercise_image(conn, ex_id, plane, slice_index)


@api.get("/attempts/{attempt_id}/result/frames")
def scored_view(attempt_id: int, plane: ViewPlane, slice_index: int | None = Query(None, ge=0),
                layer: Literal["image", "gt_mask", "gt_parts", "student_mask", "error_map"] = "error_map",
                conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return orthogonal.result_frame(conn, settings, attempt_id, plane, slice_index, layer)


@api.get("/exercises/{ex_id}/attempts")
def exercise_attempts(ex_id: int, conn=Depends(conn_dep)):
    return svc.exercise_attempts(conn, ex_id)


@api.post("/exercises/{ex_id}/attempts")
def start_attempt(ex_id: int, body: StartIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.start_attempt(conn, settings, ex_id, body.new)


@api.get("/thumbs/{case_id}/{index}.png")
def thumb(case_id: str, index: int, settings: Settings = Depends(settings_dep)):
    plane = svc._cfg_case(settings, case_id)["plane"]
    return Response(svc.thumbnail_png(case_id, plane, index), media_type="image/png",
                    headers={"Cache-Control": "private, no-store"})


@api.get("/attempts/{attempt_id}")
def attempt(attempt_id: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.attempt_state(conn, settings, attempt_id)


@api.put("/attempts/{attempt_id}/draft")
def draft(attempt_id: int, body: MasksIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.save_draft(conn, settings, attempt_id, body.label_version_id, [m.model_dump() for m in body.masks])


@api.post("/attempts/{attempt_id}/hints")
def hint(attempt_id: int, body: HintIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.use_hint(conn, settings, attempt_id, body.level, body.slice_index)


@api.post("/attempts/{attempt_id}/submit")
def submit(attempt_id: int, body: MasksIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.submit_attempt(conn, settings, attempt_id, body.label_version_id, [m.model_dump() for m in body.masks])


@api.get("/attempts/{attempt_id}/result")
def result(attempt_id: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.attempt_result(conn, settings, attempt_id)


@api.get("/compare")
def compare(a: int, b: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    ra = svc.attempt_result(conn, settings, a)
    rb = svc.attempt_result(conn, settings, b)
    if ra["exercise"]["id"] != rb["exercise"]["id"]:
        raise HTTPException(422, "只能对比同一题目的两次作答")
    return {"a": ra, "b": rb, "dice_change": round(rb["summary"]["dice"] - ra["summary"]["dice"], 4)}


@api.get("/history")
def history(conn=Depends(conn_dep)):
    return svc.history(conn)


@api.get("/bookmarks")
def bookmarks(kind: Literal["favorite", "mistake"], conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.list_exercises(conn, settings, filter_=kind)


@api.put("/bookmarks/{ex_id}/{kind}")
def add_bookmark(ex_id: int, kind: Literal["favorite", "mistake"], body: NoteIn | None = None, conn=Depends(conn_dep)):
    return svc.set_bookmark(conn, ex_id, kind, True, body.note if body else "")


@api.delete("/bookmarks/{ex_id}/{kind}")
def del_bookmark(ex_id: int, kind: Literal["favorite", "mistake"], conn=Depends(conn_dep)):
    return svc.set_bookmark(conn, ex_id, kind, False)


@api.get("/review/recommendations")
def recs(conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.recommendations(conn, settings)


@api.get("/reference/cases")
def ref_cases(dataset: str | None = Query(None, max_length=48), conn=Depends(conn_dep),
              settings: Settings = Depends(settings_dep)):
    return svc.reference_cases(conn, settings, dataset)


@api.get("/datasets")
def datasets(conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    """人体部位与数据集目录：已接入 / 配置就绪 / 仅登记 三种状态。"""
    return svc.datasets_overview(conn, settings)


@api.get("/datasets/{ds_id}")
def dataset(ds_id: str, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.dataset_detail(conn, settings, ds_id)


@api.get("/reference/cases/{case_id}")
def ref_case(case_id: str, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.reference_case(conn, settings, case_id)


@api.get("/reference/cases/{case_id}/slices/{index}")
def ref_slice(case_id: str, index: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.reference_slice(conn, settings, case_id, index)


@api.get("/reference/cases/{case_id}/frames")
def ref_frame(case_id: str, plane: Literal["axial", "coronal", "sagittal"],
              slice_index: int | None = Query(None, ge=0), conn=Depends(conn_dep)):
    return svc.reference_frame(conn, case_id, plane, slice_index)


@api.get("/reference/cases/{case_id}/slices/{index}/similar")
def ref_similar(case_id: str, index: int, k: int = Query(4, ge=1, le=12), conn=Depends(conn_dep),
                settings: Settings = Depends(settings_dep)):
    svc._require_reference(conn, case_id)
    return svc.similar_slices(settings, case_id, None, index, k)


# ------------------------------------------------------------------ 教师/管理接口

admin = APIRouter(prefix="/api/admin", dependencies=[Depends(teacher_dep)])


@admin.get("/import-status")
def a_import(dataset: str | None = Query(None, max_length=48), conn=Depends(conn_dep),
             settings: Settings = Depends(settings_dep)):
    return svc.import_status(conn, settings, dataset)


@admin.post("/datasets")
def a_register_dataset(body: DatasetIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    """注册新数据集的导入配置。注册后在服务器上运行 scripts/init_data.py --dataset <id> 完成导入。"""
    return svc.register_dataset(conn, settings, body.model_dump())


@admin.get("/exercises")
def a_exercises(conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.admin_exercises(conn, settings)


@admin.patch("/exercises/{ex_id}")
def a_patch(ex_id: int, body: ExercisePatch, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.admin_update_exercise(conn, settings, ex_id, body.model_dump())


@admin.get("/exercises/{ex_id}/preview/{index}")
def a_preview(ex_id: int, index: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.admin_preview(conn, settings, ex_id, index)


@admin.get("/stats")
def a_stats(conn=Depends(conn_dep)):
    return svc.admin_stats(conn)


@admin.get("/segmentation/services")
def a_seg():
    return svc.segmentation_services()


@admin.get("/cases/{case_id}/labels")
def a_labels(case_id: str, conn=Depends(conn_dep)):
    return svc.case_labels(conn, case_id)


@admin.post("/cases/{case_id}/candidates/generate")
def a_generate(case_id: str, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.generate_candidate(conn, settings, case_id)


@admin.post("/cases/{case_id}/candidates/import")
async def a_import_candidate(case_id: str, file: UploadFile = File(...), method: str = Form("imported"),
                             conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    data = await file.read()
    return svc.import_candidate(conn, settings, case_id, file.filename or "upload.nii.gz", data, method)


@admin.get("/labels/{lv_id}/frames")
def label_view(lv_id: int, plane: ViewPlane, slice_index: int | None = Query(None, ge=0),
               mode: Literal["binary", "classes", "raw"] = "binary", include_gt: bool = False,
               conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return orthogonal.label_frame(conn, settings, lv_id, plane, slice_index, mode, include_gt)


@admin.get("/labels/{lv_id}/slices/{index}")
def a_label_slice(lv_id: int, index: int, include_gt: bool = False, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.admin_label_slice(conn, settings, lv_id, index, include_gt)


@admin.put("/labels/{lv_id}/slices/{index}")
def a_edit_slice(lv_id: int, index: int, body: LabelSliceIn, conn=Depends(conn_dep),
                 settings: Settings = Depends(settings_dep)):
    return svc.admin_edit_label_slice(conn, settings, lv_id, index, body.height, body.width, body.mask)


@admin.post("/labels/{lv_id}/approve")
def a_approve(lv_id: int, body: NoteIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    return svc.approve_candidate(conn, settings, lv_id, body.note)


@admin.post("/labels/{lv_id}/reject")
def a_reject(lv_id: int, body: NoteIn, conn=Depends(conn_dep)):
    return svc.reject_candidate(conn, lv_id, body.note)


# ------------------------------------------------------------------ 应用工厂

@admin.get("/assistant/capabilities")
def assistant_capabilities(conn=Depends(conn_dep)):
    from .assistant import capabilities
    from .review_agent.vision import capabilities as visual_capabilities
    return capabilities(conn) | visual_capabilities(conn)


class AssistantProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=160)
    api_key: str = Field(default="", max_length=4096, repr=False)


class AssistantSelectIn(BaseModel):
    mode: Literal["local", "llm"]
    profile_id: int | None = None


@admin.get("/assistant/profiles")
def assistant_profiles(conn=Depends(conn_dep)):
    from .assistant_profiles import state
    return state(conn)


@admin.post("/assistant/profiles")
def assistant_profile_save(body: AssistantProfileIn, conn=Depends(conn_dep)):
    from .assistant_profiles import save
    return save(conn, **body.model_dump())


class AssistantProfileEditIn(AssistantProfileIn):
    api_key: str | None = Field(default=None, max_length=4096, repr=False)


@admin.put("/assistant/profiles/{profile_id}")
def assistant_profile_update(profile_id: int, body: AssistantProfileEditIn, conn=Depends(conn_dep)):
    from .assistant_profiles import update
    return update(conn, profile_id, **body.model_dump())


@admin.delete("/assistant/profiles/{profile_id}")
def assistant_profile_remove(profile_id: int, conn=Depends(conn_dep)):
    from .assistant_profiles import remove
    return remove(conn, profile_id)


@admin.post("/assistant/selection")
def assistant_select(body: AssistantSelectIn, conn=Depends(conn_dep)):
    from .assistant_profiles import select
    return select(conn, body.mode, body.profile_id)


@admin.post("/assistant/profiles/{profile_id}/test")
def assistant_profile_test(profile_id: int, conn=Depends(conn_dep)):
    from .assistant_profiles import get_profile, chat
    chat(get_profile(conn, profile_id), "请回复：连接成功。")
    return {"ok": True, "message": "连接成功，模型已正常回复"}


@admin.get("/assistant/cases")
def assistant_cases(conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .assistant import cases
    return cases(conn, settings)


@admin.post("/assistant/message")
def assistant_message(body: AssistantMessageIn, conn=Depends(conn_dep)):
    from .assistant import advise
    return advise(body.message, body.assistant, body.context, conn=conn)


@admin.get("/labels/{lv_id}/review-queue")
def review_queue(lv_id: int, conn=Depends(conn_dep)):
    from .quality_review import queue
    return queue(conn, lv_id)


@admin.get("/labels/{lv_id}/classes/slices/{index}/island-preview/{value}")
def atlas_island_preview(lv_id: int, index: int, value: int, conn=Depends(conn_dep)):
    from .quality_review import island_preview
    return island_preview(conn, lv_id, index, value)


@admin.put("/labels/{lv_id}/review-queue/{index}/{value}")
def mark_review(lv_id: int, index: int, value: int, status: Literal["checked", "needs_review"], conn=Depends(conn_dep)):
    with dbm.transaction(conn):
        conn.execute("BEGIN IMMEDIATE")
        lv = svc.get_label_version(conn, lv_id)
        if lv["review_status"] != "pending":
            raise HTTPException(409, "该版本已结束复核")
        updated = conn.execute("UPDATE review_queue SET status=? WHERE label_version_id=? AND slice_index=? AND label_value=?", (status, lv_id, index, value))
        if not updated.rowcount:
            raise HTTPException(404, "未找到复核项")
    return {"status": status}


@admin.get("/labels/{lv_id}/classes/slices/{index}")
def class_slice(lv_id: int, index: int, conn=Depends(conn_dep)):
    from . import bi_jros, point_review
    lv = svc.get_label_version(conn, lv_id)
    atlas = lv["method"] == bi_jros.ATLAS_METHOD
    return bi_jros.edit_slice(conn, lv_id, index) | {"point_review": atlas and point_review.configured(),
            "multiverseg": atlas and point_review.configured("multiverseg")}


@admin.post("/labels/{lv_id}/classes/slices/{index}/point-preview")
def preview_point(lv_id: int, index: int, body: PointCorrectionIn, conn=Depends(conn_dep)):
    from .point_review import preview
    return preview(conn, lv_id, index, body)


@admin.post("/labels/{lv_id}/classes/slices/{index}/box-preview")
def preview_box(lv_id: int, index: int, body: BoxCorrectionIn, conn=Depends(conn_dep)):
    from .point_review import preview
    return preview(conn, lv_id, index, body, box=body.box)


@admin.put("/labels/{lv_id}/classes/slices/{index}")
def class_save(lv_id: int, index: int, body: ClassSliceIn, conn=Depends(conn_dep)):
    from .bi_jros import save_class
    return save_class(conn, lv_id, index, body)


@admin.post("/labels/{lv_id}/classes/slices/{index}/preview-dice")
def class_preview_dice(lv_id: int, index: int, body: ClassSliceIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .preview_dice import score_preview
    return score_preview(conn, settings, lv_id, index, body)


@admin.post("/labels/{lv_id}/classes/slices/{index}/knowledge-preview")
def class_knowledge_preview(lv_id: int, index: int, body: ClassSliceIn, conn=Depends(conn_dep)):
    from .cortex_review import knowledge_preview
    return knowledge_preview(conn, lv_id, index, body)


@admin.post("/assistant/start")
def assistant_start(body: AssistantStartIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .assistant import start
    return start(conn, settings, body.case_id, body.engine, body.request_id)


@admin.post("/assistant/atlas-transfer")
def atlas_start():
    raise HTTPException(410, "样本配准入口已退役，请使用单影像多器官工作台。")

@admin.post("/assistant/observe")
def assistant_observe(body: ToolReceiptIn, conn=Depends(conn_dep)):
    from .assistant import observe
    return observe(body.tool_call, body.result, conn=conn)


@admin.get("/labels/{lv_id}/bi-jros/evaluation")
def bijros_evaluation(lv_id: int, conn=Depends(conn_dep)):
    from .bi_jros import evaluate
    return evaluate(conn, lv_id)


@admin.get("/labels/{lv_id}/bi-jros/slices/{index}")
def bijros_raw_slice(lv_id: int, index: int, conn=Depends(conn_dep)):
    from .bi_jros import raw_output, LABELS
    from .imaging import n_slices, extract_slice, encode_labels
    lv = svc.get_label_version(conn, lv_id)
    raw, metadata = raw_output(conn, lv_id)
    if not 0 <= index < n_slices(raw.shape, lv["plane"]):
        raise HTTPException(422, "切片位置超出范围")
    labels = extract_slice(raw, lv["plane"], index)
    return {"labels": encode_labels(labels), "height": labels.shape[0], "width": labels.shape[1], "label_values": metadata.get("label_values", LABELS), "metadata": metadata}


@admin.get("/labels/{lv_id}/coverage")
def label_coverage(lv_id: int, conn=Depends(conn_dep)):
    lv = svc.get_label_version(conn, lv_id)
    source = lv["parent_id"] or lv_id
    return {"saved_slices": [r[0] for r in conn.execute("SELECT slice_index FROM annotation_coverage WHERE label_version_id=? ORDER BY slice_index", (source,))]}


@admin.post("/labels/{lv_id}/slices/{index}/medsam")
def medsam_slice(lv_id: int, index: int, body: ModelBoxIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .model_runtime import predict
    from .store import load_case
    lv = svc.get_label_version(conn, lv_id)
    if lv["source"] != "auto_candidate" or lv["review_status"] != "pending":
        raise HTTPException(409, "已完成的标注不可直接修改")
    case = load_case(lv["case_id"])
    from .imaging import n_slices
    if not 0 <= index < n_slices(case.image.shape, lv["plane"]):
        raise HTTPException(422, "切片位置超出范围")
    result = predict(case.image_slice(lv["plane"], index), body.box)
    provenance = {k: v for k, v in result.items() if k != "mask"}
    provenance.update({"slice_index": index, "state": "preview_generated"})
    provenance.update(body.model_dump(exclude_none=True, exclude={"box"}))
    with dbm.transaction(conn):
        conn.execute("INSERT INTO model_inferences(label_version_id,slice_index,metadata_json,created_at) VALUES (?,?,?,?)",
                     (lv_id, index, json.dumps(provenance, ensure_ascii=False), dbm.now_iso()))
    return result


@admin.get("/labels/{lv_id}/slices/{index}/cortex-review/boxes")
def cortex_box_history(lv_id: int, index: int, conn=Depends(conn_dep)):
    from .cortex_review import box_history
    return box_history(conn, lv_id, index)


@admin.post("/labels/{lv_id}/slices/{index}/cortex-review")
def cortex_review_slice(lv_id: int, index: int, body: ClassSliceIn, conn=Depends(conn_dep)):
    from .cortex_review import review
    return review(conn, lv_id, index, body)


@admin.post("/labels/{lv_id}/slices/{index}/cortex-review/box")
def cortex_box_review(lv_id: int, index: int, body: CortexBoxIn, conn=Depends(conn_dep)):
    from .cortex_review import review
    return review(conn, lv_id, index, body, box_prompt=True)

@admin.get("/workflow/runs")
def workflow_runs(conn=Depends(conn_dep)):
    from .workflow import list_runs
    return list_runs(conn)


@admin.get("/workflow/versions/{version_id}")
def annotation_version(version_id: int, conn=Depends(conn_dep)):
    from .workflow import run_for_version
    return run_for_version(conn, version_id)


@admin.post("/workflow/versions/{version_id}/reopen")
def reopen_annotation_version(version_id: int, body: ReopenIn, conn=Depends(conn_dep)):
    from .workflow import reopen_version
    return reopen_version(conn, version_id, body.request_id)


@admin.post("/workflow/plan")
def workflow_plan(body: WorkflowIn, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .workflow import plan
    return plan(conn, settings, body.case_id, body.instruction, body.method)


@admin.post("/workflow/runs/{run_id}/execute")
def workflow_execute(run_id: str, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .workflow import execute
    return execute(conn, settings, run_id)


@admin.get("/labels/{lv_id}/evaluation")
def label_evaluation(lv_id: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .workflow import evaluate
    return evaluate(conn, settings, lv_id)


@admin.get("/labels/{lv_id}/export")
def label_export(lv_id: int, conn=Depends(conn_dep), settings: Settings = Depends(settings_dep)):
    from .workflow import export_label
    return Response(export_label(conn, settings, lv_id), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="annotation-{lv_id}.zip"'})

imaging_routes.mount(admin, conn_dep, settings_dep)
private_datasets.mount(admin, conn_dep, settings_dep)

def create_app(settings: Settings | None = None, *, integrated=False) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="智溯医影 API", version=APP_VERSION,
                  description="医学影像标注与训练工作台（演示用途，非临床诊断）。" + ROLE_NOTE)
    app.state.settings = settings
    connection = dbm.connect(settings.db_path)
    try:
        dbm.init_schema(connection)
        collaboration = bool(connection.execute("SELECT 1 FROM collab_users LIMIT 1").fetchone())
        if collaboration:
            collab_runs.recover_interrupted(connection)
    finally:
        connection.close()

    @app.exception_handler(svc.ServiceError)
    async def _svc_err(_: Request, exc: svc.ServiceError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.exception_handler(FileNotFoundError)
    async def _fnf(_: Request, exc: FileNotFoundError):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(IndexError)
    async def _idx(_: Request, exc: IndexError):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValueError)
    async def _val(_: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/health")
    def health():
        ok = settings.db_path.is_file() and settings.report_path.is_file()
        return {"status": "ok" if ok or collaboration else "data_not_initialized", "imaging_workspace": "ready",
                "learning_data_initialized": ok, "db": str(settings.db_path.name)}

    def legacy_only(conn=Depends(conn_dep)):
        # A collaboration database must never be exposed via the old demo headers.
        if conn.execute("SELECT 1 FROM collab_users LIMIT 1").fetchone():
            raise HTTPException(403, "协作数据库不开放旧演示接口，请使用协作账号登录")

    guards = [Depends(legacy_only)]
    if integrated and not collaboration:
        from . import platform
        guards.insert(0, Depends(platform.mount(app, settings)))
    else:
        collab_routes.mount(app, conn_dep, settings_dep, collaboration=collaboration)
    app.include_router(api, dependencies=guards)
    app.include_router(admin, dependencies=guards)

    dist = settings.frontend_dist
    if dist.is_dir():
        index_html = dist / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404, "接口不存在")
            target = (dist / full_path).resolve()
            if full_path and target.is_file() and target != index_html.resolve() and str(target).startswith(str(dist.resolve())):
                return FileResponse(target)
            # All SPA routes must resolve the current build's hashed JS and CSS.
            return FileResponse(index_html, headers={"Cache-Control": "no-store"})

    return BodySizeLimit(app, settings.max_body_bytes)  # type: ignore[return-value]


app = create_app(integrated=True)
