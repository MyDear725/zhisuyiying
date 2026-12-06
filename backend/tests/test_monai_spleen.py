"""Binding and grid checks for the independent MONAI spleen CT worker."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from app.segmentation_methods import monai_spleen as model
from app.services import ServiceError


def test_release_and_affine_are_verified(tmp_path, monkeypatch):
    monkeypatch.setenv(model.PYTHON_ENV, sys.executable)
    monkeypatch.delenv(model.WEIGHTS_ENV, raising=False)
    assert model.WEIGHTS_ENV in model.availability((5, 8, 12), np.eye(4))
    fake = tmp_path / "model.pt"
    fake.write_bytes(b"not released weights")
    monkeypatch.setenv(model.WEIGHTS_ENV, str(fake))
    assert "SHA-256" in model.availability((5, 8, 12), np.eye(4))
    assert model.availability((5, 8), np.eye(4))
    assert model.availability((5, 8, 12), np.zeros((4, 4)))


@pytest.mark.parametrize("corruption", [None, "affine", "label"])
def test_native_geometry_and_label_binding(monkeypatch, corruption):
    shape = (13, 7, 18)
    affine = np.diag([1.37, 0.71, 3.1, 1])
    affine[:3, 3] = [-12, 33, -57]
    image = np.zeros(shape, np.float32)
    image[8, 3, 14] = 97
    case = SimpleNamespace(image=image, meta={"canonical_affine": affine.tolist()})
    monkeypatch.setattr(model, "availability", lambda shape, affine: None)

    def worker(cmd, **kwargs):
        work = Path(cmd[-1])
        input_img = nib.load(work / "target.nii", mmap=False)
        np.testing.assert_allclose(input_img.affine, affine, atol=1e-5)
        assert np.asarray(input_img.dataobj)[8, 3, 14] == 97
        out_affine = input_img.affine.copy()
        if corruption == "affine":
            out_affine[0, 3] += 10
        labels = np.zeros(shape, np.uint8)
        labels[8, 3, 14] = 2 if corruption == "label" else 1
        nib.save(nib.Nifti1Image(labels, out_affine), work / "result.nii")
        (work / "receipt.json").write_text(json.dumps({"run_mode": "test_double"}), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(model.subprocess, "run", worker)
    if corruption:
        with pytest.raises(ServiceError):
            model.predict(case)
    else:
        output, meta = model.predict(case)
        assert output[8, 3, 14] == 1 and np.count_nonzero(output) == 1
        assert meta["run_mode"] == "test_double"
