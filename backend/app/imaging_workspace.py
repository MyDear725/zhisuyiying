"""Immutable volume revisions for the multi-organ annotation workspace."""

import base64
import hashlib
import io
import json
import time
import uuid
import zlib
from contextlib import contextmanager, nullcontext

import numpy as np

from . import db
from .imaging import decode_mask, encode_mask, extract_slice, insert_slice
from .services import ServiceError


def fail(status, message):
    raise ServiceError(status, message)


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def write(conn):
    conn.execute("BEGIN IMMEDIATE")
    with db.transaction(conn):
        yield


def version(conn, vid):
    row = conn.execute("SELECT * FROM imaging_versions WHERE id=?", (vid,)).fetchone()
    if row is None:
        fail(404, "标注版本不存在")
    return dict(row)


def run_record(row):
    return {
        k: row[k]
        for k in ("run_id", "case_id", "task_id", "method_id", "plane", "revision", "completed")
    } | {
        "status": "succeeded",
        "label_version_id": row["id"],
        "coverage": json.loads(row["coverage"]),
        "metadata": json.loads(row["metadata"]),
    }


def store_content(conn, arrays):
    buf = io.BytesIO()
    np.savez(buf, **{str(k): v for k, v in arrays.items()})
    return conn.execute(
        "INSERT INTO imaging_contents(encoded) VALUES(?)", (zlib.compress(buf.getvalue(), 1),)
    ).lastrowid


def new_run(conn, rid, case_id, task_id, method, plane, data, coverage, metadata, sig, creation_request_id=None,
            *, in_transaction=False):
    arrays = {int(k): v for k, v in data.items()} if isinstance(data, dict) else {0: data}
    if not arrays or any(a.ndim != 3 or a.dtype.kind not in "biu" for a in arrays.values()):
        fail(422, "模型结果必须是三维整数标签或独立标签通道")
    if len({a.shape for a in arrays.values()}) != 1:
        fail(422, "各个标签通道需要相同的三维网格")
    if 0 in arrays:
        if len(arrays) != 1:
            fail(422, "互斥标签图与独立通道不能混用")
        if arrays[0].dtype == np.bool_:
            arrays = {0: arrays[0].astype(np.uint8)}
    elif any(k <= 0 or not np.isin(a, [0, 1]).all() for k, a in arrays.items()):
        fail(422, "独立标签通道必须使用正整数类别编号和二值掩膜")
    if in_transaction and not conn.in_transaction:
        raise RuntimeError("missing outer transaction")
    with nullcontext() if in_transaction else write(conn):
        if creation_request_id:
            existing = replay(conn, creation_request_id, sig)
            if existing:
                return existing
        row = conn.execute("SELECT * FROM imaging_versions WHERE run_id=?", (rid,)).fetchone()
        if row:
            if row["signature"] != sig:
                fail(409, "请求编号已用于其他输入")
            return run_record(row)
        cid = store_content(conn, arrays)
        vid = conn.execute(
            """INSERT INTO imaging_versions(run_id,case_id,task_id,method_id,plane,coverage,metadata,signature,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                case_id,
                task_id,
                method,
                plane,
                json.dumps(coverage),
                json.dumps(metadata),
                sig,
                db.now_iso(),
            ),
        ).lastrowid
        log_revision(conn, vid, 0, cid, "initial")
        result = run_record(version(conn, vid))
        if creation_request_id:
            record(conn, creation_request_id, sig, result)
    return result


def log_revision(conn, vid, rev, cid, action, plane=None, index=None, value=None, delta=None):
    eid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO imaging_history VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            vid,
            rev,
            cid,
            eid,
            plane,
            index,
            value,
            action,
            json.dumps(delta) if delta else None,
            db.now_iso(),
        ),
    )
    return eid


def volume(conn, vid, revision=None):
    rev = version(conn, vid)["revision"] if revision is None else revision
    row = conn.execute(
        """SELECT encoded FROM imaging_contents c JOIN imaging_history h ON h.content_id=c.id
                          WHERE h.version_id=? AND h.revision=?""",
        (vid, rev),
    ).fetchone()
    if not row:
        fail(404, "找不到指定的历史掩膜")
    with np.load(io.BytesIO(zlib.decompress(row[0])), allow_pickle=False) as z:
        return {int(k): z[k] for k in z.files}


def planes(arrays, plane, index, value):
    if 0 in arrays:
        labels = extract_slice(arrays[0], plane, index)
        return labels, labels == value, (labels != 0) & (labels != value)
    if value not in arrays:
        fail(422, "当前通道不在模型输出中")
    mask = extract_slice(arrays[value], plane, index).astype(bool)
    return mask.astype(np.int32) * value, mask, np.zeros_like(mask)


def writable(row, rev):
    if row["revision"] != rev or row["completed"]:
        fail(409, "版本已更新或已完成，请刷新或派生草稿")


def remember(conn, ctx, result, *, validate=None, scope=None):
    pid = uuid.uuid4().hex
    with write(conn):
        if validate is not None:
            validate()
        else:
            writable(version(conn, ctx["label_version_id"]), ctx["expected_revision"])
        now = int(time.time())
        conn.execute("DELETE FROM imaging_previews WHERE expires<?", (now,))
        conn.execute(
            "INSERT INTO imaging_previews VALUES(?,?,?,?,?,?)",
            (
                pid,
                ctx["label_version_id"],
                ctx["expected_revision"],
                json.dumps(ctx if scope is None else ctx | {"assignment_scope": scope}),
                json.dumps(result),
                now + 3600,
            ),
        )
    return result | {"preview_id": pid, "base_revision": ctx["expected_revision"]}


def rect(box, shape):
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(v) is not int for v in box):
        fail(422, "框坐标必须是四个整数")
    x, y, r, b = box
    if not (0 <= x < r <= shape[1] and 0 <= y < b <= shape[0]):
        fail(422, "框不在当前切片内")
    return x, y, r, b


def apply_patch(mask, patch, key, on, roi):
    if not patch:
        return
    x, y, r, b = rect(patch.get("bbox"), mask.shape)
    if not (roi[0] <= x and roi[1] <= y and r <= roi[2] and b <= roi[3]):
        fail(422, "修改超出本次框选范围")
    try:
        delta = decode_mask(patch[key], b - y, r - x).astype(bool)
    except (ValueError, KeyError, TypeError) as exc:
        raise ServiceError(422, "修改掩膜格式不正确") from exc
    mask[y:b, x:r][delta] = on


def compose(conn, body):
    p = conn.execute("SELECT * FROM imaging_previews WHERE id=?", (body.get("preview_id"),)).fetchone()
    if not p or p["expires"] < time.time():
        fail(410, "预览已过期，请复用原框重新预览")
    ctx, result = json.loads(p["context"]), json.loads(p["result"])
    v = version(conn, p["version_id"])
    writable(v, body.get("expected_revision"))
    if v["revision"] != p["revision"]:
        fail(409, "预览基于旧版本")
    arrays = volume(conn, v["id"], v["revision"])
    plane, index, value = ctx["plane"], ctx["slice_index"], ctx["label_value"]
    labels, before, protected = planes(arrays, plane, index, value)
    after = before.copy()
    regions = {r["region_id"]: r for r in result["regions"]}
    selected = body.get("accepted_region_ids", [])
    if not isinstance(selected, list) or any(
        not isinstance(i, str) or i not in regions for i in selected
    ):
        fail(422, "选区编号无效")
    roi = rect(ctx["box"], after.shape)
    for rid in selected:
        reg = regions[rid]
        apply_patch(after, reg, "add_mask", True, roi)
        apply_patch(after, reg, "remove_mask", False, roi)
    apply_patch(after, body.get("manual_add"), "mask", True, roi)
    apply_patch(after, body.get("manual_remove"), "mask", False, roi)
    if ctx.get("candidate_review"):
        ctx["candidate_review"]["confirmed_ids"] = list(dict.fromkeys(selected))
        ctx["candidate_review"]["manual_changes"] = bool(body.get("manual_add") or body.get("manual_remove"))
    after[protected] = False
    digest = hashlib.sha256(after.astype(np.uint8).tobytes()).hexdigest()
    return {
        "ctx": ctx,
        "row": v,
        "arrays": arrays,
        "labels": labels,
        "before_mask": before,
        "after_mask": after,
        "mask_digest": digest,
    }


def replay(conn, rid, sig):
    if not isinstance(rid, str) or not 1 <= len(rid) <= 128:
        fail(422, "需要有效的请求编号")
    row = conn.execute("SELECT * FROM imaging_receipts WHERE request_id=?", (rid,)).fetchone()
    if row and row["signature"] != sig:
        fail(409, "请求编号与之前的输入不同")
    return json.loads(row["result"]) if row else None


def record(conn, req, sig, result):
    conn.execute("INSERT INTO imaging_receipts VALUES(?,?,?)", (req, sig, json.dumps(result)))
    return result


def accept(conn, body):
    sig = signature(["accept", body])
    with write(conn):
        rid = body.get("request_id")
        existing = replay(conn, rid, sig)
        if existing:
            return existing
        edit = compose(conn, body)
        if body.get("mask_digest") and body["mask_digest"] != edit["mask_digest"]:
            fail(409, "评分掩膜与提交内容不一致")
        return record(conn, rid, sig, save_edit(conn, edit))


def save_edit(conn, edit, observed=None):
    v, ctx = edit["row"], edit["ctx"]
    before, after = edit["before_mask"], edit["after_mask"]
    response = {
        "label_version_id": v["id"],
        "revision": v["revision"],
        "mask_digest": edit["mask_digest"],
        "edit_id": None,
    }
    if np.any(before != after) or observed is not None:
        arr, labels = edit["arrays"], edit["labels"]
        plane, i, val = ctx["plane"], ctx["slice_index"], ctx["label_value"]
        if 0 in arr:
            if val > np.iinfo(arr[0].dtype).max:
                arr[0] = arr[0].astype(np.promote_types(arr[0].dtype, np.min_scalar_type(val)))
                labels = labels.astype(arr[0].dtype)
            labels[before & ~after] = 0
            labels[after] = val
            insert_slice(arr[0], plane, i, labels)
        else:
            insert_slice(arr[val], plane, i, after)
        cid = store_content(conn, arr)
        x, y, r, b = ctx["box"]
        delta = {
            "intent": ctx.get("intent"),
            "bbox": [x, y, r, b],
            "add_mask": encode_mask((after & ~before)[y:b, x:r]),
            "remove_mask": encode_mask((before & ~after)[y:b, x:r]),
        }
        if ctx.get("edit_goal"):
            delta["edit_goal"] = ctx["edit_goal"]
        if ctx.get("candidate_review"):
            delta["candidate_review"] = ctx["candidate_review"]
            delta["saved_pixels"] = {"added": int(np.count_nonzero(after & ~before)),
                                     "removed": int(np.count_nonzero(before & ~after))}
        if ctx.get("model_plan"):
            delta["model_plan"] = ctx["model_plan"]
            delta["model_preview_execution"] = ctx.get("model_execution")
            delta["saved_pixels"] = {"added":int(np.count_nonzero(after & ~before)),
                                     "removed":int(np.count_nonzero(before & ~after))}
        if observed is not None:
            delta["source"] = "manual_drawing"
            delta["observed_mask"] = encode_mask(observed[y:b, x:r])
            delta["observation_only"] = not np.any(before != after).item()
        rev = v["revision"] + 1
        eid = log_revision(conn, v["id"], rev, cid, "edit", plane, i, val, delta)
        conn.execute("UPDATE imaging_versions SET revision=? WHERE id=?", (rev, v["id"]))
        response.update(revision=rev, edit_id=eid)
    return response


def history(conn, vid):
    completed = version(conn, vid)["completed"]
    output, seen = [], set()
    restored = False
    for row in conn.execute(
        """SELECT revision,edit_id,action,plane,slice_index,label_value,created_at,delta
           FROM imaging_history WHERE version_id=? ORDER BY revision DESC""",(vid,)
    ):
        entry = dict(row)
        raw = entry.pop("delta")
        key = (entry["plane"], entry["slice_index"], entry["label_value"])
        if entry["action"] == "restore":
            restored = True
        change = json.loads(raw) if raw else None
        if change and change.get("model_plan"):
            entry.update(model_plan=change["model_plan"], model_preview_execution=change.get("model_preview_execution"),
                         saved_pixels=change.get("saved_pixels"))
        if change and change.get("source"):
            entry.update(source=change["source"], box=change["bbox"])
        if change and key not in seen and not restored and not completed:
            seen.add(key)
            if change.get("observation_only"):
                output.append(entry)
                continue
            intent = change.get("intent")
            if not intent:
                plus = any(base64.b64decode(change["add_mask"]))
                minus = any(base64.b64decode(change["remove_mask"]))
                intent = "reshape" if plus and minus else "add" if plus else "remove"
            entry.update(box=change["bbox"], intent=intent, propagatable=True)
            if change.get("edit_goal"):
                entry["edit_goal"] = change["edit_goal"]
        output.append(entry)
    return output


def append_restore(conn, v, revision):
    """Restore a historical content pointer inside the caller's checked write transaction."""
    vid = v["id"]
    orig = conn.execute(
        "SELECT * FROM imaging_history WHERE version_id=? AND revision=?",
        (vid, revision),
    ).fetchone()
    if not orig:
        fail(404, "历史修订不存在")
    rev = v["revision"] + 1
    eid = log_revision(
        conn,
        vid,
        rev,
        orig["content_id"],
        "restore",
        orig["plane"],
        orig["slice_index"],
        orig["label_value"],
    )
    conn.execute("UPDATE imaging_versions SET revision=? WHERE id=?", (rev, vid))
    return rev, eid


def restore(conn, vid, body):
    sig = signature(["restore", vid, body])
    with write(conn):
        rid = body.get("request_id")
        old = replay(conn, rid, sig)
        if old:
            return old
        v = version(conn, vid)
        writable(v, body.get("expected_revision"))
        rev, eid = append_restore(conn, v, body.get("revision"))
        return record(conn, rid, sig, {"revision": rev, "label_version_id": vid, "edit_id": eid})


def finish(conn, vid, expected=None):
    with write(conn):
        v = version(conn, vid)
        if expected is not None and expected != v["revision"]:
            fail(409, "版本已更新")
        conn.execute("UPDATE imaging_versions SET completed=1 WHERE id=?", (vid,))
    return run_record(version(conn, vid))


def reopen(conn, vid, body):
    sig = signature(["reopen", vid, body])
    with write(conn):
        rid = body.get("request_id")
        previous = replay(conn, rid, sig)
        if previous:
            return previous
        v = version(conn, vid)
        if not v["completed"]:
            fail(409, "请直接继续当前草稿")
        dst = conn.execute(
            """INSERT INTO imaging_versions(run_id,parent_id,case_id,task_id,method_id,plane,coverage,metadata,signature,created_at)
                 SELECT ?,id,case_id,task_id,method_id,plane,coverage,metadata,?,? FROM imaging_versions WHERE id=?""",
            (uuid.uuid4().hex, sig, db.now_iso(), vid),
        ).lastrowid
        src = conn.execute(
            "SELECT * FROM imaging_history WHERE version_id=? AND revision=?", (vid, v["revision"])
        ).fetchone()
        log_revision(
            conn,
            dst,
            0,
            src["content_id"],
            "reopen",
            src["plane"],
            src["slice_index"],
            src["label_value"],
        )
        return record(conn, rid, sig, run_record(version(conn, dst)))
