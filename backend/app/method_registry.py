"""Configuration-driven image-only segmentation tasks and method dispatch."""
import json
from functools import lru_cache
from time import perf_counter

from . import store, target_volume
from .config import PROJECT_ROOT
from .segmentation_methods import pretrained, seeded
from .services import ServiceError

CATALOG = PROJECT_ROOT / "config" / "datasets" / "review_tasks" / "catalog.json"
NAMES = {"nnunet_v2_heart":"nnU-Net v2 左心房 MRI", "nnunet_v2_lung":"nnU-Net v2 原发肺肿瘤 CT",
         "nnunet_v2_hippocampus":"nnU-Net v2 海马亚区 MRI","seeded_region_growing":"带种子的框内区域生长", "bi_jros_direct":"Bi-JROS 全脑直接分割",
         "nnunet_v1_heart":"nnU-Net 左心房 MRI", "nnunet_v1_lung":"nnU-Net 原发肺肿瘤 CT",
         "nnunet_v1_hippocampus":"nnU-Net 海马亚区 MRI", "totalsegmentator_ct":"TotalSegmentator 腹部 CT",
         "totalsegmentator_mri":"TotalSegmentator 腹部 MRI"}


@lru_cache(maxsize=1)
def _catalog():
    return {task["task_id"]:task for task in json.loads(CATALOG.read_text(encoding="utf-8"))}


def tasks():
    return list(_catalog().values())


def _task(task_id):
    try:
        return _catalog()[task_id]
    except KeyError:
        raise ServiceError(422,"未知的分割任务") from None


def import_target(file,task_id,conn,settings):
    task = _task(task_id)
    meta = target_volume.register(file,task,conn,settings)
    return {**meta,"available_tasks":[t["task_id"] for t in tasks() if task_id in t["compatible_datasets"]],
            "labels":task["labels"],"protocol":task["protocol"],"label_schema_id":task["label_schema_id"]}


def _context(case_id,task_id,conn):
    task = _task(task_id)
    row = conn.execute("SELECT dataset_id,modality FROM cases WHERE case_id=?",(case_id,)).fetchone()
    if row is None:
        raise ServiceError(404,"病例不存在")
    modality = row[1].upper()
    if row[0] not in task["compatible_datasets"] or not modality.startswith(task["modality"]):
        raise ServiceError(422,"病例的数据集或模态与所选任务不匹配")
    case = store.load_image_case(case_id)
    return case,task


def _card(method,case,task):
    traditional = method == "seeded_region_growing"
    reason = None if traditional else pretrained.availability(method,case.image.shape,case.meta["canonical_affine"])
    ids = pretrained.target_ids(method,task)
    geometry = ("原图显示切面内连通生长" if traditional else
                "OASIS 指定网格 → 128³ → 原图" if method=="bi_jros_direct" else
                "发布权重配套物理间距、滑窗和逆变换")
    prompts = ["plane","slice_index","label_value","box"] if traditional else []
    return {"method_id":method,"name":NAMES[method],"available":reason is None,"reason":reason or "",
            "family":"traditional" if traditional else "supervised","modality":task["modality"],
            "target_ids":ids,"label_schema_id":task["label_schema_id"],"spatial_preprocessing":geometry,
            "coverage":{"scope":"roi" if traditional else "volume","target_ids":ids},
            "prompt_requirements":prompts,"optional_prompts":["foreground_points","background_points"] if traditional else [],
            "editable_tools":["box","brush"],"missing_target_ids":sorted(set(map(int,task["labels"]))-{0}-set(ids))}


def list_methods(case_id,task_id,conn,settings):
    case,task = _context(case_id,task_id,conn)
    return [_card(method,case,task) for method in task["methods"]]


def run_method(case_id,task_id,method_id,prompt,conn,settings):
    case,task = _context(case_id,task_id,conn)
    if method_id not in task["methods"]:
        raise ServiceError(422,"所选方法不适用于本任务")
    card = _card(method_id,case,task)
    if not card["available"]:
        raise ServiceError(409,card["reason"])
    start = perf_counter()
    if not isinstance(prompt,(dict,type(None))):
        raise ServiceError(422,"方法提示需要 JSON 对象")
    if method_id == "seeded_region_growing":
        result = seeded.segment(case.image,task,prompt or {})
    else:
        volume,metadata = pretrained.predict(case,task,method_id)
        result = {"volume":volume,"metadata":metadata,"coverage":{"scope":"volume","plane":task["plane"],
                  "target_ids":card["target_ids"]}}
    geometry = {key:case.meta[key] for key in ("shape","spacing_mm","canonical_affine","orig_shape","orig_affine",
                                                "native_to_canonical","canonical_to_native") if key in case.meta}
    result["metadata"].update(case_id=case_id,task_id=task_id,method_id=method_id,run_mode="fresh",
                              elapsed_seconds=perf_counter()-start,geometry=geometry,
                              label_schema_id=task["label_schema_id"],image_sha256=case.meta.get("sha256"))
    return result

