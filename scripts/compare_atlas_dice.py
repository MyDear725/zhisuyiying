"""Paired native-grid Dice of the two deployed Bi-JROS inference paths on local OASIS."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

import nibabel as nib
import numpy as np
import torch

from bi_jros_worker import RAW_LABELS, load_model, predict_volume, transfer_atlas
from validate_bi_jros import scores


def read(path, *, label=False):
    nii = nib.as_closest_canonical(nib.load(path))
    data = np.asanyarray(nii.dataobj)
    if data.shape != (160, 192, 224) or not np.isfinite(data).all():
        raise ValueError(f"Incompatible volume: {path}")
    if label and not np.array_equal(np.unique(data), RAW_LABELS):
        raise ValueError(f"Expected the 13 foreground IDs and background: {path}")
    return data.astype(np.uint8 if label else np.float32), nii.affine


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "checkpoint", "data", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.data / "derived/oasis_local/source_manifest.json").read_text("utf-8"))
    support, = [r for r in manifest if r["split"] == "reference"]
    targets = [r for r in manifest if r["split"] == "eval"]
    if not targets or len({r["case_id"] for r in manifest}) != len(manifest):
        raise ValueError("Missing evaluation cases or duplicate case IDs")
    paired = args.data / "raw/oasis_local/paired"
    support_name = support["case_id"] + ".nii.gz"
    reference_path = paired / "imagesTr" / support_name
    support_label_path = paired / "labelsTr" / support_name
    reference, grid = read(reference_path)
    labels, label_grid = read(support_label_path, label=True)
    if not np.allclose(grid, label_grid):
        raise ValueError("Support image and mask grids differ")
    model, model_info = load_model(args.source, args.checkpoint, "cuda")
    methods = ("decoder", "atlas_transfer", "unwarped_atlas")
    cases = []
    for number, record in enumerate(targets, 1):
        name = record["case_id"] + ".nii.gz"
        image_path = paired / "imagesTr" / name
        target, target_grid = read(image_path)
        if not np.allclose(grid, target_grid) or np.array_equal(reference, target):
            raise ValueError(f"Unaligned grid or reference also used as target: {name}")
        decoder, _, _ = predict_volume(model, target, "cuda")
        warped, _ = transfer_atlas(model, reference, labels, target, "cuda")
        # Open each target mask only after both predictions have finished.
        gt_path = paired / "labelsTr" / name
        gt, gt_grid = read(gt_path, label=True)
        if not np.allclose(target_grid, gt_grid):
            raise ValueError(f"Target and evaluation mask grids differ: {name}")
        per_label = {m: scores(p, gt, RAW_LABELS[1:]) for m, p in zip(methods, (decoder, warped, labels))}
        macro = {m: float(np.mean(list(per_label[m].values()))) for m in methods}
        delta = macro["atlas_transfer"] - macro["decoder"]
        cases.append({"case_id": record["case_id"], "subject_prefix": record["subject_id"],
                      "image_sha256": digest(image_path), "gt_sha256": digest(gt_path),
                      "macro": macro, "delta": delta, "per_label": per_label})
        print(f"{number}/{len(targets)} {name}  decoder={macro['decoder']:.6f}  atlas={macro['atlas_transfer']:.6f}  delta={delta:+.6f}", flush=True)

    def means(rows):
        return {m: float(np.mean([r["macro"][m] for r in rows])) for m in methods}

    prefix_means = {s: means([r for r in cases if r["subject_prefix"] == s])
                    for s in sorted({r["subject_prefix"] for r in cases})}
    class_means = {str(v): {m: float(np.mean([r["per_label"][m][str(v)] for r in cases]))
                            for m in methods} for v in RAW_LABELS[1:]}
    report = {
        "protocol": "Fixed one atlas for every target; same checkpoint; unedited native 3-D masks; "
                    "equal-weight mean of Dice for the 13 nonzero IDs per scan, then average scans. "
                    "unwarped_atlas copies support labels directly on the shared grid as a control.",
        "limits": "Agreement with local Testseg. Label provenance, training overlap and atlas subject identity unverified. "
                  "Filename subject prefixes are used only for repeated-scan sensitivity analysis.",
        "n_scans": len(cases), "n_subject_prefixes": len(prefix_means),
        "support_case": support["case_id"], "support_image_sha256": digest(reference_path),
        "support_mask_sha256": digest(support_label_path), "checkpoint_sha256": model_info["checkpoint_sha256"],
        "source_sha256": model_info["source_sha256"], "worker_sha256": digest(Path(__file__).with_name("bi_jros_worker.py")),
        "gpu": torch.cuda.get_device_name(), "torch": str(torch.__version__), "scan_weighted_means": means(cases),
        "prefix_weighted_means": {m: float(np.mean([a[m] for a in prefix_means.values()])) for m in methods},
        "mean_by_prefix": prefix_means, "mean_by_class": class_means, "cases": cases,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "oasis_dice.json").write_text(json.dumps(report, indent=2, allow_nan=False), "utf-8")
    with (args.output / "oasis_dice.csv").open("w", newline="", encoding="utf-8-sig") as dest:
        writer = csv.writer(dest)
        writer.writerow(["影像编号", "范围", "旧版直接分割", "新版单样例配准", "新版减旧版", "原位复制图谱对照"])
        for case in cases:
            macro = case["macro"]
            writer.writerow([case["case_id"], "13类平均", macro["decoder"], macro["atlas_transfer"], case["delta"], macro["unwarped_atlas"]])
            for v in RAW_LABELS[1:]:
                old, new, control = [case["per_label"][m][str(v)] for m in methods]
                writer.writerow([case["case_id"], f"标签 {v}", old, new, new - old, control])


if __name__ == "__main__":
    main()
