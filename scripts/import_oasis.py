"""Import the user's local OASIS Testvol/Testseg and optional single atlas without mixing test labels into references."""
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

import _bootstrap
from app.config import get_settings
from app import db, datasets
from app.pipeline import run_init


def prepare(root, atlas, destination, limit=0):
    pairs, missing = [], []
    for image in sorted((root / "Testvol").glob("*.nii*")):
        if image.name.startswith("."):
            continue
        label = root / "Testseg" / image.name.replace("_vol.", "_seg.")
        if not label.is_file():
            missing.append(image.name)
            continue
        stem = image.name.split("_vol.")[0]
        cid = "oasis_" + re.sub(r"[^a-zA-Z0-9_]", "_", stem)
        pairs.append((cid, image, label, "eval", stem.split("_")[0]))
    if missing:
        raise ValueError(f"OASIS images missing matching labels: {missing}")
    if not pairs:
        raise ValueError("No paired OASIS files in Testvol/Testseg")
    if limit:
        pairs = pairs[:limit]
    if atlas:
        image, label = atlas / "atlas_vol.nii", atlas / "atlas_seg_14labels.nii"
        if not image.is_file() or not label.is_file():
            raise ValueError("Atlas needs atlas_vol.nii and atlas_seg_14labels.nii")
        pairs.append(("oasis_atlas", image, label, "reference", "atlas_unknown"))
    else:
        raise ValueError("Provide a separate atlas; target/test labels must not enter the reference bank")
    expected = {cid + ".nii.gz" for cid, *_ in pairs}
    existing = {p.name for p in (destination / "imagesTr").glob("*.nii.gz")}
    if existing - expected:
        raise ValueError("Existing staged import contains additional cases; use the same/full import rather than narrowing --limit. No files were changed.")
    import nibabel as nib
    for folder in ("imagesTr", "labelsTr"):
        (destination / folder).mkdir(parents=True, exist_ok=True)
    manifest = []
    for cid, image, label, split, subject in pairs:
        for folder, source in (("imagesTr", image), ("labelsTr", label)):
            target = destination / folder / f"{cid}.nii.gz"
            if source.name.endswith(".nii.gz"):
                shutil.copy2(source, target)
            else:
                nib.save(nib.load(source), target)
        manifest.append({"case_id": cid, "image_source": str(image), "label_source": str(label),
                         "image_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                         "label_sha256": hashlib.sha256(label.read_bytes()).hexdigest(),
                         "split": split, "subject_id": subject})
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--atlas", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be >= 0")
    settings = get_settings()
    destination = settings.raw_dir / "oasis_local" / "paired"
    manifest = prepare(args.root, args.atlas, destination, args.limit)
    labels = [0, 1, 11, 22, 33, 44, 46, 47, 48, 49, 50, 51, 52, 55]
    spec = datasets.validate_spec({
        "id": "oasis_local", "format": "nifti_folder", "plane": "coronal",
        "dataset": {"name": "OASIS · 本地全脑数据", "local_dir": str(destination),
                    "modality": "MRI", "allowed_label_values": labels,
                    "label_names": {str(x): ("背景" if not x else f"原始标签 {x}（结构名待核实）") for x in labels},
                    "license": "OASIS Data Use Agreement；本地衍生标签来源待核实",
                    "url": "https://sites.wustl.edu/oasisbrains/",
                    "gt_method": "local_oasis_reference_unverified",
                    "gt_note": "本地 Testseg 配对参考标签，生成方法/结构名称未核实；不是经本平台验证的人工金标准。",
                    "note": "本地预处理全脑 MRI；Testseg仅供对照，未加入检索参考库。"},
        "training_target": {"id": "oasis_labeled_foreground", "name": "全脑标注区（13类合并）", "foreground_labels": labels[1:]},
        "fixed_splits": {m["case_id"]: m["split"] for m in manifest},
        "slice_selection": {"min_area_px": 40, "min_fraction_of_max": 0.3, "targets_per_case": 3, "min_target_spacing": 4},
        "split": {"seed": 20261129, "reference": 0, "practice": 0, "eval": 1,
                  "note": "保留原Testvol测试身份；仅独立atlas作参考。atlas身份待核实，不宣称受试者独立研究。"},
    })
    conn = db.connect(settings.db_path)
    db.init_schema(conn)
    with db.transaction(conn):
        conn.execute("INSERT INTO dataset_specs(id,spec_json,region,organ,registered_at,registered_by) VALUES (?,?,?,?,?,'local_import') ON CONFLICT(id) DO UPDATE SET spec_json=excluded.spec_json",
                     ("oasis_local", json.dumps(spec, ensure_ascii=False), "head", "全脑", db.now_iso()))
    ds = datasets.settings_for(settings, "oasis_local", conn)
    conn.close()
    report = run_init(ds, spec)
    conn = db.connect(settings.db_path)
    with db.transaction(conn):
        for m in manifest:
            conn.execute("UPDATE cases SET subject_id=? WHERE case_id=?", (m["subject_id"], m["case_id"]))
    conn.close()
    (ds.derived_dir / "source_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"valid_pairs": report["validation"]["valid_pairs"], "split": report["split"]["counts"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
