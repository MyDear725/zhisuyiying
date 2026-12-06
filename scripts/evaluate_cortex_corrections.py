"""Reproduce the OASIS label-22 correction comparison with fixed input and a simulated reviewer."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import correlate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import bi_jros, model_runtime
from app.config import get_settings
from app.cortex_review import inspect_box, reference_slice
from app.imaging import decode_mask, extract_slice
from app.store import resolve_case_path

BOX = [60.803772405529685, 38.3386524822695, 101.18204319730717, 72.42848952273106]
INDEX = 96


def remaining_brush_clicks(preview, truth, editable):
    # Place each UI disk at a pixel centre. Keep the footprint inside the measured box.
    current = preview.copy()
    brushes = []
    for diameter in (7, 3, 1):
        r = diameter // 2
        y, x = np.mgrid[-r:r+1, -r:r+1]
        brushes.append((r, x*x + y*y <= (diameter/2)**2))
    clicks = 0
    while np.any((current != truth) & editable):
        best_gain = 0
        for value in (True, False):
            changes = editable & (current != value)
            gains = np.where(changes, np.where(truth == value, 1, -1), 0).astype(np.int16)
            for r, disk in brushes:
                gain = correlate(gains, disk, mode="constant")
                if r:
                    gain[:r] = gain[-r:] = -2
                    gain[:, :r] = gain[:, -r:] = -2
                pos = np.unravel_index(gain.argmax(), gain.shape)
                if gain[pos] > best_gain:
                    best_gain = gain[pos]
                    move = value, r, disk, pos
        assert best_gain > 0
        value, r, disk, (y, x) = move
        area = np.s_[y-r:y+r+1, x-r:x+r+1]
        current[area][editable[area] & disk] = value
        clicks += 1
    return clicks


def measure(case, conn):
    file = resolve_case_path(case)
    with np.load(file, allow_pickle=False) as data:
        image = data["image"]
    prediction, model = bi_jros.predict(image)
    sl = lambda a, i=INDEX: extract_slice(a, "coronal", i)
    labels, mri = sl(prediction), sl(image)
    raw = model_runtime.predict(mri, BOX)
    region = np.zeros_like(labels, dtype=bool)
    x0,y0,x1,y1 = np.ceil(BOX).astype(int)
    roi = np.s_[y0:y1, x0:x1]
    region[roi] = True
    candidate = (labels == 0) & region & decode_mask(raw["mask"], *labels.shape).astype(bool)
    atlas, source = reference_slice(conn, case, "coronal", INDEX)
    if atlas is None:
        raise ValueError(source)
    neighbors = [sl(prediction, INDEX-1), sl(prediction, INDEX+1)]
    result = inspect_box(mri, labels, neighbors, BOX, (1., 1.), atlas, source)
    base = labels == 22
    local_only = inspect_box(mri, labels, neighbors, BOX, (1., 1.), None, {"available": False})
    local = decode_mask(local_only["mask"], *labels.shape).astype(bool)
    consensus = decode_mask(result["agreement_mask"], *labels.shape).astype(bool)
    variants = {"initial": base, "box": base | candidate, "local": base | local, "consensus": base | consensus}
    # Target labels enter here, only after prompts, inference and evidence groups are frozen.
    with np.load(file, allow_pickle=False) as data:
        truth = sl(data["label"]) == 22
    confirmed = consensus.copy()
    first_only = consensus.copy()
    yes = 0
    for i, group in enumerate(result["regions"]):
        pixels = group["pixels"]
        if truth.flat[pixels].sum() * 2 > len(pixels):
            confirmed.flat[pixels] = True
            if i == 0:
                first_only.flat[pixels] = True
            yes += 1
    variants["reviewed"] = base | confirmed
    variants["one_region"] = base | first_only
    metrics = {}
    for name, mask in variants.items():
        metrics[name] = {"dice": float(2*(mask & truth).sum() / (mask.sum()+truth.sum())),
                         "added": int((mask & ~base).sum()), "correct_added": int((mask & ~base & truth).sum()),
                         "remaining_brush_clicks": remaining_brush_clicks(mask[roi], truth[roi], ((labels==0)|base)[roi])}
    return {"case": case, "reference": source["case_id"], "groups": len(result["regions"]), "accepted_groups": yes,
            "conflict_pixels": sum(len(g["pixels"]) for g in result["regions"]), "agreed": result["agreed"],
            "metrics": metrics, "bi_jros_sha256": model["checkpoint_sha256"], "medsam_sha256": raw["checkpoint_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    conn = sqlite3.connect(get_settings().db_path.resolve().as_uri() + "?mode=ro", uri=True)
    cases = {}
    for (case,) in conn.execute("SELECT case_id FROM cases WHERE dataset_id='oasis_local' AND split='eval' ORDER BY case_id"):
        cases.setdefault(case.split("_MR")[0], case)
    selected = list(cases.values())[:6]
    rows = []
    for case in selected:
        row = measure(case, conn)
        rows.append(row)
        print(case, row["metrics"], flush=True)
    report = {"dataset":"OASIS local Testseg","slice":97,"label":22,"box_xyxy":BOX,
              "selection":"First six distinct sorted OASIS subject prefixes, first scan each. Same retrospective demo box at the same coordinates on each scan; no per-case box search.",
              "review":"The box-only comparator uses MedSAM. All other corrections use the current Bi-JROS cortex boundary (within 3 mm) or neighboring and atlas joint support without MedSAM. Three votes: T1 gray range, adjacent baseline masks (96/98), registered label 22 from one reference. Two votes prompt review, one vote stays unchanged, three votes propose addition. Groups use 8-connectivity with identical votes. Local uses current MRI plus adjacent prediction alone to gate eligible pixels. Reviewed simulates a GT-informed user approving each group with a strict majority of true positives, keeping the original on ties. No target labels supplied to agent.",
              "effort":"Remaining brush clicks: simulated GT-informed greedy paint or erase disks of UI diameters 7/3/1, fully inside box. Reach exact reference on all editable pixels in that box. Each click is one dab; not a human stroke or time measurement. Additionally each reviewed group requires one explicit decision in the per-region workflow; common box and save omitted. Navigation not counted.",
              "one_region":"Exploratory review budget: the user inspects only the largest disputed component (the first on the page), accepting it only for a strict target-reference majority, leaving all other disputes unchanged. Chosen after inspecting the full-review workload; not an independent validation.",
              "limitations":"Local atlas identity, Testseg provenance and checkpoint training overlap unverified. Development case 0067 reported separately from additional subjects. One slice, class and prompt location only.",
              "cases":rows}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")


if __name__ == "__main__":
    main()
