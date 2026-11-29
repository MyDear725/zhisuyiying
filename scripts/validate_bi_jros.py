"""Run original segmentation decoder before separately reading OASIS reference labels."""
import argparse
import hashlib
import json
import time
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy.ndimage import zoom

from bi_jros_worker import RAW_LABELS, load_model, predict_volume


def scores(pred, gt, values):
    output = {}
    for v in values:
        p, g = pred == v, gt == v
        denominator = int(p.sum()) + int(g.sum())
        output[str(v)] = 2 * int((p & g).sum()) / denominator if denominator else None
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "checkpoint", "root", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    model, provenance = load_model(args.source, args.checkpoint)
    results = []
    for path in sorted((args.root / "Testvol").glob("*.nii.gz")):
        started = time.perf_counter()
        volume = nib.load(path)
        prediction, cube, timing = predict_volume(model, volume.get_fdata(dtype=np.float32))
        nib.save(nib.Nifti1Image(prediction, volume.affine), args.output / path.name.replace("_vol", "_bi_jros"))
        # No GT is passed to inference. Labels are opened only for post-hoc metrics.
        label_path = args.root / "Testseg" / path.name.replace("_vol", "_seg")
        label_image = nib.load(label_path)
        gt = np.asarray(label_image.dataobj)
        if gt.shape != prediction.shape or not np.allclose(volume.affine, label_image.affine) or not np.isin(gt, RAW_LABELS).all():
            raise ValueError(f"Reference grid/labels incompatible for {path.name}")
        per_class = scores(prediction, gt, RAW_LABELS[1:])
        mapped = np.zeros(gt.shape, np.uint8)
        for k, v in enumerate(RAW_LABELS):
            mapped[gt == v] = k
        gt128 = zoom(mapped, tuple(128 / n for n in gt.shape), order=0)
        per_class128 = scores(cube, gt128, range(1, 14))
        result = {"case": path.name, "subject_prefix": path.name.split("_")[0],
                  "image_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                  "reference_sha256": hashlib.sha256(label_path.read_bytes()).hexdigest(),
                  "native_macro_dice": float(np.mean([v for v in per_class.values() if v is not None])),
                  "cube128_macro_dice": float(np.mean([v for v in per_class128.values() if v is not None])),
                  "per_class_native_dice": per_class, "pipeline_s": round(time.perf_counter()-started, 3), **timing}
        results.append(result)
        print(json.dumps({"case": path.name, "native_macro_dice": result["native_macro_dice"]}), flush=True)
    if not results:
        raise ValueError("No images found")
    means = [x["native_macro_dice"] for x in results]
    subject_means = {s: float(np.mean([r["native_macro_dice"] for r in results if r["subject_prefix"] == s])) for s in sorted({r["subject_prefix"] for r in results})}
    report = {"provenance": provenance, "n_volumes": len(results), "n_subject_prefixes": len(subject_means),
              "native_macro_dice_mean": float(np.mean(means)), "native_macro_dice_std": float(np.std(means)),
              "native_macro_dice_min": float(np.min(means)), "native_macro_dice_max": float(np.max(means)),
              "cube128_macro_dice_mean": float(np.mean([r["cube128_macro_dice"] for r in results])),
              "subject_prefix_macro_mean": float(np.mean(list(subject_means.values()))),
              "subject_means": subject_means, "cases": results,
              "limits": "Local reference agreement only. Training overlap, subject identity and label provenance unverified. No model fitting or selection on Testseg. Registration branch not evaluated."}
    (args.output / "report.json").write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps({k: v for k,v in report.items() if k not in ("cases","provenance","subject_means")}), flush=True)


if __name__ == "__main__":
    main()
