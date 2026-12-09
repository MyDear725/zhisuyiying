"""Checks for reference isolation, native export and independent label channels."""

import base64
import gzip
import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import nibabel as nib
import numpy as np

from app import db, imaging_workspace as ws, imaging_evaluation as evaluation
from app.imaging import encode_mask, extract_slice
from app.imaging_export import export_revision
from app.store import CaseVolume


def test_display_layers_keep_native_coordinates_wide_ids_and_overlaps():
    from app.imaging_routes import display_layers

    sample = np.zeros((7, 5, 3), dtype=np.uint16)
    sample[4, 1, 1] = 1001
    present = sample > 0
    for plane, index, shape, row, col in [
        ("axial", 1, (5, 7), 3, 2),
        ("coronal", 1, (3, 7), 1, 2),
        ("sagittal", 4, (3, 5), 1, 3),
    ]:
        expected = np.zeros(shape, dtype=bool)
        expected[row, col] = True
        single = display_layers({0: sample}, plane, index)
        overlap = display_layers({1: present, 1001: present.copy()}, plane, index)
        assert set(single) == {"1001"}
        assert set(overlap) == {"1", "1001"}
        assert single["1001"] == overlap["1001"] == overlap["1"]
        packed = np.frombuffer(base64.b64decode(single["1001"]), dtype=np.uint8)
        pixels = np.unpackbits(packed, bitorder="little", count=expected.size).reshape(shape)
        np.testing.assert_array_equal(pixels, expected)
    assert display_layers({0: sample}, "axial", 0) == {}


def test_independent_channels_scoring_and_native_export(tmp_path):
    native_shape = (7, 3, 5)
    affine = np.array([[0.0, -2, 0, 14], [3, 0, 0, -4], [0, 0, -4, 28], [0, 0, 0, 1]])
    original = np.zeros(native_shape, np.uint8)
    original[3, 1, 2] = 1
    ref = nib.Nifti1Image(original, affine)
    canonical = nib.as_closest_canonical(ref)
    target = np.asanyarray(canonical.dataobj)
    case = CaseVolume(
        "sample",
        target.astype(float),
        None,
        {
            "orig_shape": list(native_shape),
            "canonical_affine": canonical.affine.tolist(),
            "orig_affine": affine.tolist(),
        },
    )
    task = {
        "task_id": "example",
        "protocol": "overlap",
        "labels": {"0": "bg", "1": "target", "300": "second"},
    }
    conn = db.connect(tmp_path / "test.db")
    db.init_schema(conn)
    try:
        run = ws.new_run(
            conn,
            "sup",
            "sample",
            "example",
            "test",
            "axial",
            {"1": target, "300": target.copy()},
            {"scope": "volume", "target_ids": [1, 300]},
            {},
            "immutable",
        )
        vid = run["label_version_id"]
        v = ws.version(conn, vid)
        sl = extract_slice(target, "axial", 2).astype(bool)
        rect = [0, 0, sl.shape[1], sl.shape[0]]
        ctx = {
            "label_version_id": vid,
            "expected_revision": 0,
            "plane": "axial",
            "slice_index": 2,
            "label_value": 300,
            "box": rect,
        }
        propose = ws.remember(conn, ctx, {"regions": []})
        edit = {
            "expected_revision": 0,
            "request_id": "rm",
            "preview_id": propose["preview_id"],
            "manual_remove": {"bbox": rect, "mask": encode_mask(sl)},
        }
        staged = ws.compose(conn, edit)
        gt = tmp_path / "evaluation" / "example" / "sample"
        gt.mkdir(parents=True)
        nib.save(ref, gt / "300.nii.gz")
        masks = (sl, sl, staged["after_mask"])
        result = evaluation.score(
            SimpleNamespace(data_dir=tmp_path),
            case,
            task,
            v,
            "axial",
            2,
            300,
            masks,
            np.ones_like(sl),
            staged["mask_digest"],
        )
        assert (result["before"], result["after"], result["delta"]) == (1.0, 0.0, -1.0)
        false = ~np.ones_like(sl)
        assert not evaluation.score(
            SimpleNamespace(data_dir=tmp_path), case, task, v, "axial", 2, 300, masks, false, ""
        )["available"]
        ws.accept(conn, edit)
        blob = export_revision(conn, ws.version(conn, vid), case, task)
        with ZipFile(io.BytesIO(blob)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["revision"] == 1 and manifest["protocol"] == "overlap"
            for key, expected in [(1, original), (300, np.zeros_like(original))]:
                image = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read(f"label-{key}.nii.gz")))
                assert np.array_equal(image.affine, affine)
                assert np.array_equal(image.dataobj, expected)
    finally:
        conn.close()


def test_refuses_misaligned_reference_and_does_not_reward_empty_pair(tmp_path):
    a = np.zeros((5, 6, 4), np.uint16)
    case = CaseVolume("c", a, None, {"canonical_affine": np.eye(4).tolist()})
    task = {"task_id": "demo", "protocol": "exclusive", "labels": {"1": "one"}}
    path = tmp_path / "evaluation" / "demo" / "c.nii.gz"
    path.parent.mkdir(parents=True)
    wrong = np.eye(4)
    wrong[0, 3] = 25
    m = extract_slice(a, "axial", 2).astype(bool)

    def compare():
        return evaluation.score(
            SimpleNamespace(data_dir=tmp_path), case, task, {}, "axial", 2, 1, [m] * 3, ~m, "sample"
        )

    nib.save(nib.Nifti1Image(a, wrong), path)
    assert not compare()["available"]
    nib.save(nib.Nifti1Image(a, np.eye(4)), path)
    result = compare()
    assert result["available"] and result["before"] is None and result["delta"] is None
    assert result["counts"]["after"]["both_empty"]


def test_kidney_prior_requires_two_user_seeds_and_checked_patient_sides():
    from app.imaging_routes import bilateral_anchors

    labels = np.zeros((10, 12), np.uint8)
    labels[5, 2] = 2
    labels[4, 9] = 3
    case = SimpleNamespace(meta={"canonical_affine": np.eye(4).tolist()})
    v = {"task_id": "amos_ct", "coverage": json.dumps({"plane": "axial", "slice_indices": [2]})}
    seeds = [
        {
            "label_value": int(labels[y, x]),
            "seed_source": {"foreground": "user"},
            "foreground_points": [[x, y]],
        }
        for x, y in [(2, 5), (9, 4)]
    ]

    def attempt():
        v["metadata"] = json.dumps({"seeds": seeds})
        return bilateral_anchors(case, v, "axial", 2, 2, labels)

    assert attempt()["trusted_target_mask"][5, 2]
    seeds[0]["seed_source"]["foreground"] = "box_center"
    assert attempt() == {}
    seeds[0]["seed_source"]["foreground"] = "user"
    labels[5, 2] = 0
    assert attempt() == {}
