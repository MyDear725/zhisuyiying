"""Install a local NIfTI for the review workbench, optionally with independent evaluation labels."""

import argparse
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

import nibabel as nib
import numpy as np

import _bootstrap
from app import db, method_registry
from app.config import get_settings


def verified_reference(image_path, label_path, task):
    def geometry(image):
        out = image.affine.copy()
        out[:3, :] *= {"unknown": 1.0, "mm": 1.0, "meter": 1000.0, "micron": 0.001}[
            image.header.get_xyzt_units()[0]
        ]
        return out

    scan = nib.as_closest_canonical(nib.load(image_path))
    label = nib.as_closest_canonical(nib.load(label_path))
    if label.shape != scan.shape or not np.allclose(geometry(scan), geometry(label), rtol=0, atol=1e-4):
        raise ValueError("参考标签和目标影像不在同一原图网格")
    data = np.asanyarray(label.dataobj)
    if not np.isin(data, [int(k) for k in task["labels"]]).all():
        raise ValueError("参考图包含任务未声明的标签值")
    return label


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("image", type=Path)
    parser.add_argument(
        "--evaluation-label", type=Path, help="Exclusive task labels, read only by the scorer"
    )
    args = parser.parse_args()
    task = next((x for x in method_registry.tasks() if x["task_id"] == args.task), None)
    if not task:
        parser.error("未登记的任务")
    if args.evaluation_label and task["protocol"] != "exclusive":
        parser.error("独立通道任务请分别安装二值参考")
    label = (
        verified_reference(args.image, args.evaluation_label, task) if args.evaluation_label else None
    )
    settings = get_settings()
    conn = db.connect(settings.db_path)
    try:
        db.init_schema(conn)
        with args.image.open("rb") as image:
            result = method_registry.import_target(
                SimpleNamespace(filename=args.image.name, file=image), args.task, conn, settings
            )
        case = result["case_id"]
        if label is not None:
            folder = settings.data_dir / "evaluation" / args.task
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as stage:
                path = Path(stage) / "reference.nii.gz"
                nib.save(label, path)
                os.replace(path, folder / (case + ".nii.gz"))
        print(case)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
