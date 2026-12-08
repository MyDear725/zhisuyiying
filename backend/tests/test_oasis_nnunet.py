"""Eligibility checks use metadata fixtures only. No synthetic brain model is presented as trained."""

import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from app import method_registry as registry
from app.segmentation_methods import oasis_nnunet as adapter
from app.segmentation_methods import pretrained
from app.services import ServiceError


def put(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metadata_bundle(tmp_path, monkeypatch):
    ds = {
        "channel_names": {"0": "T1"},
        "labels": {
            "background": 0,
            **{f"native_{n}": i for i, n in enumerate(adapter.NATIVE_IDS) if i},
        },
    }
    plans = {
        "dataset_name": "Dataset731_OASIS_Testseg",
        "configurations": {"3d_fullres": {"test": True}},
    }
    files = {
        "plans.json": put(tmp_path / "plans.json", plans),
        "dataset.json": put(tmp_path / "dataset.json", ds),
    }
    ckpt = tmp_path / "fold_0/checkpoint_final.pth"
    ckpt.parent.mkdir()
    ckpt.write_text("metadata-only fixture; not a checkpoint")
    files["fold_0/checkpoint_final.pth"] = hashlib.sha256(ckpt.read_bytes()).hexdigest()
    rel = dict(
        task_id="oasis_local",
        label_schema_id="oasis_local_v1",
        training_dataset=plans["dataset_name"],
        model_source="test provenance",
        mapping_source="test codebook",
        fold=0,
        sha256=files,
        labels=[
            dict(network_id=v, training_label=k, native_id=adapter.NATIVE_IDS[v])
            for k, v in ds["labels"].items()
        ],
    )
    manifest = tmp_path / "release.json"
    monkeypatch.setenv(adapter.MANIFEST_ENV, str(manifest))
    monkeypatch.setenv(adapter.PIN_ENV, put(manifest, rel))
    return manifest, rel, ds, plans


def test_missing_model_listed_only_for_oasis(monkeypatch):
    monkeypatch.delenv(adapter.MANIFEST_ENV, raising=False)
    task = next(t for t in registry.tasks() if t["task_id"] == "oasis_local")
    card = registry._card(
        adapter.METHOD,
        SimpleNamespace(image=np.zeros((5, 7, 9)), meta={"canonical_affine": np.eye(4)}),
        task,
    )
    assert adapter.METHOD in task["methods"] and not card["available"]
    assert "13 类" in card["reason"] and "nnU-Net v2" in card["name"]
    assert card["coverage"]["scope"] == "volume" and card["target_ids"] == list(adapter.NATIVE_IDS[1:])
    assert all(adapter.METHOD not in t["methods"] for t in registry.tasks() if t is not task)


@pytest.mark.parametrize(
    "change",
    [
        "wrong_schema",
        "foreign_dataset",
        "training_plan_mismatch",
        "missing_class",
        "switched_name",
        "mri_to_ct",
        "modified_weights",
        "untrusted_manifest",
    ],
)
def test_mismatches_keep_adapter_disabled(tmp_path, monkeypatch, change):
    manifest, release, ds, plans = metadata_bundle(tmp_path, monkeypatch)
    if change == "wrong_schema":
        release["label_schema_id"] = "freesurfer-v1"
    elif change == "foreign_dataset":
        release["training_dataset"] = plans["dataset_name"] = "Dataset004_Hippocampus"
        release["sha256"]["plans.json"] = put(tmp_path / "plans.json", plans)
        ds["labels"] = {"background": 0, "anterior_hippocampus": 1, "posterior_hippocampus": 2}
        release["sha256"]["dataset.json"] = put(tmp_path / "dataset.json", ds)
    elif change == "training_plan_mismatch":
        release["training_dataset"] = "DifferentDataThanTheCheckpoint"
    elif change == "missing_class":
        release["labels"].pop()
    elif change == "switched_name":
        release["labels"][1]["training_label"] = "native_22"
    elif change == "mri_to_ct":
        ds["channel_names"]["0"] = "CT"
        release["sha256"]["dataset.json"] = put(tmp_path / "dataset.json", ds)
    elif change == "modified_weights":
        (tmp_path / "fold_0/checkpoint_final.pth").write_text("modified bytes")
    pin = put(manifest, release)
    monkeypatch.setenv(adapter.PIN_ENV, "0" * 64 if change == "untrusted_manifest" else pin)
    reason = adapter.availability((16, 23, 8), np.eye(4))
    assert reason and "运行环境" not in reason


def test_checkpoint_must_match_exported_training_semantics(tmp_path, monkeypatch):
    _, rel, ds, plans = metadata_bundle(tmp_path, monkeypatch)
    release, _, _, mapping = adapter.read_release()
    assert mapping == adapter.NATIVE_IDS
    checkpoint = {
        "network_weights": {"dummy": "metadata fixture"},
        "init_args": {"configuration": "3d_fullres", "fold": 0, "plans": plans, "dataset_json": ds},
    }
    adapter.check_checkpoint_metadata(checkpoint, release, plans, ds)
    checkpoint["init_args"]["dataset_json"] = {**ds, "labels": {"background": 0, "another_protocol": 1}}
    with pytest.raises(ValueError, match="checkpoint"):
        adapter.check_checkpoint_metadata(checkpoint, rel, plans, ds)


def test_equivalent_protocol_can_have_independent_dataset_name(tmp_path, monkeypatch):
    path, release, ds, plans = metadata_bundle(tmp_path, monkeypatch)
    release["training_dataset"] = plans["dataset_name"] = "Dataset731_BrainSegMR"
    release["sha256"]["plans.json"] = put(tmp_path / "plans.json", plans)
    monkeypatch.setenv(adapter.PIN_ENV, put(path, release))
    validated, _, _, mapping = adapter.read_release()
    checkpoint = {
        "network_weights": {"dummy": "metadata fixture"},
        "init_args": {"configuration": "3d_fullres", "fold": 0, "plans": plans, "dataset_json": ds},
    }
    adapter.check_checkpoint_metadata(checkpoint, validated, plans, ds)
    assert mapping == adapter.NATIVE_IDS


def test_invalid_network_label_cannot_enter_native_map():
    source = np.arange(14, dtype=np.uint16).reshape(2, 7)
    np.testing.assert_equal(adapter.remap(source, adapter.NATIVE_IDS).ravel(), adapter.NATIVE_IDS)
    with pytest.raises(ValueError):
        adapter.remap(np.array([0, 55], np.uint8), adapter.NATIVE_IDS)


def test_direct_caller_cannot_apply_oasis_release_to_msd():
    task = next(t for t in registry.tasks() if t["task_id"] == "msd_task04_hippocampus")
    with pytest.raises(ServiceError):
        pretrained.predict(None, task, adapter.METHOD)
