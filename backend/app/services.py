"""业务逻辑：题目、作答、评分、提示、推荐、统计、标签管理。API 层只负责参数与权限。"""
from __future__ import annotations

import io
import json
import sqlite3
import zlib
from datetime import datetime, timezone

import nibabel as nib
import numpy as np

from . import datasets as dsm
from . import db as dbm
from .config import Settings, load_dataset_config
from .imaging import (PLANE_ZH, MaskFormatError, decode_mask, encode_labels, encode_mask, extract_slice,
                      n_slices, normalize_intensity, pack_blob, pack_label_layers, unpack_blob)
from .retrieval import compute_feature, load_index
from .scoring import METRIC_NOTE, aggregate, build_feedback, error_map, score_slice
from .store import load_case

USER_ID = "demo_student"  # 首版为本地单用户演示

SOURCE_ZH = {"dataset_gt": "数据集原始标注", "auto_candidate": "自动/导入候选标注", "reviewed_label": "复核确认标注"}
STATUS_ZH = {"verified": "已核验", "pending": "待复核", "approved": "已通过（已生成复核版本）", "rejected": "已驳回"}


class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _cfg(settings: Settings) -> dict:
    return load_dataset_config(settings)


def _case_dataset(case_id: str) -> str:
    meta = load_case(case_id).meta
    if meta.get("private"):
        raise ServiceError(403, "请通过私有数据集工作区打开该样本")
    return meta.get("dataset_id") or dsm.DEFAULT_DATASET_ID


def _ctx(settings: Settings, case_id: str, conn=None) -> tuple[Settings, dict]:
    """按病例所属数据集返回 (该数据集的 Settings, 该数据集的配置)。"""
    s = dsm.settings_for(settings, _case_dataset(case_id), conn)
    return s, load_dataset_config(s)


def _cfg_case(settings: Settings, case_id: str, conn=None) -> dict:
    return _ctx(settings, case_id, conn)[1]


# ================================================================ 影像数据

def slice_payload(case_id: str, plane: str, index: int) -> dict:
    case = load_case(case_id)
    if not 0 <= index < n_slices(case.image.shape, plane):
        raise ServiceError(404, f"切片索引 {index} 超出范围（共 {n_slices(case.image.shape, plane)} 张）")
    img = case.image_slice(plane, index)
    h, w = img.shape
    return {
        "case_id": case_id, "plane": plane, "slice_index": index, "height": h, "width": w,
        "data": np.round(img, 2).ravel().tolist(),
        "total_slices": n_slices(case.image.shape, plane),
        "p_low": case.meta["p_low"], "p_high": case.meta["p_high"],
        "vmin": case.meta["intensity_min"], "vmax": case.meta["intensity_max"],
        "spacing_mm": list(case.spacing2d(plane)),
        "orientation": case.orientation(plane),
    }


def thumbnail_png(case_id: str, plane: str, index: int) -> bytes:
    from PIL import Image
    from .imaging import normalize_intensity
    case = load_case(case_id)
    img = normalize_intensity(case.image_slice(plane, index), case.meta["p_low"], case.meta["p_high"])
    im = Image.fromarray((img * 255).astype(np.uint8))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


# ================================================================ 标签版本

def get_label_version(conn: sqlite3.Connection, lv_id: int) -> dict:
    row = conn.execute("SELECT * FROM label_versions WHERE id=?", (lv_id,)).fetchone()
    if row is None:
        raise ServiceError(404, f"标签版本 {lv_id} 不存在")
    return dict(row)


def label_mask(conn: sqlite3.Connection, settings: Settings, lv: dict, index: int) -> np.ndarray:
    case = load_case(lv["case_id"])
    if lv["storage"] == "case_npz":
        return case.target_slice(lv["plane"], index, _cfg_case(settings, lv["case_id"], conn)["training_target"]["foreground_labels"])
    h, w = case.slice_hw(lv["plane"])
    row = conn.execute("SELECT * FROM label_slices WHERE label_version_id=? AND slice_index=?",
                       (lv["id"], index)).fetchone()
    if row is None:
        return np.zeros((h, w), np.uint8)
    return unpack_blob(row["mask"], row["height"], row["width"])


def label_parts(lv: dict, index: int, cfg: dict | None = None) -> np.ndarray | None:
    """原始分部标签（如海马前/后部）只对数据集 GT 可用，且仅在数据集配置了 parts_feedback 时返回。"""
    if lv["source"] != "dataset_gt" or (cfg is not None and not cfg.get("parts_feedback")):
        return None
    return load_case(lv["case_id"]).label_slice(lv["plane"], index)


def label_info(lv: dict) -> dict:
    return {"id": lv["id"], "source": lv["source"], "source_zh": SOURCE_ZH[lv["source"]],
            "version": lv["version"], "review_status": lv["review_status"],
            "review_status_zh": STATUS_ZH[lv["review_status"]], "method": lv["method"],
            "created_at": lv["created_at"], "created_by": lv["created_by"], "notes": lv["notes"],
            "parent_id": lv["parent_id"]}


# ================================================================ 题目

def _exercise_row(conn, ex_id: int, *, student: bool) -> dict:
    row = conn.execute("SELECT * FROM exercises WHERE id=?", (ex_id,)).fetchone()
    if row is None:
        raise ServiceError(404, f"题目 {ex_id} 不存在")
    ex = dict(row)
    if student and ex["status"] != "published":
        raise ServiceError(404, f"题目 {ex_id} 未发布或已停用")
    ex["target_slices"] = json.loads(ex["target_slices_json"])
    return ex


def _bookmarks(conn) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {}
    for r in conn.execute("SELECT exercise_id, kind FROM bookmarks WHERE user_id=?", (USER_ID,)):
        out.setdefault(r["exercise_id"], set()).add(r["kind"])
    return out


def _attempt_stats(conn) -> dict[int, dict]:
    out: dict[int, dict] = {}
    rows = conn.execute(
        "SELECT a.exercise_id, a.status, a.id, a.submitted_at, s.dice, s.max_hint_level FROM attempts a"
        " LEFT JOIN scores s ON s.attempt_id = a.id WHERE a.user_id=? ORDER BY a.id", (USER_ID,)).fetchall()
    for r in rows:
        st = out.setdefault(r["exercise_id"], {"attempts": 0, "submitted": 0, "in_progress": False,
                                                "best_dice": None, "latest_dice": None, "last_at": None})
        st["attempts"] += 1
        if r["status"] == "in_progress":
            st["in_progress"] = True
        else:
            st["submitted"] += 1
            st["latest_dice"] = r["dice"]
            st["last_at"] = r["submitted_at"]
            st["best_dice"] = r["dice"] if st["best_dice"] is None else max(st["best_dice"], r["dice"])
    return out


def _dataset_cfgs(conn, settings: Settings) -> dict[str, dict]:
    out = {}
    for r in conn.execute("SELECT DISTINCT dataset_id FROM cases"):
        try:
            out[r["dataset_id"]] = load_dataset_config(dsm.settings_for(settings, r["dataset_id"], conn))
        except (KeyError, FileNotFoundError):
            continue
    return out


def list_exercises(conn, settings: Settings, *, filter_: str = "all", mode: str = "all",
                   include_unpublished: bool = False, dataset: str | None = None) -> list[dict]:
    cfgs = _dataset_cfgs(conn, settings)
    q = ("SELECT e.*, c.dataset_id, (SELECT slice_index FROM slices s WHERE s.case_id=e.case_id AND s.plane=e.plane"
         " AND s.is_target=1 ORDER BY fg_area_px DESC LIMIT 1) AS thumb_slice FROM exercises e"
         " JOIN cases c ON c.case_id=e.case_id")
    args: tuple = ()
    if dataset:
        q += " WHERE c.dataset_id=?"
        args = (dataset,)
    rows = [dict(r) for r in conn.execute(q + " ORDER BY e.mode DESC, e.id", args)]
    bms = _bookmarks(conn)
    stats = _attempt_stats(conn)
    out = []
    for e in rows:
        if not include_unpublished and e["status"] != "published":
            continue
        if mode != "all" and e["mode"] != mode:
            continue
        cfg = cfgs.get(e["dataset_id"])
        if cfg is None:
            continue
        st = stats.get(e["id"], {"attempts": 0, "submitted": 0, "in_progress": False, "best_dice": None,
                                 "latest_dice": None, "last_at": None})
        state = "done" if st["submitted"] else ("in_progress" if st["in_progress"] else "not_started")
        kinds = bms.get(e["id"], set())
        item = {
            "id": e["id"], "title": e["title"], "case_id": e["case_id"], "mode": e["mode"],
            "plane": e["plane"], "plane_zh": PLANE_ZH[e["plane"]],
            "target": e["target"], "target_name": cfg["training_target"]["name"],
            "dataset_id": e["dataset_id"], "dataset_name": cfg["dataset"]["name"],
            "n_targets": len(json.loads(e["target_slices_json"])), "thumb_slice": e["thumb_slice"],
            "status": e["status"], "state": state, "attempts": st["attempts"], "submitted": st["submitted"],
            "best_dice": st["best_dice"], "latest_dice": st["latest_dice"], "last_at": st["last_at"],
            "favorite": "favorite" in kinds, "mistake": "mistake" in kinds,
        }
        if filter_ == "todo" and state == "done":
            continue
        if filter_ == "done" and state != "done":
            continue
        if filter_ == "favorite" and not item["favorite"]:
            continue
        if filter_ == "mistake" and not item["mistake"]:
            continue
        out.append(item)
    return out


def exercise_detail(conn, settings: Settings, ex_id: int) -> dict:
    """学生视角题目详情。注意：不包含标准答案、教学说明（提示三）或任何标签派生数据。"""
    ex = _exercise_row(conn, ex_id, student=True)
    cfg = _cfg_case(settings, ex["case_id"], conn)
    case = load_case(ex["case_id"])
    h, w = case.slice_hw(ex["plane"])
    kinds = _bookmarks(conn).get(ex_id, set())
    return {
        "id": ex["id"], "title": ex["title"], "case_id": ex["case_id"], "mode": ex["mode"],
        "plane": ex["plane"], "plane_zh": PLANE_ZH[ex["plane"]],
        "target": ex["target"], "target_name": cfg["training_target"]["name"],
        "target_description": cfg["training_target"]["description"],
        "dataset_id": cfg.get("id", dsm.DEFAULT_DATASET_ID), "dataset_name": cfg["dataset"]["name"],
        "instructions": ex["instructions"],
        "n_slices": n_slices(case.image.shape, ex["plane"]), "height": h, "width": w,
        "spacing_mm": list(case.spacing2d(ex["plane"])), "orientation": case.orientation(ex["plane"]),
        "target_slices": ex["target_slices"],
        "answer_label_version_id": ex["answer_label_version_id"],
        "hints_allowed": ex["mode"] == "practice",
        "favorite": "favorite" in kinds, "mistake": "mistake" in kinds,
    }


# ================================================================ 作答

def _attempt(conn, attempt_id: int) -> dict:
    row = conn.execute("SELECT * FROM attempts WHERE id=? AND user_id=?", (attempt_id, USER_ID)).fetchone()
    if row is None:
        raise ServiceError(404, f"作答记录 {attempt_id} 不存在")
    return dict(row)


def start_attempt(conn, settings: Settings, ex_id: int, new: bool) -> dict:
    ex = _exercise_row(conn, ex_id, student=True)
    if not new:
        row = conn.execute("SELECT id FROM attempts WHERE exercise_id=? AND user_id=? AND status='in_progress'"
                           " ORDER BY id DESC LIMIT 1", (ex_id, USER_ID)).fetchone()
        if row:
            return attempt_state(conn, settings, row["id"])
    with dbm.transaction(conn):
        # 同一题目只保留一个进行中的作答
        n = conn.execute("SELECT COUNT(*) FROM attempts WHERE exercise_id=? AND user_id=?",
                         (ex_id, USER_ID)).fetchone()[0]
        existing = conn.execute("SELECT id FROM attempts WHERE exercise_id=? AND user_id=? AND status='in_progress'",
                                (ex_id, USER_ID)).fetchall()
        for r in existing:  # 重新开始时丢弃旧草稿作答
            conn.execute("DELETE FROM attempt_masks WHERE attempt_id=?", (r["id"],))
            conn.execute("DELETE FROM hint_usages WHERE attempt_id=?", (r["id"],))
            conn.execute("DELETE FROM attempts WHERE id=?", (r["id"],))
            n -= 1
        now = dbm.now_iso()
        cur = conn.execute(
            "INSERT INTO attempts(exercise_id, user_id, attempt_no, mode, status, answer_label_version_id,"
            " started_at, updated_at) VALUES (?,?,?,?, 'in_progress', ?, ?, ?)",
            (ex_id, USER_ID, n + 1, ex["mode"], ex["answer_label_version_id"], now, now))
    return attempt_state(conn, settings, cur.lastrowid)


def _hints_for(conn, attempt_id: int) -> list[dict]:
    return [{"level": r["level"], "slice_index": r["slice_index"], "used_at": r["used_at"]}
            for r in conn.execute("SELECT * FROM hint_usages WHERE attempt_id=? ORDER BY id", (attempt_id,))]


def attempt_state(conn, settings: Settings, attempt_id: int) -> dict:
    a = _attempt(conn, attempt_id)
    masks = [{"slice_index": r["slice_index"], "height": r["height"], "width": r["width"],
              "mask": encode_mask(unpack_blob(r["mask"], r["height"], r["width"])), "updated_at": r["updated_at"]}
             for r in conn.execute("SELECT * FROM attempt_masks WHERE attempt_id=? ORDER BY slice_index",
                                   (attempt_id,))]
    score = conn.execute("SELECT dice, iou FROM scores WHERE attempt_id=?", (attempt_id,)).fetchone()
    return {
        "id": a["id"], "exercise_id": a["exercise_id"], "attempt_no": a["attempt_no"], "mode": a["mode"],
        "status": a["status"], "answer_label_version_id": a["answer_label_version_id"],
        "started_at": a["started_at"], "updated_at": a["updated_at"], "submitted_at": a["submitted_at"],
        "masks": masks, "hints": _hints_for(conn, attempt_id),
        "score": dict(score) if score else None,
    }


def _validate_masks(conn, ex: dict, attempt: dict, label_version_id: int, masks: list[dict]) -> dict[int, np.ndarray]:
    if label_version_id != attempt["answer_label_version_id"]:
        raise ServiceError(409, f"提交绑定的标签版本 {label_version_id} 与本次作答绑定的版本 "
                                f"{attempt['answer_label_version_id']} 不一致，请刷新题目后重试")
    if ex["answer_label_version_id"] != attempt["answer_label_version_id"]:
        raise ServiceError(409, "教师已更新该题目的标准答案版本，本次作答已失效，请重新开始作答")
    case = load_case(ex["case_id"])
    h, w = case.slice_hw(ex["plane"])
    targets = set(ex["target_slices"])
    out: dict[int, np.ndarray] = {}
    for i, m in enumerate(masks):
        si = m["slice_index"]
        if si in out:
            raise ServiceError(422, f"masks[{i}]：切片 {si} 重复提交")
        if si not in targets:
            raise ServiceError(422, f"masks[{i}]：切片 {si} 不是该题的目标切片（目标切片：{sorted(targets)}）")
        if (m["height"], m["width"]) != (h, w):
            raise ServiceError(422, f"masks[{i}]：掩膜尺寸 {m['height']}×{m['width']} 与切片尺寸 {h}×{w} 不一致")
        try:
            out[si] = decode_mask(m["mask"], h, w)
        except MaskFormatError as exc:
            raise ServiceError(422, f"masks[{i}]（切片 {si}）：{exc}") from exc
    return out


def save_draft(conn, settings: Settings, attempt_id: int, label_version_id: int, masks: list[dict]) -> dict:
    a = _attempt(conn, attempt_id)
    if a["status"] != "in_progress":
        raise ServiceError(409, "该作答已提交，不能再修改草稿")
    ex = _exercise_row(conn, a["exercise_id"], student=True)
    decoded = _validate_masks(conn, ex, a, label_version_id, masks)
    now = dbm.now_iso()
    with dbm.transaction(conn):
        for si, m in decoded.items():
            conn.execute(
                "INSERT INTO attempt_masks(attempt_id, slice_index, height, width, mask, updated_at)"
                " VALUES (?,?,?,?,?,?) ON CONFLICT(attempt_id, slice_index) DO UPDATE SET"
                " mask=excluded.mask, height=excluded.height, width=excluded.width, updated_at=excluded.updated_at",
                (attempt_id, si, m.shape[0], m.shape[1], pack_blob(m), now))
        conn.execute("UPDATE attempts SET updated_at=? WHERE id=?", (now, attempt_id))
    return {"saved_at": now, "slices": sorted(decoded)}


def submit_attempt(conn, settings: Settings, attempt_id: int, label_version_id: int, masks: list[dict]) -> dict:
    a = _attempt(conn, attempt_id)
    if a["status"] != "in_progress":
        raise ServiceError(409, "该作答已提交过，请查看结果或重新练习")
    ex = _exercise_row(conn, a["exercise_id"], student=True)
    cfg = _cfg_case(settings, ex["case_id"], conn)
    decoded = _validate_masks(conn, ex, a, label_version_id, masks)
    lv = get_label_version(conn, a["answer_label_version_id"])
    if lv["source"] not in ("dataset_gt", "reviewed_label") or lv["review_status"] not in ("verified", "approved"):
        raise ServiceError(409, "该题目的答案标签未经核验，不能用于评分")
    case = load_case(ex["case_id"])
    h, w = case.slice_hw(ex["plane"])
    spacing = case.spacing2d(ex["plane"])
    tol = cfg["scoring"]["boundary_tolerance_px"]
    per_slice = []
    for si in ex["target_slices"]:
        pred = decoded.get(si, np.zeros((h, w), np.uint8))  # 未提交的目标切片按空掩膜处理
        gt = label_mask(conn, settings, lv, si)
        s = score_slice(pred, gt, label_parts(lv, si, cfg), spacing, tol)
        s["slice_index"] = si
        s["submitted"] = si in decoded
        per_slice.append(s)
    summary = aggregate(per_slice, spacing[0] * spacing[1])
    feedback = build_feedback(summary, per_slice, tol * min(spacing), cfg.get("parts_feedback"))
    hints = _hints_for(conn, attempt_id)
    max_hint = max((x["level"] for x in hints), default=0)
    now = dbm.now_iso()
    with dbm.transaction(conn):
        for si in ex["target_slices"]:
            m = decoded.get(si, np.zeros((h, w), np.uint8))
            conn.execute(
                "INSERT INTO attempt_masks(attempt_id, slice_index, height, width, mask, updated_at)"
                " VALUES (?,?,?,?,?,?) ON CONFLICT(attempt_id, slice_index) DO UPDATE SET mask=excluded.mask,"
                " updated_at=excluded.updated_at", (attempt_id, si, h, w, pack_blob(m), now))
        conn.execute(
            "INSERT INTO scores(attempt_id, label_version_id, dice, iou, pred_area_mm2, gt_area_mm2, area_diff_mm2,"
            " missed_fraction, extra_fraction, max_hint_level, summary_json, per_slice_json, feedback_json, scored_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, lv["id"], summary["dice"], summary["iou"], summary["pred_area_mm2"], summary["gt_area_mm2"],
             summary["area_diff_mm2"], summary["missed_fraction"], summary["extra_fraction"], max_hint,
             json.dumps(summary), json.dumps(per_slice), json.dumps(feedback, ensure_ascii=False), now))
        conn.execute("UPDATE attempts SET status='submitted', submitted_at=?, updated_at=? WHERE id=?",
                     (now, now, attempt_id))
    return attempt_result(conn, settings, attempt_id)


def attempt_result(conn, settings: Settings, attempt_id: int) -> dict:
    a = _attempt(conn, attempt_id)
    if a["status"] != "submitted":
        raise ServiceError(409, "该作答尚未提交，提交后才能查看标准答案与评分")
    sc = dict(conn.execute("SELECT * FROM scores WHERE attempt_id=?", (attempt_id,)).fetchone())
    ex = _exercise_row(conn, a["exercise_id"], student=False)
    cfg = _cfg_case(settings, ex["case_id"], conn)
    lv = get_label_version(conn, sc["label_version_id"])
    case = load_case(ex["case_id"])
    per_slice = json.loads(sc["per_slice_json"])
    slices = []
    for s in per_slice:
        si = s["slice_index"]
        row = conn.execute("SELECT * FROM attempt_masks WHERE attempt_id=? AND slice_index=?",
                           (attempt_id, si)).fetchone()
        pred = unpack_blob(row["mask"], row["height"], row["width"])
        gt = label_mask(conn, settings, lv, si)
        parts = label_parts(lv, si, cfg)
        slices.append({
            **s,
            "height": int(pred.shape[0]), "width": int(pred.shape[1]),
            "student_mask": encode_mask(pred), "gt_mask": encode_mask(gt),
            "gt_parts": encode_labels(parts) if parts is not None else None,
            "error_map": encode_labels(error_map(pred, gt)),
        })
    kinds = _bookmarks(conn).get(ex["id"], set())
    return {
        "attempt": {"id": a["id"], "attempt_no": a["attempt_no"], "mode": a["mode"],
                    "started_at": a["started_at"], "submitted_at": a["submitted_at"]},
        "exercise": {"id": ex["id"], "title": ex["title"], "case_id": ex["case_id"], "plane": ex["plane"],
                     "plane_zh": PLANE_ZH[ex["plane"]], "target_name": cfg["training_target"]["name"],
                     "dataset_id": cfg.get("id", dsm.DEFAULT_DATASET_ID), "dataset_name": cfg["dataset"]["name"],
                     "label_names": cfg["dataset"]["label_names"],
                     "mode": ex["mode"], "orientation": case.orientation(ex["plane"]),
                     "favorite": "favorite" in kinds, "mistake": "mistake" in kinds},
        "label_version": label_info(lv),
        "summary": json.loads(sc["summary_json"]),
        "feedback": json.loads(sc["feedback_json"]),
        "hints": _hints_for(conn, attempt_id), "max_hint_level": sc["max_hint_level"],
        "slices": slices,
        "metric_note": METRIC_NOTE,
        "color_legend": {"1": "正确覆盖", "2": "漏画（标准有、作答无）", "3": "多画（作答有、标准无）"},
        "suggest_mistake": sc["dice"] < cfg["scoring"]["mistake_dice_threshold"],
    }


# ================================================================ 提示与检索

def similar_slices(settings: Settings, case_id: str, plane: str | None, index: int, k: int | None = None) -> dict:
    ds, cfg = _ctx(settings, case_id)
    plane = plane or cfg["plane"]
    rcfg = cfg["retrieval"]
    idx = load_index(ds.retrieval_dir)  # 每个数据集有独立的参考库与检索索引
    case = load_case(case_id)
    q = compute_feature(case.image_slice(plane, index), case.meta["p_low"], case.meta["p_high"], rcfg)
    hits = idx.search(q, plane=plane, modality=case.meta["modality"], target=cfg["training_target"]["id"],
                      exclude_case_ids={case_id}, k=k or rcfg["top_k"])
    best = hits[0]["cosine"] if hits else 1.0
    for rank, hcase in enumerate(hits, 1):
        hcase["rank"] = rank
        hcase["relative_to_top1"] = round(hcase["cosine"] / best, 4) if best > 0 else None
    return {
        "query": {"case_id": case_id, "plane": plane, "slice_index": index},
        "method": {
            "id": rcfg["method_id"],
            "description": "在同一数据集的学习参考库中，按成像类型、切面、训练目标筛选后，计算归一化灰度与 HOG 梯度方向特征，"
                           "用余弦相似度排序，每个参考病例最多返回一张切片。查询只使用当前切片的影像强度，"
                           "不使用任何标准答案。",
            "excluded": "已排除当前影像本身；数据集无可靠受试者映射，无法排除同一受试者的其他影像。",
            "score_note": "余弦相似度未经校准，仅表示影像外观的相对相似程度，不代表医学正确概率。",
        },
        "results": hits,
    }


def use_hint(conn, settings: Settings, attempt_id: int, level: int, slice_index: int | None) -> dict:
    a = _attempt(conn, attempt_id)
    if a["status"] != "in_progress":
        raise ServiceError(409, "作答已提交，提示不再可用")
    ex = _exercise_row(conn, a["exercise_id"], student=True)
    if ex["mode"] != "practice":
        raise ServiceError(403, "测验模式不提供提示")
    used = {h["level"] for h in _hints_for(conn, attempt_id)}
    if level > 1 and (level - 1) not in used:
        raise ServiceError(409, f"请先使用提示{'一二'[level - 2]}，再使用提示{'二三'[level - 2]}")
    content: dict = {"level": level}
    detail: dict = {}
    if level in (1, 2):
        if slice_index is None:
            raise ServiceError(422, "提示一/二需要指定 slice_index")
        case = load_case(ex["case_id"])
        if not 0 <= slice_index < n_slices(case.image.shape, ex["plane"]):
            raise ServiceError(422, f"slice_index {slice_index} 超出范围")
        sim = similar_slices(settings, ex["case_id"], ex["plane"], slice_index)
        refs = []
        for hit in sim["results"]:
            ref = {**hit, "image": slice_payload(hit["case_id"], hit["plane"], hit["slice_index"])}
            if level == 2:
                ref_case = load_case(hit["case_id"])
                ref["labels"] = encode_labels(ref_case.label_slice(hit["plane"], hit["slice_index"]))
            refs.append(ref)
        content.update({"method": sim["method"], "references": refs, "query_slice_index": slice_index})
        detail = {"references": [(h["case_id"], h["slice_index"], h["cosine"]) for h in sim["results"]]}
    else:
        content["teaching_note"] = ex["teaching_note"]
    with dbm.transaction(conn):
        conn.execute("INSERT INTO hint_usages(attempt_id, level, slice_index, detail_json, used_at) VALUES (?,?,?,?,?)",
                     (attempt_id, level, slice_index, json.dumps(detail), dbm.now_iso()))
    content["hints"] = _hints_for(conn, attempt_id)
    return content


# ================================================================ 历史、错题、推荐、统计

def history(conn) -> dict:
    rows = conn.execute(
        "SELECT a.id, a.exercise_id, a.attempt_no, a.mode, a.started_at, a.submitted_at, e.title, e.case_id,"
        " s.dice, s.iou, s.missed_fraction, s.extra_fraction, s.max_hint_level, s.pred_area_mm2, s.gt_area_mm2"
        " FROM attempts a JOIN exercises e ON e.id=a.exercise_id JOIN scores s ON s.attempt_id=a.id"
        " WHERE a.user_id=? AND a.status='submitted' ORDER BY a.submitted_at, a.id", (USER_ID,)).fetchall()
    items = [dict(r) for r in rows]
    hint_counts = {r["attempt_id"]: r["n"] for r in conn.execute(
        "SELECT attempt_id, COUNT(*) n FROM hint_usages GROUP BY attempt_id")}
    for it in items:
        it["hint_uses"] = hint_counts.get(it["id"], 0)
        it["assisted"] = it["max_hint_level"] > 0
    in_progress = [dict(r) for r in conn.execute(
        "SELECT a.id, a.exercise_id, a.attempt_no, a.started_at, a.updated_at, e.title FROM attempts a"
        " JOIN exercises e ON e.id=a.exercise_id WHERE a.user_id=? AND a.status='in_progress' ORDER BY a.updated_at DESC",
        (USER_ID,))]
    return {"attempts": items, "in_progress": in_progress}


def exercise_attempts(conn, ex_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT a.id, a.attempt_no, a.status, a.started_at, a.submitted_at, s.dice, s.iou, s.max_hint_level,"
        " s.missed_fraction, s.extra_fraction FROM attempts a LEFT JOIN scores s ON s.attempt_id=a.id"
        " WHERE a.exercise_id=? AND a.user_id=? ORDER BY a.id", (ex_id, USER_ID))]


def set_bookmark(conn, ex_id: int, kind: str, on: bool, note: str = "") -> dict:
    _exercise_row(conn, ex_id, student=False)
    with dbm.transaction(conn):
        if on:
            conn.execute("INSERT INTO bookmarks(exercise_id, user_id, kind, note, created_at) VALUES (?,?,?,?,?)"
                         " ON CONFLICT(exercise_id, user_id, kind) DO UPDATE SET note=excluded.note",
                         (ex_id, USER_ID, kind, note, dbm.now_iso()))
        else:
            conn.execute("DELETE FROM bookmarks WHERE exercise_id=? AND user_id=? AND kind=?", (ex_id, USER_ID, kind))
    return {"exercise_id": ex_id, "kind": kind, "on": on}


def _days_since(iso: str | None) -> float | None:
    if not iso:
        return None
    t = datetime.fromisoformat(iso)
    return (datetime.now(timezone.utc) - t).total_seconds() / 86400


def recommendations(conn, settings: Settings, limit: int = 8) -> dict:
    thr = _cfg(dsm.default_settings(settings))["scoring"]["mistake_dice_threshold"]
    exs = {e["id"]: e for e in list_exercises(conn, settings)}
    rows = conn.execute(
        "SELECT a.exercise_id, a.submitted_at, s.dice, s.missed_fraction, s.extra_fraction, s.max_hint_level"
        " FROM attempts a JOIN scores s ON s.attempt_id=a.id WHERE a.user_id=? AND a.status='submitted'"
        " ORDER BY a.submitted_at, a.id", (USER_ID,)).fetchall()
    per: dict[int, list] = {}
    for r in rows:
        per.setdefault(r["exercise_id"], []).append(dict(r))
    recs = []
    for ex_id, atts in per.items():
        if ex_id not in exs:
            continue
        latest = atts[-1]
        reasons, prio = [], 0
        if latest["dice"] < thr:
            prio += 3
            reasons.append(f"最近一次 Dice 为 {latest['dice']:.2f}，低于 {thr:.2f}")
        if exs[ex_id]["mistake"]:
            prio += 2
            reasons.append("已加入错题本")
        n_miss = sum(1 for x in atts if x["missed_fraction"] >= 0.15)
        if n_miss >= 2:
            prio += 2
            reasons.append(f"有 {n_miss} 次作答漏画比例 ≥ 15%")
        elif latest["missed_fraction"] >= 0.15:
            prio += 1
            reasons.append(f"最近一次漏画比例为 {latest['missed_fraction'] * 100:.0f}%")
        if latest["extra_fraction"] >= 0.15:
            prio += 1
            reasons.append(f"最近一次多画比例为 {latest['extra_fraction'] * 100:.0f}%")
        if latest["max_hint_level"] >= 2:
            prio += 1
            reasons.append(f"最近一次使用了提示{'一二三'[latest['max_hint_level'] - 1]}，建议尝试自主完成")
        days = _days_since(latest["submitted_at"])
        if days is not None and days >= 3 and latest["dice"] < 0.85:
            prio += 1
            reasons.append(f"距上次练习已 {days:.0f} 天")
        if prio > 0:
            recs.append({"exercise": exs[ex_id], "priority": prio, "reasons": reasons,
                         "latest_dice": latest["dice"], "attempts": len(atts)})
    recs.sort(key=lambda r: (-r["priority"], r["latest_dice"]))
    new = [e for e in exs.values() if e["state"] == "not_started" and e["mode"] == "practice"][:3]
    return {
        "rule": f"优先级 = 低分(<{thr:.2f}) +3、错题本 +2、多次漏画 +2、最近漏画/多画 +1、使用提示二/三 +1、"
                "超过 3 天未复习且 Dice<0.85 +1；同分按最近 Dice 从低到高排序。",
        "items": recs[:limit],
        "new_suggestions": [{"exercise": e, "reasons": ["尚未练习的新题目"]} for e in new],
    }


def home_summary(conn, settings: Settings) -> dict:
    h = history(conn)
    atts = h["attempts"]
    latest: dict[int, dict] = {}
    for a in atts:
        latest[a["exercise_id"]] = a
    n_pub = conn.execute("SELECT COUNT(*) FROM exercises WHERE status='published'").fetchone()[0]
    n_mistake = conn.execute("SELECT COUNT(*) FROM bookmarks WHERE user_id=? AND kind='mistake'",
                             (USER_ID,)).fetchone()[0]
    return {
        "published_exercises": n_pub,
        "submitted_attempts": len(atts),
        "completed_exercises": len(latest),
        "mean_latest_dice": (round(float(np.mean([a["dice"] for a in latest.values()])), 4) if latest else None),
        "independent_attempts": sum(1 for a in atts if not a["assisted"]),
        "assisted_attempts": sum(1 for a in atts if a["assisted"]),
        "mistakes": n_mistake,
        "in_progress": h["in_progress"][:3],
        "recent": list(reversed(atts[-5:])),
        "reference_cases": conn.execute("SELECT COUNT(*) FROM cases WHERE split='reference'").fetchone()[0],
    }


# ================================================================ 参考库

def reference_cases(conn, settings: Settings, dataset: str | None = None) -> list[dict]:
    out = []
    for ds_id, cfg in _dataset_cfgs(conn, settings).items():
        if dataset and ds_id != dataset:
            continue
        plane = cfg["plane"]
        rows = conn.execute(
            "SELECT c.case_id, c.shape_json, (SELECT slice_index FROM slices s WHERE s.case_id=c.case_id AND s.plane=?"
            " ORDER BY fg_area_px DESC LIMIT 1) AS thumb_slice, (SELECT COUNT(*) FROM slices s WHERE"
            " s.case_id=c.case_id AND s.plane=? AND s.qualifies=1) AS n_qualifying FROM cases c"
            " WHERE c.split='reference' AND c.dataset_id=? ORDER BY c.case_id", (plane, plane, ds_id)).fetchall()
        out += [dict(r) | {"shape": json.loads(r["shape_json"]), "dataset_id": ds_id,
                           "dataset_name": cfg["dataset"]["name"], "target_name": cfg["training_target"]["name"]}
                for r in rows]
    return out


def _require_reference(conn, case_id: str) -> dict:
    row = conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
    if row is None:
        raise ServiceError(404, f"病例 {case_id} 不存在")
    if row["split"] != "reference":
        raise ServiceError(403, f"病例 {case_id} 属于{'练习题库' if row['split'] == 'practice' else '独立评估集'}，"
                                "其标准答案不在学习参考库中开放")
    return dict(row)


def reference_case(conn, settings: Settings, case_id: str) -> dict:
    _require_reference(conn, case_id)
    cfg = _cfg_case(settings, case_id, conn)
    plane = cfg["plane"]
    case = load_case(case_id)
    sl = [dict(r) for r in conn.execute(
        "SELECT slice_index, fg_area_px, anterior_px, posterior_px, qualifies FROM slices WHERE case_id=? AND plane=?"
        " ORDER BY slice_index", (case_id, plane))]
    h, w = case.slice_hw(plane)
    return {"case_id": case_id, "plane": plane, "plane_zh": PLANE_ZH[plane], "n_slices": len(sl),
            "height": h, "width": w, "spacing_mm": list(case.spacing2d(plane)),
            "orientation": case.orientation(plane), "slices": sl,
            "label_names": cfg["dataset"]["label_names"], "label_source": SOURCE_ZH["dataset_gt"],
            "dataset_id": cfg.get("id", dsm.DEFAULT_DATASET_ID), "dataset_name": cfg["dataset"]["name"],
            "target_name": cfg["training_target"]["name"], "has_parts": bool(cfg.get("parts_feedback"))}


def reference_slice(conn, settings: Settings, case_id: str, index: int) -> dict:
    _require_reference(conn, case_id)
    plane = _cfg_case(settings, case_id, conn)["plane"]
    p = slice_payload(case_id, plane, index)
    p["labels"] = encode_labels(load_case(case_id).label_slice(plane, index))
    return p


def reference_frame(conn, case_id: str, plane: str, index: int | None) -> dict:
    _require_reference(conn, case_id)
    case = load_case(case_id)
    total = n_slices(case.image.shape, plane)
    index = total // 2 if index is None else index
    if not 0 <= index < total:
        raise ServiceError(404, "切片索引超出参考影像范围")
    image = case.image_slice(plane, index)
    gray = normalize_intensity(image, case.meta["p_low"], case.meta["p_high"])
    height, width = gray.shape
    return {
        "plane": plane, "slice_index": index, "total": total, "width": width, "height": height,
        "spacing": list(case.spacing2d(plane)), "orientation": case.orientation(plane),
        "image": encode_labels(np.rint(gray * 255)), "label_layers": pack_label_layers(case.label_slice(plane, index)),
    }


# ================================================================ 管理：题目与统计

def admin_exercises(conn, settings: Settings) -> list[dict]:
    items = list_exercises(conn, settings, include_unpublished=True)
    lvs = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM label_versions")}
    exs = {r["id"]: dict(r) for r in conn.execute("SELECT id, answer_label_version_id, teaching_note, instructions,"
                                                  " target_slices_json FROM exercises")}
    for it in items:
        e = exs[it["id"]]
        it["answer_label"] = label_info(lvs[e["answer_label_version_id"]])
        it["teaching_note"] = e["teaching_note"]
        it["instructions"] = e["instructions"]
        it["target_slices"] = json.loads(e["target_slices_json"])
    return items


def admin_update_exercise(conn, settings: Settings, ex_id: int, patch: dict) -> dict:
    ex = _exercise_row(conn, ex_id, student=False)
    sets, vals, reviews = [], [], []
    if patch.get("status") is not None:
        if patch["status"] not in ("draft", "published", "disabled"):
            raise ServiceError(422, "status 只能为 draft / published / disabled")
        sets.append("status=?")
        vals.append(patch["status"])
    for key in ("teaching_note", "instructions", "title"):
        if patch.get(key) is not None:
            text = patch[key].strip()
            if not text or len(text) > 4000:
                raise ServiceError(422, f"{key} 不能为空且不超过 4000 字")
            sets.append(f"{key}=?")
            vals.append(text)
    if patch.get("answer_label_version_id") is not None:
        lv = get_label_version(conn, patch["answer_label_version_id"])
        if lv["case_id"] != ex["case_id"] or lv["plane"] != ex["plane"]:
            raise ServiceError(422, "答案标签必须属于同一病例、同一切面")
        if not ((lv["source"] == "dataset_gt" and lv["review_status"] == "verified")
                or (lv["source"] == "reviewed_label" and lv["review_status"] == "approved")):
            raise ServiceError(422, "只有已核验的数据集标注或复核确认标注可以作为评分答案；未经复核的候选标注不可用于评分")
        sets.append("answer_label_version_id=?")
        vals.append(lv["id"])
        reviews.append(lv["id"])
    if not sets:
        raise ServiceError(422, "没有需要更新的字段")
    now = dbm.now_iso()
    with dbm.transaction(conn):
        conn.execute(f"UPDATE exercises SET {', '.join(sets)}, updated_at=? WHERE id=?", (*vals, now, ex_id))
        for lv_id in reviews:
            conn.execute("INSERT INTO label_reviews(label_version_id, action, actor, note, at) VALUES (?,?,?,?,?)",
                         (lv_id, "set_answer", "teacher", f"设为题目 {ex_id} 的评分答案", now))
    return next(e for e in admin_exercises(conn, settings) if e["id"] == ex_id)


def admin_preview(conn, settings: Settings, ex_id: int, index: int) -> dict:
    ex = _exercise_row(conn, ex_id, student=False)
    lv = get_label_version(conn, ex["answer_label_version_id"])
    p = slice_payload(ex["case_id"], ex["plane"], index)
    p["answer_mask"] = encode_mask(label_mask(conn, settings, lv, index))
    parts = label_parts(lv, index, _cfg_case(settings, ex["case_id"], conn))
    p["labels"] = encode_labels(parts) if parts is not None else None
    p["answer_label"] = label_info(lv)
    p["target_slices"] = ex["target_slices"]
    return p


def admin_stats(conn) -> dict:
    per = [dict(r) for r in conn.execute(
        "SELECT e.id, e.title, e.mode, e.status, COUNT(a.id) AS attempts, AVG(s.dice) AS mean_dice,"
        " MIN(s.dice) AS min_dice, MAX(s.dice) AS max_dice, SUM(CASE WHEN s.max_hint_level>0 THEN 1 ELSE 0 END)"
        " AS assisted FROM exercises e JOIN attempts a ON a.exercise_id=e.id AND a.status='submitted'"
        " JOIN scores s ON s.attempt_id=a.id GROUP BY e.id ORDER BY attempts DESC, e.id")]
    hints = {r["level"]: r["n"] for r in conn.execute("SELECT level, COUNT(*) n FROM hint_usages GROUP BY level")}
    tot = conn.execute("SELECT COUNT(*) n, AVG(dice) d FROM scores").fetchone()
    return {"per_exercise": per, "hint_usage_by_level": hints,
            "total_submitted": tot["n"], "mean_dice": tot["d"],
            "note": "统计来自本机真实作答记录；分数为轮廓一致性指标，不代表全部学习能力。"}


def import_status(conn, settings: Settings, dataset: str | None = None) -> dict:
    ds_id = dataset or dsm.DEFAULT_DATASET_ID
    try:
        ds = dsm.settings_for(settings, ds_id, conn) if ds_id != dsm.DEFAULT_DATASET_ID else dsm.default_settings(settings)
    except KeyError as exc:
        raise ServiceError(404, str(exc)) from exc
    report = json.loads(ds.report_path.read_text(encoding="utf-8")) if ds.report_path.is_file() else None
    case_q = "SELECT case_id FROM cases WHERE dataset_id=?"
    counts = {
        "cases": dict(conn.execute("SELECT split, COUNT(*) FROM cases WHERE dataset_id=? GROUP BY split",
                                   (ds_id,)).fetchall()),
        "exercises": dict(conn.execute(f"SELECT status, COUNT(*) FROM exercises WHERE case_id IN ({case_q})"
                                       " GROUP BY status", (ds_id,)).fetchall()),
        "label_versions": [dict(r) for r in conn.execute(
            f"SELECT source, review_status, COUNT(*) n FROM label_versions WHERE case_id IN ({case_q})"
            " GROUP BY source, review_status", (ds_id,))],
        "retrieval_entries": conn.execute(f"SELECT COUNT(*) FROM retrieval_index WHERE case_id IN ({case_q})",
                                          (ds_id,)).fetchone()[0],
    }
    runs = [dict(r) for r in conn.execute("SELECT id, started_at, finished_at FROM import_runs WHERE dataset_id=?"
                                          " ORDER BY id DESC LIMIT 5", (ds_id,))]
    return {"dataset_id": ds_id, "report": report, "db_counts": counts, "runs": runs}


# ================================================================ 数据集注册表

def datasets_overview(conn, settings: Settings) -> dict:
    from .adapters import adapter_list
    out = dsm.list_datasets(conn, settings)
    out["adapters"] = adapter_list()
    return out


def dataset_detail(conn, settings: Settings, ds_id: str) -> dict:
    d = next((x for x in dsm.list_datasets(conn, settings)["datasets"] if x["id"] == ds_id), None)
    if d is None:
        raise ServiceError(404, f"数据集 {ds_id} 不在目录中")
    if d["status"] != "catalog":
        try:
            spec = dsm.load_spec(settings, ds_id, conn)
            d["spec_summary"] = {"format": spec.get("format", "msd"), "plane": spec["plane"],
                                 "plane_zh": PLANE_ZH[spec["plane"]], "training_target": spec["training_target"],
                                 "label_names": spec["dataset"]["label_names"]}
        except (KeyError, FileNotFoundError):
            pass
    return d


def register_dataset(conn, settings: Settings, body: dict) -> dict:
    """注册新的数据集导入配置（不下载、不导入；导入需在服务器上运行 init_data.py --dataset <id>）。"""
    try:
        spec = dsm.validate_spec(body.get("spec"))
    except dsm.SpecError as exc:
        raise ServiceError(422, "数据集配置不合法：" + "；".join(exc.errors)) from exc
    sid = spec["id"]
    if dsm.catalog_entry(sid) is not None:
        raise ServiceError(409, f"数据集 {sid} 已在随源码发布的目录中，请直接修改 config/ 下的配置文件")
    if conn.execute("SELECT 1 FROM cases WHERE dataset_id=? LIMIT 1", (sid,)).fetchone():
        raise ServiceError(409, f"数据集 {sid} 已导入病例，不能覆盖其配置")
    meta = {k: (str(body.get(k))[:200] if body.get(k) else None)
            for k in ("region", "organ", "organ_en", "accent", "description")}
    if meta["accent"] and not __import__("re").fullmatch(r"#[0-9a-fA-F]{6}", meta["accent"]):
        raise ServiceError(422, "accent 必须是 #RRGGBB 颜色")
    now = dbm.now_iso()
    with dbm.transaction(conn):
        conn.execute(
            "INSERT INTO dataset_specs(id, spec_json, region, organ, organ_en, accent, description, registered_by,"
            " registered_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET spec_json=excluded.spec_json,"
            " region=excluded.region, organ=excluded.organ, organ_en=excluded.organ_en, accent=excluded.accent,"
            " description=excluded.description, registered_at=excluded.registered_at",
            (sid, json.dumps(spec, ensure_ascii=False), meta["region"], meta["organ"], meta["organ_en"],
             meta["accent"], meta["description"], "teacher", now))
    dsm.settings_for(settings, sid, conn)  # 物化配置文件，供导入脚本与无数据库连接的接口读取
    return dataset_detail(conn, settings, sid)


# ================================================================ 管理：候选标签

def case_labels(conn, case_id: str) -> list[dict]:
    if conn.execute("SELECT 1 FROM cases WHERE case_id=?", (case_id,)).fetchone() is None:
        raise ServiceError(404, f"病例 {case_id} 不存在")
    out = []
    for r in conn.execute("SELECT * FROM label_versions WHERE case_id=? ORDER BY id", (case_id,)):
        info = label_info(dict(r))
        info["reviews"] = [dict(x) for x in conn.execute(
            "SELECT action, actor, note, at FROM label_reviews WHERE label_version_id=? ORDER BY id", (r["id"],))]
        info["used_by_exercises"] = [x[0] for x in conn.execute(
            "SELECT id FROM exercises WHERE answer_label_version_id=?", (r["id"],))]
        out.append(info)
    return out


def _next_version(conn, case_id: str, plane: str, source: str) -> int:
    v = conn.execute("SELECT MAX(version) FROM label_versions WHERE case_id=? AND plane=? AND source=?",
                     (case_id, plane, source)).fetchone()[0]
    return (v or 0) + 1


def _store_label(conn, case_id: str, plane: str, source: str, status: str, method: str, masks: dict[int, np.ndarray],
                 actor: str, note: str, parent_id: int | None, action: str, *, in_transaction: bool = False) -> int:
    from contextlib import nullcontext
    now = dbm.now_iso()
    with (nullcontext() if in_transaction else dbm.transaction(conn)):
        cur = conn.execute(
            "INSERT INTO label_versions(case_id, plane, source, version, review_status, method, parent_id, storage,"
            " notes, created_by, created_at) VALUES (?,?,?,?,?,?,?,'db_slices',?,?,?)",
            (case_id, plane, source, _next_version(conn, case_id, plane, source), status, method, parent_id, note,
             actor, now))
        lv_id = cur.lastrowid
        conn.executemany("INSERT INTO label_slices(label_version_id, slice_index, height, width, mask) VALUES (?,?,?,?,?)",
                         [(lv_id, i, m.shape[0], m.shape[1], pack_blob(m)) for i, m in masks.items()])
        conn.execute("INSERT INTO label_reviews(label_version_id, action, actor, note, at) VALUES (?,?,?,?,?)",
                     (lv_id, action, actor, note, now))
    return lv_id


def generate_candidate(conn, settings: Settings, case_id: str) -> dict:
    from .segmentation import RetrievalLabelTransfer
    if conn.execute("SELECT 1 FROM cases WHERE case_id=?", (case_id,)).fetchone() is None:
        raise ServiceError(404, f"病例 {case_id} 不存在")
    ds, cfg = _ctx(settings, case_id, conn)
    svc = RetrievalLabelTransfer(load_index(ds.retrieval_dir), cfg["retrieval"], cfg["training_target"])
    masks = svc.predict_slices(load_case(case_id), cfg["plane"])
    lv_id = _store_label(conn, case_id, cfg["plane"], "auto_candidate", "pending", svc.method_id, masks, "teacher",
                         f"由{svc.display_name}生成，未经复核", None, "generate")
    return label_info(get_label_version(conn, lv_id))


def _safe_gunzip(data: bytes, limit: int = 64 * 1024 * 1024) -> bytes:
    if data[:2] != b"\x1f\x8b":
        return data
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(data, limit)
    if d.unconsumed_tail:
        raise ServiceError(413, "解压后的文件过大")
    return out


def import_candidate(conn, settings: Settings, case_id: str, filename: str, data: bytes, method: str) -> dict:
    if conn.execute("SELECT 1 FROM cases WHERE case_id=?", (case_id,)).fetchone() is None:
        raise ServiceError(404, f"病例 {case_id} 不存在")
    cfg = _cfg_case(settings, case_id, conn)
    plane = cfg["plane"]
    if not filename.endswith((".nii", ".nii.gz")):
        raise ServiceError(422, "只支持 .nii 或 .nii.gz 格式的候选标签")
    try:
        img = nib.Nifti1Image.from_bytes(_safe_gunzip(data))
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError(422, f"无法解析 NIfTI 文件：{exc}") from exc
    case = load_case(case_id)
    if tuple(img.shape[:3]) != tuple(case.meta["orig_shape"]) or len(img.shape) != 3:
        raise ServiceError(422, f"候选标签尺寸 {img.shape} 与原始影像 {tuple(case.meta['orig_shape'])} 不一致")
    if not np.allclose(img.affine, np.array(case.meta["orig_affine"]), atol=1e-3):
        raise ServiceError(422, "候选标签的仿射矩阵与原始影像不一致，可能来自其他影像或经过了重采样")
    canon = nib.as_closest_canonical(img)
    arr = np.asarray(canon.dataobj)
    if not np.all(np.isfinite(arr)):
        raise ServiceError(422, "候选标签包含 NaN/Inf")
    vol = (arr > 0).astype(np.uint8)
    masks = {i: extract_slice(vol, plane, i) for i in range(n_slices(vol.shape, plane))}
    method = (method or "imported").strip()[:80]
    lv_id = _store_label(conn, case_id, plane, "auto_candidate", "pending", f"imported:{method}", masks, "teacher",
                         f"从文件 {filename[:120]} 导入，未经复核", None, "import")
    return label_info(get_label_version(conn, lv_id))


def admin_label_slice(conn, settings: Settings, lv_id: int, index: int, include_gt: bool = False) -> dict:
    from .scoring import counts, overlap_metrics
    lv = get_label_version(conn, lv_id)
    m = label_mask(conn, settings, lv, index)
    p = slice_payload(lv["case_id"], lv["plane"], index)
    gt_row = conn.execute("SELECT * FROM label_versions WHERE case_id=? AND plane=? AND source='dataset_gt'"
                          " ORDER BY version DESC LIMIT 1", (lv["case_id"], lv["plane"])).fetchone()
    p["mask"] = encode_mask(m)
    p["label"] = label_info(lv)
    if include_gt and gt_row is not None:
        gt = label_mask(conn, settings, dict(gt_row), index)
        p["dataset_gt_mask"] = encode_mask(gt)
        p["dice_vs_dataset_gt"] = round(overlap_metrics(counts(m, gt))[0], 4)
    return p


def admin_edit_label_slice(conn, settings: Settings, lv_id: int, index: int, height: int, width: int,
                           mask_b64: str) -> dict:
    lv = get_label_version(conn, lv_id)
    if lv["source"] != "auto_candidate" or lv["review_status"] != "pending":
        raise ServiceError(409, "只有待复核的候选标签可以修改；数据集标注与已确认标注不可直接覆盖")
    case = load_case(lv["case_id"])
    h, w = case.slice_hw(lv["plane"])
    if (height, width) != (h, w):
        raise ServiceError(422, f"掩膜尺寸 {height}×{width} 与切片尺寸 {h}×{w} 不一致")
    if not 0 <= index < n_slices(case.image.shape, lv["plane"]):
        raise ServiceError(422, f"切片索引 {index} 超出范围")
    try:
        m = decode_mask(mask_b64, h, w)
    except MaskFormatError as exc:
        raise ServiceError(422, str(exc)) from exc
    with dbm.transaction(conn):
        conn.execute("INSERT INTO label_slices(label_version_id, slice_index, height, width, mask) VALUES (?,?,?,?,?)"
                     " ON CONFLICT(label_version_id, slice_index) DO UPDATE SET mask=excluded.mask",
                     (lv_id, index, h, w, pack_blob(m)))
        conn.execute("INSERT INTO label_reviews(label_version_id, action, actor, note, at) VALUES (?,?,?,?,?)",
                     (lv_id, "edit", "teacher", f"修改切片 {index}", dbm.now_iso()))
        conn.execute("INSERT OR REPLACE INTO annotation_resume(label_version_id,slice_index,label_value) VALUES (?,?,?)",
                     (lv_id, index, None))
        conn.execute("INSERT OR IGNORE INTO annotation_coverage(label_version_id,slice_index) VALUES (?,?)", (lv_id,index))
    return {"ok": True, "label_version_id": lv_id, "slice_index": index}


def approve_candidate(conn, settings: Settings, lv_id: int, note: str) -> dict:
    lv = get_label_version(conn, lv_id)
    if lv["source"] != "auto_candidate" or lv["review_status"] != "pending":
        raise ServiceError(409, "只有待复核的候选标签可以确认")
    if lv["method"] == "medsam_interactive_v1" and not conn.execute(
        "SELECT 1 FROM annotation_coverage WHERE label_version_id=? LIMIT 1", (lv_id,)).fetchone():
        raise ServiceError(409, "请先框选或勾画至少一片，再完成标注")
    masks = {r["slice_index"]: unpack_blob(r["mask"], r["height"], r["width"]) for r in conn.execute(
        "SELECT * FROM label_slices WHERE label_version_id=?", (lv_id,))}
    new_id = _store_label(conn, lv["case_id"], lv["plane"], "reviewed_label", "approved", lv["method"], masks,
                          "teacher", note or f"由候选标签 #{lv_id} 复核确认", lv_id, "approve")
    with dbm.transaction(conn):
        conn.execute("UPDATE label_versions SET review_status='approved' WHERE id=?", (lv_id,))
        conn.execute("INSERT INTO multiclass_edits(label_version_id,slice_index,labels,revision) SELECT ?,slice_index,labels,revision FROM multiclass_edits WHERE label_version_id=?", (new_id, lv_id))
        conn.execute("INSERT INTO label_reviews(label_version_id, action, actor, note, at) VALUES (?,?,?,?,?)",
                     (lv_id, "approve", "teacher", f"已确认，生成复核版本 #{new_id}", dbm.now_iso()))
    return label_info(get_label_version(conn, new_id))


def reject_candidate(conn, lv_id: int, note: str) -> dict:
    lv = get_label_version(conn, lv_id)
    if lv["source"] != "auto_candidate" or lv["review_status"] != "pending":
        raise ServiceError(409, "只有待复核的候选标签可以驳回")
    with dbm.transaction(conn):
        conn.execute("UPDATE label_versions SET review_status='rejected' WHERE id=?", (lv_id,))
        conn.execute("INSERT INTO label_reviews(label_version_id, action, actor, note, at) VALUES (?,?,?,?,?)",
                     (lv_id, "reject", "teacher", note or "驳回", dbm.now_iso()))
    return label_info(get_label_version(conn, lv_id))


def segmentation_services() -> list[dict]:
    from .segmentation import DeepModelService, RetrievalLabelTransfer
    return [{"method_id": c.method_id, "name": c.display_name, "available": c.available, "description": c.description}
            for c in (DeepModelService, RetrievalLabelTransfer)]
