"""Preview a signed point or a correction box on a single-atlas draft."""
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import bi_jros, services as svc
from .config import PROJECT_ROOT, get_settings
from .imaging import encode_mask, extract_slice
from .model_runtime import _LOCK
from .store import resolve_case_path


def paths(engine="nninteractive"):
    if engine == "multiverseg":
        return bi_jros.paths()[0], Path(os.environ.get("ZSYY_MULTIVERSEG_SOURCE", PROJECT_ROOT / ".run/multiverseg-eval"))
    local = PROJECT_ROOT / ".run/nninteractive-eval"
    python = Path(os.environ.get("ZSYY_NNINTERACTIVE_PYTHON", local / "env/Scripts/python.exe"))
    weights = Path(os.environ.get("ZSYY_NNINTERACTIVE_WEIGHTS", local / "weights/nnInteractive_v1.0"))
    return python, weights


def configured(engine="nninteractive"):
    python, weights = paths(engine)
    if engine == "multiverseg":
        return python.is_file() and (weights / "checkpoints/MultiverSeg_v1_nf256_res128.pt").is_file() and (weights / "deps/UniverSeg/universeg/model.py").is_file()
    return python.is_file() and (weights / "fold_0/checkpoint_final.pth").is_file() and (weights / "plans.json").is_file()


def reference_frame(conn, lv_id, lv, index, value):
    row = conn.execute("SELECT metadata_json FROM model_volumes WHERE label_version_id=?",
                       (lv["parent_id"] or lv_id,)).fetchone()
    meta = json.loads(row[0])
    pair = conn.execute("SELECT arrays_npz FROM atlas_reference_pairs WHERE image_sha=? AND labels_sha=?",
                        (meta.get("reference_sha256"), meta.get("reference_labels_sha256"))).fetchone()
    if pair:
        with np.load(io.BytesIO(pair[0]), allow_pickle=False) as data:
            ref, mask = (extract_slice(data[k], "coronal", index) for k in ("image", "labels"))
    else:
        from .preview_dice import _known_atlas
        if not _known_atlas(conn, get_settings(), lv_id, lv):
            raise svc.ServiceError(409, "这个旧草稿没有保留原参考样例。重新用原参考影像与标签生成初稿，即可点选补标。")
        with np.load(resolve_case_path("oasis_atlas"), allow_pickle=False) as data:
            ref, mask = (extract_slice(data[k], "coronal", index) for k in ("image", "label"))
    if not (mask == value).any():
        raise svc.ServiceError(422, "参考病例的对应切片上没有这一类别，请使用画笔。")
    return ref, mask == value


def preview(conn, lv_id, index, body, *, box=None):
    lv = svc.get_label_version(conn, lv_id)
    if lv["method"] != bi_jros.ATLAS_METHOD or lv["review_status"] != "pending" or lv["plane"] != "coronal":
        raise svc.ServiceError(409, "请打开可复核的单样例配准初稿。")
    add = body.operation == "add"
    engine = "multiverseg" if box is not None else body.engine
    uses_support = engine == "multiverseg"
    name = "MultiverSeg" if uses_support else "nnInteractive"
    if not configured(engine):
        raise svc.ServiceError(409, f"本机尚未配置 {name} 推理环境和权重。")
    current = bi_jros.edit_slice(conn, lv_id, index)
    if current["revision"] != body.revision:
        raise svc.ServiceError(409, "本片已有新版本，请重新打开后再点选。")
    width, height = current["width"], current["height"]
    if body.value not in current["label_values"]:
        raise svc.ServiceError(422, "请选择有效的前景类别。")
    if box is not None:
        x0,y0,x1,y1 = box
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height and x1-x0 >= 2 and y1-y0 >= 2):
            raise svc.ServiceError(422, "请在影像内拖出至少 2 × 2 像素的矩形。")
        x0,y0,x1,y1 = box = tuple(map(int,np.ceil(box)))
    elif body.x >= width or body.y >= height:
        raise svc.ServiceError(422, "请选择影像内的位置和有效的前景类别。")
    if not _LOCK.acquire(blocking=False):
        raise svc.ServiceError(409, "本地模型正在运行，请稍后再试。")
    try:
        labels = bi_jros.edited_volume(conn, lv_id)
        frame = extract_slice(labels, "coronal", index)
        if box is None and frame[body.y, body.x] != (0 if add else body.value):
            raise svc.ServiceError(422, "补标时请点尚未标注的位置，去多标时请点当前类别内部。其他类别受到保护。")
        python, weights = paths(engine)
        with tempfile.TemporaryDirectory(prefix="zsyy-point-") as folder:
            inputs, out = Path(folder) / "input.npz", Path(folder) / "result.npy"
            with np.load(resolve_case_path(lv["case_id"]), allow_pickle=False) as source:
                if uses_support:
                    ref, support = reference_frame(conn, lv_id, lv, index, body.value)
                    prompt = ({"box": box, "operation": body.operation, "value": body.value}
                              if box is not None else {"prompt": [body.x, body.y, add, body.value]})
                    np.savez(inputs, image=extract_slice(source["image"], "coronal", index), labels=frame,
                             reference=ref, reference_mask=support, **prompt)
                else:
                    np.savez(inputs, image=source["image"], labels=labels, prompt=[body.x, body.y, add, index, body.value])
            run = subprocess.run([str(python), str(PROJECT_ROOT / "scripts" / (engine+"_click.py")), str(weights), str(inputs), str(out)],
                                 capture_output=True, timeout=150, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if run.returncode or not out.is_file():
                raise svc.ServiceError(503, f"{name} 推理未完成，请检查本机模型环境。" + run.stderr.decode("utf-8", "replace")[-220:])
            result = np.load(out, allow_pickle=False)
        base = frame == body.value
        if result.dtype != bool or result.shape != base.shape or (result & (frame != 0) & ~base).any():
            raise svc.ServiceError(503, "模型返回的掩膜不符合当前切片或类别约束。")
        added, removed = result & ~base, base & ~result
        if box is not None:
            diff = added | removed
            if (diff.sum() != diff[y0:y1,x0:x1].sum() or (body.operation == "add" and removed.any())
                    or (body.operation == "remove" and added.any())):
                raise svc.ServiceError(503, "模型预览超出了选框或修改方向。")
        return {"model": name, "mask": encode_mask(result), "changed_pixels": int(added.sum()+removed.sum()),
                "added": int(added.sum()), "removed": int(removed.sum()), "revision": body.revision}
    except subprocess.TimeoutExpired as exc:
        raise svc.ServiceError(504, "模型超时，本片未保存修改。") from exc
    finally:
        _LOCK.release()
