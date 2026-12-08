"""Compare the two deployed Bi-JROS decoding modes on the same local OASIS scans."""
import argparse
import json
import tempfile
from pathlib import Path

import numpy as np
import torch

from bi_jros_worker import RAW_LABELS, load_model, predict_volume


def dice(prediction, reference, label):
    predicted, expected = prediction == label, reference == label
    denominator = int(predicted.sum() + expected.sum())
    return 2 * int((predicted & expected).sum()) / denominator if denominator else None


def compare(args):
    subjects = {}
    for case in sorted(args.cases.glob("oasis_[0-9]*.npz")):
        subjects.setdefault(case.stem.split("_")[1], case)
    if not subjects:
        raise ValueError("No OASIS subject files found")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, metadata = load_model(args.source, args.checkpoint, device)
    records = []
    with tempfile.TemporaryDirectory(prefix="bijros-compare-") as staging:
        folder = Path(staging)
        for case in subjects.values():
            with np.load(case, allow_pickle=False) as inputs:
                image = inputs["image"]
            for mode in ("original", "native_scores"):
                labels, _, _ = predict_volume(model, image, device, native_scores=mode == "native_scores")
                np.save(folder / f"{case.stem}-{mode}.npy", labels, allow_pickle=False)
        # The reference member is opened only after both predictions are fixed for every subject.
        for case in subjects.values():
            with np.load(case, allow_pickle=False) as inputs:
                reference = inputs["label"]
            row = {"case": case.stem}
            for mode in ("original", "native_scores"):
                labels = np.load(folder / f"{case.stem}-{mode}.npy", allow_pickle=False)
                per_class = {i: dice(labels, reference, i) for i in RAW_LABELS[1:]}
                scores = [s for s in per_class.values() if s is not None]
                row[mode] = {"mean_foreground_dice": sum(scores) / len(scores),
                             "per_class": per_class,
                             "slice_97_label_22": dice(labels[:, 96, :], reference[:, 96, :], 22)}
            records.append(row)
    args.output.write_text(json.dumps({"checkpoint_sha256": metadata["checkpoint_sha256"],
                                       "cases": records}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("cases", "source", "checkpoint", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    compare(parser.parse_args())
