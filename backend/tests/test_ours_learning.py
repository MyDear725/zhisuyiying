"""Only synthetic samples. Enable ZSYY_TEST_OURS=1 with a verified local package to exercise PyTorch."""
import gzip
import io
import json
import os
from zipfile import ZipFile

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, make_client
from app import db, imaging_workspace as ws, ours_learning as learning
from app.segmentation_methods import ours_medsam2 as ours

TID = "private_test_ours"
PATH = "/api/admin/imaging/versions/{}/learning"


def seed(settings):
    conn = db.connect(settings.db_path)
    db.init_schema(conn)
    conn.execute("INSERT INTO imaging_private_datasets VALUES(?,?,?,?,?,?)",
                 (TID, "合成训练测试", "T1", json.dumps({"0": "背景", **ours.LABELS}), "head", db.now_iso()))
    samples = {}
    x, y, z = np.mgrid[-1:1:68j, -1:1:76j, -1:1:72j]
    aff = np.diag([-.85, .9, 1.02, 1])
    aff[0, 3] = 65
    for i, name in enumerate(("A", "B", "C", "D", "E")):
        r = np.sqrt(((x - .048 * i) * 1.33) ** 2 + (y * 1.13) ** 2 + (z * 1.48) ** 2)
        t = np.clip((1 - r) * 3, 0, 1) * (.64 + .18 * np.sin(35*x)*np.cos(27*y) + .12*np.sin(z*43))
        t += .16 * (r < .67)
        img = nib.Nifti1Image(t.astype("float32"), aff)
        native = settings.data_dir / "raw" / TID / "targets" / (name + ".nii.gz")
        native.parent.mkdir(parents=True, exist_ok=True)
        nib.save(img, native)
        canon = nib.as_closest_canonical(img)
        meta = dict(case_id=name, dataset_id=TID, modality="MRI", shape=list(canon.shape), orig_shape=list(img.shape),
                    canonical_affine=canon.affine.tolist(), orig_affine=aff.tolist(), sha256=ours.digest(native),
                    canonical_axcodes=["R", "A", "S"], orig_axcodes=["L", "A", "S"], spacing_mm=[.85, .9, 1.02],
                    p_low=0., p_high=1., series="T1", plane="axial")
        settings.cases_dir.mkdir(parents=True, exist_ok=True)
        np.savez(settings.cases_dir / (name + ".npz"), image=canon.get_fdata(), meta=json.dumps(meta))
        conn.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (name, "合成样本 " + name, "", "practice", "MRI", "[]", "[]", "LAS", "RAS",
                      json.dumps(meta["canonical_affine"]), 0, 1, None, db.now_iso(), TID))
        samples[name] = {"age_months": 18 if i != 3 else 23, "sequence": "T1" if i != 4 else "T2"}
        if not i:
            initial = np.where(r < .88, 1 + np.floor(((np.arctan2(y, x)+np.pi)/(np.pi*2))*13) + (z > 0)*13, 0)
            initial = initial[::-1].copy().astype(np.uint8)
            source_sha = meta["sha256"]
    path = settings.data_dir / "private_datasets" / TID / "samples.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(schema_version=1, task_id=TID, samples=samples)), encoding="utf-8")
    conn.commit()
    ws.new_run(conn, "test", "A", TID, ours.METHOD, "axial", initial,
               dict(scope="volume", target_ids=list(range(1, 27)), plane="axial"),
               dict(image_sha256=source_sha, label_schema_id=TID+"_v1", age_group="17-20M",
                    encoder_sha256=ours.ENCODER_SHA256, checkpoint_sha256=ours.CHECKPOINTS["17-20M"]), "sig")
    initial[35:39, 30:36, 34:38] = 5
    with ws.write(conn):
        ws.log_revision(conn, 1, 1, ws.store_content(conn, {0: initial}), "edit")
        conn.execute("UPDATE imaging_versions SET revision=1 WHERE id=1")
    conn.close()


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "only-test.db"))
    with make_client() as client:
        from app.config import get_settings
        settings = get_settings()
        assert settings.data_dir == tmp_path
        seed(settings)
        client.headers.update(TEACHER)
        yield client


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(ours, "availability", lambda *args: None)

    def worker(cmd, group, original, work):
        if cmd == "export":
            (work / "model.pt").write_bytes(b"test")
            return
        target = np.asarray(nib.load(work / "approved.nii.gz").dataobj)
        assert target.shape == (68, 76, 72)
        parent = int((work / "head.npz").exists())
        assert (work / "replay.npz").exists() == bool(parent)
        np.savez(work / "candidate.npz", group=group, weight=np.ones((27, 32, 1, 1, 1)) * parent, bias=np.zeros(27))
        (work / "memory.npz").write_bytes(b"test")
        (work / "update.json").write_text(json.dumps(dict(loss_before=.25, loss_after=.24, max_weight_delta=.001)))
    monkeypatch.setattr(ours, "run_update_worker", worker)
    monkeypatch.setattr(ours, "predict", lambda case, settings, update: (
        np.ones(case.image.shape, dtype=np.uint8), dict(head_sha256=update["head_sha"], age_group=update["age_group"],
        checkpoint_sha256=update["base_sha"], encoder_sha256=ours.ENCODER_SHA256)))


def post(site, vid=1, **extra):
    body = dict(expected_revision=1, confirmed=True, parent_id=None, next_case="B") | extra
    return site.post(PATH.format(vid), json=body)


def test_filters_and_confirmation(site, fake):
    opts = site.get(PATH.format(1)).json()
    assert [x["case_id"] for x in opts["choices"]] == ["B", "C"]
    for extra in [dict(confirmed=False), dict(confirmed="yes"), dict(expected_revision=0),
                  dict(parent_id=10), dict(next_case="D"), dict(next_case="E"), dict(next_case="A")]:
        assert post(site, **extra).status_code in (409, 422)
    assert site.get(PATH.format(1)+"/bundle").status_code == 404
    assert not site.get("/api/admin/imaging/tasks").json()["runs"][0]["completed"]


def exercise(site):
    response = post(site)
    assert response.status_code == 200, response.text
    first = site.get(PATH.format(1)).json()["job"]
    assert first["status"] == "published", first
    assert first["next_run"]["metadata"]["head_sha256"] == first["head_sha"]
    assert first["next_run"]["case_id"] == "B" and not first["next_run"]["completed"]
    assert post(site).json()["job"]["id"] == first["id"]
    assert post(site, next_case="C").status_code == 409
    assert post(site, 2, expected_revision=0, next_case=None).status_code == 409
    result = post(site, 2, expected_revision=0, parent_id=first["id"], next_case=None)
    assert result.status_code == 200, result.text
    second = site.get(PATH.format(2)).json()["job"]
    assert second["status"] == "published" and second["generation"] == 2, second
    assert second["head_sha"] != first["head_sha"] and not second["next_run"]
    bundle = site.get(PATH.format(2)+"/bundle")
    assert bundle.status_code == 200, bundle.text[:120]
    with ZipFile(io.BytesIO(bundle.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert [s["source_case"] for s in manifest["samples"]] == ["A", "B"]
        label = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read("labels/0001.nii.gz")))
        assert np.all(label.get_fdata()[29:33, 30:36, 34:38] == 5)
        assert not any("replay" in x or "memory" in x for x in archive.namelist())
        assert learning.sha(archive.read("model.pt")) == manifest["model_sha256"]
        return first, second, archive.read("model.pt")


def test_two_rounds_and_bundle(site, fake):
    exercise(site)


def test_no_silent_fallback_or_duplicate(site, fake, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(ours, "predict", lambda case, settings, update: (np.ones(case.image.shape, dtype=np.uint8), {}))
        post(site)
    failed = site.get(PATH.format(1)).json()["job"]
    assert failed["status"] == "failed" and not failed["head_sha"]
    runs = site.get("/api/admin/imaging/tasks").json()["runs"]
    assert len(runs) == 1 and runs[0]["completed"]
    assert post(site, next_case="C").status_code == 200
    assert site.get(PATH.format(1)).json()["job"]["next_run"]["case_id"] == "C"


@pytest.mark.skipif(os.environ.get("ZSYY_TEST_OURS") != "1", reason="requires local frozen Ours artifacts")
def test_real_ours(site, tmp_path):
    first, second, model = exercise(site)
    assert first["receipt"]["parameters"] == 891
    assert first["receipt"]["changed_voxels_128"] > 0
    assert second["receipt"]["replay_voxels"] == 2048
    print(first["receipt"], second["receipt"], len(model))
    import subprocess
    path = tmp_path / "model.pt"
    path.write_bytes(model)
    runtime, package = ours._paths()
    script = "from infer import load_model; import torch,sys; from pathlib import Path; load_model(Path(sys.argv[1]),torch.device('cpu'))"
    subprocess.run([str(runtime), "-c", script, str(path)], cwd=package, check=True, timeout=120)
