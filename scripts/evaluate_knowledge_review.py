"""Retrospective evaluation of the local cortex-edit check. No target label enters the rule."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.bi_jros import raw_output
from app.cortex_review import check_preview
from app.imaging import extract_slice
from app.store import load_case

BOX = (134, 61, 154, 96)
INDICES = (95, 96, 97)


def score(mask, gt):
    denominator = int(mask.sum() + gt.sum())
    return float(2 * (mask & gt).sum() / denominator) if denominator else 1.0


def measure(image, labels, neighbors, gt, operation, roi):
    baseline = labels == 22
    proposed = baseline.copy()
    if operation == "remove":
        proposed[roi & baseline] = False
    else:
        proposed[roi & (labels == 0)] = True
    flags, info = check_preview(image, labels, neighbors, proposed)
    guarded = proposed.copy()
    guarded[flags] = baseline[flags]
    delta = proposed != baseline
    good = delta & (proposed == gt)
    bad = delta & (proposed != gt)
    return {
        "available": info["available"], "changed": int(delta.sum()),
        "flagged": int(flags.sum()), "flagged_bad": int((flags & bad).sum()),
        "flagged_good": int((flags & good).sum()),
        "base_dice": score(baseline, gt), "proposal_dice": score(proposed, gt),
        "guarded_dice": score(guarded, gt),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--predictions", type=Path, default=Path(".run/paired-assistant-oasis"))
    args = parser.parse_args()
    rows = []
    for file in sorted(args.predictions.glob("oasis_*.npy")):
        case = load_case(file.stem)
        if case.label is None:
            continue
        prediction = np.load(file, mmap_mode="r", allow_pickle=False)
        for index in INDICES:
            extract = lambda volume, i: extract_slice(volume, "coronal", i)
            labels = extract(prediction, index)
            image = extract(case.image, index)
            neighbors = [extract(prediction, index-1), extract(prediction, index+1)]
            gt = extract(case.label, index) == 22
            x0, y0, x1, y1 = BOX
            roi = np.zeros_like(labels, bool)
            roi[y0:y1, x0:x1] = True
            for operation in ("add", "remove"):
                rows.append({"case":file.stem, "slice":index+1, "operation":operation,
                             **measure(image, labels, neighbors, gt, operation, roi)})
    report = {
        "purpose": "retrospective simulation; reference labels used only for metrics",
        "box_xyxy": BOX, "slices_one_based": [i+1 for i in INDICES],
        "selection": "all existing paired-assistant-oasis prediction files, fixed historical right-side box",
        "proposal": "add all eligible background or remove all label-22 pixels in fixed box; simulated broad user edit",
        "guard": "restore flagged pixels to the existing label; no automatic human decision",
        "limitations": "local Testseg provenance and model training overlap unknown; fixed box on a few slices; GT is a reference and not verified expert annotation",
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for op in ("add", "remove"):
        sub = [r for r in rows if r["operation"] == op and r["changed"]]
        available = [r for r in sub if r["available"]]
        diff = [r["guarded_dice"] - r["proposal_dice"] for r in available]
        print(op, "rows",len(sub),"available",len(available),
              "up",sum(v>1e-12 for v in diff),"down",sum(v < -1e-12 for v in diff),
              "same",sum(abs(v)<=1e-12 for v in diff),
              "mean_delta",float(np.mean(diff)) if diff else None,
              "flagged_bad",sum(r["flagged_bad"] for r in available),
              "flagged_good",sum(r["flagged_good"] for r in available),flush=True)
    print("cases",len({r["case"] for r in rows}),"results",args.output)


if __name__ == "__main__":
    main()
