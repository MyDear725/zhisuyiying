"""Rank slice/class pairs from immutable prediction only."""
import numpy as np
from scipy.ndimage import label, maximum_filter

from . import db, services as svc
from .bi_jros import ATLAS_METHOD, raw_output
from .imaging import encode_mask, extract_slice, n_slices


def isolated_islands(current, before, after, value):
    mask = current == value
    parts, count = label(mask, structure=np.ones((3, 3), dtype=bool))
    empty = np.zeros_like(mask)
    if count <= 1 or before is None or after is None:
        return empty, 0
    adjacent = (before == value) | (after == value)
    if not adjacent.any():
        return empty, 0
    sizes = np.bincount(parts.ravel())
    # Preserve the main structure, including on slices containing only small regions.
    if sizes[1:].max() <= 4:
        return empty, 0
    supported = np.unique(parts[maximum_filter(adjacent, size=3, mode="constant")])
    suspect = (sizes <= 4)
    suspect[0] = False
    suspect[supported] = False
    return suspect[parts], int(suspect.sum())


def island_preview(conn, lv_id, index, value):
    lv = svc.get_label_version(conn, lv_id)
    if lv["method"] != ATLAS_METHOD or lv["review_status"] != "pending":
        raise svc.ServiceError(409, "请打开待复核的单样例迁移初稿。")
    raw, info = raw_output(conn, lv_id)
    plane = lv["plane"]
    total = n_slices(raw.shape, plane)
    if not 0 <= index < total or value <= 0 or value not in info["label_values"]:
        raise svc.ServiceError(422, "请选择有效的切片和参考标签。")
    def frame(i):
        base = extract_slice(raw, plane, i)
        saved = conn.execute("SELECT labels,revision FROM multiclass_edits WHERE label_version_id=? AND slice_index=?",
                             (lv_id, i)).fetchone()
        return (np.frombuffer(saved[0], np.uint8).reshape(base.shape), saved[1]) if saved else (base, 0)
    current, revision = frame(index)
    mask, count = isolated_islands(current, frame(index-1)[0] if index else None,
                                   frame(index+1)[0] if index+1 < total else None, value)
    return {"revision": revision, "remove_mask": encode_mask(mask), "regions": count, "pixels": int(mask.sum())}


def candidates(volume, plane):
    slices = [extract_slice(volume, plane, i) for i in range(n_slices(volume.shape, plane))]
    counts = np.array([np.bincount(s.ravel(), minlength=256) for s in slices])
    ranked = []
    for value in np.flatnonzero(counts.any(axis=0)).tolist():
        if value == 0:
            continue
        areas = counts[:, value]
        for i in range(1, len(slices)-1):
            prev, area, following = map(int, areas[i-1:i+2])
            expected = (prev + following) / 2
            delta = abs(area - expected)
            if max(area, expected) < 20:
                continue
            score = delta / max(20, expected, area)
            reasons = []
            if delta >= 12 and score >= .15:
                reasons.append(f"相邻三片面积依次为 {prev}、{area}、{following} 像素")
            if area >= 20:
                components, number = label(slices[i] == value)
                if number > 1:
                    sizes = np.bincount(components.ravel())[1:]
                    small = int((sizes <= 4).sum())
                    if small:
                        reasons.append(f"可见 {small} 个面积不超过 4 像素的小区域")
                        score += min(.5, small * .1)
            if reasons:
                ranked.append((i, value, "；".join(reasons), score))
    return sorted(ranked, key=lambda row: (-row[3], row[0], row[1]))[:12]


def queue(conn, lv_id):
    lv = svc.get_label_version(conn, lv_id)
    source = lv["parent_id"] or lv_id
    def rows():
        return [dict(r) for r in conn.execute("SELECT slice_index,label_value,reason,status FROM review_queue WHERE label_version_id=? ORDER BY priority DESC,slice_index,label_value", (source,))]
    items = rows()
    if not items:
        raw, _ = raw_output(conn, lv_id)
        recommendations = candidates(raw, lv["plane"])
        with db.transaction(conn):
            conn.executemany("INSERT OR IGNORE INTO review_queue(label_version_id,slice_index,label_value,reason,priority) VALUES (?,?,?,?,?)", [(source,*r) for r in recommendations])
        items = rows()
    return {"items": items}
