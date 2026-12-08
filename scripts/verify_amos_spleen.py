"""Generate whole-volume drafts through the registry, then independently compare frozen predictions."""

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import nibabel as nib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.config import get_settings
from app.method_registry import run_method


METHODS = ("monai_spleen_ct", "totalsegmentator_ct")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def infer(case_id, method, out):
    settings = get_settings()
    with sqlite3.connect(settings.db_path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        case = conn.execute("SELECT image_file FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if case is None:
            raise ValueError("case is not registered")
        result = run_method(case_id, "amos_ct", method, {}, conn, settings)
    out.mkdir(parents=True, exist_ok=True)
    array_file = out / (method + ".npy")
    np.save(array_file, result.pop("volume"), allow_pickle=False)
    receipt = {
        "case_id": case_id,
        "task_id": "amos_ct",
        "filename": Path(case["image_file"]).name,
        "image_sha256": result["metadata"]["image_sha256"],
        "volume_sha256": digest(array_file),
        "canonical_volume_path": str(array_file.resolve()),
        **result,
    }
    (out / (method + ".json")).write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"{method} {array_file} {receipt['volume_sha256']}")


def compare(image_path, ref_path, ref_sha, receipt_paths):
    if digest(ref_path) != ref_sha.lower():
        raise ValueError("reference digest mismatch")
    ref = nib.as_closest_canonical(nib.load(ref_path))
    image = nib.as_closest_canonical(nib.load(image_path))
    if ref.shape != image.shape or not np.allclose(ref.affine, image.affine, rtol=0, atol=1e-4):
        raise ValueError("reference and CT grids differ")
    image_hash = digest(image_path)
    truth = np.asanyarray(ref.dataobj) == 1
    measures = {}
    previous = None
    for path in receipt_paths:
        rec = json.loads(path.read_text(encoding="utf-8"))
        meta = rec["metadata"]
        method = meta["method_id"]
        if (
            method not in METHODS
            or method in measures
            or rec["image_sha256"] != image_hash
            or rec["task_id"] != "amos_ct"
            or rec["coverage"]["scope"] != "volume"
            or 1 not in rec["coverage"]["target_ids"]
        ):
            raise ValueError("prediction case, method, target or coverage mismatch")
        grid = meta["geometry"]["canonical_affine"]
        array_path = Path(rec["canonical_volume_path"])
        if digest(array_path) != rec["volume_sha256"] or not np.allclose(
            image.affine, grid, rtol=0, atol=1e-4
        ):
            raise ValueError("prediction digest or affine mismatch")
        arr = np.load(array_path, allow_pickle=False, mmap_mode="r")
        if arr.shape != truth.shape or arr.dtype.kind not in "uib":
            raise ValueError("prediction shape or label type mismatch")
        target = arr == 1
        tp = int(np.count_nonzero(target & truth))
        fp = int(np.count_nonzero(target & ~truth))
        fn = int(np.count_nonzero(~target & truth))
        den = 2 * tp + fp + fn
        measures[method] = {
            "dice": 2 * tp / den if den else None,
            "foreground_voxels": int(target.sum()),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "run_mode": meta["run_mode"],
            "device": meta["device"],
            "elapsed_s": meta["elapsed_seconds"],
            "checkpoint_sha256": meta["checkpoint_sha256"],
            "prediction_sha256": rec["volume_sha256"],
        }
        if previous is None:
            previous = target
        else:
            changed = int(np.count_nonzero(previous != target))
    if set(measures) != set(METHODS):
        raise ValueError("both independently generated methods are required")
    return {
        "task_id": "amos_ct",
        "label_value": 1,
        "image_sha256": image_hash,
        "reference_sha256": ref_sha,
        "shape": list(image.shape),
        "spacing_mm": list(map(float, image.header.get_zooms())),
        "reference_spleen_voxels": int(truth.sum()),
        "different_output_voxels": changed,
        "methods": measures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("infer")
    run.add_argument("case_id")
    run.add_argument("method", choices=METHODS)
    run.add_argument("output_dir", type=Path)
    scoring = actions.add_parser("score")
    scoring.add_argument("image", type=Path)
    scoring.add_argument("reference", type=Path)
    scoring.add_argument("reference_sha256")
    scoring.add_argument("receipts", type=Path, nargs=2)
    args = parser.parse_args()
    if args.action == "infer":
        infer(args.case_id, args.method, args.output_dir)
    else:
        print(
            json.dumps(
                compare(args.image, args.reference, args.reference_sha256, args.receipts),
                ensure_ascii=False,
                indent=2,
            )
        )
