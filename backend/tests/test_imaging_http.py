"""Round-trip exercises the same HTTP endpoints as the annotation workbench."""

import gzip
import io
from zipfile import ZipFile

from fastapi.testclient import TestClient
import nibabel as nib
import numpy as np

from app.config import get_settings
from app.main import create_app
from app.imaging import encode_mask
from app import store


def test_import_run_edit_score_reopen_on_fresh_database(monkeypatch, tmp_path):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "db.sqlite"))
    base = "/api/admin"
    h = {"X-Demo-Role": "teacher"}
    api = TestClient(create_app(get_settings()), headers=h)
    shape = (31, 37, 9)
    affine = np.diag([-1.1, 1.5, 4.0, 1.0])
    a = np.zeros(shape, np.float32)
    a[8:24, 10:28, :] = 120
    image = nib.Nifti1Image(a, affine)
    upload = api.post(
        base + "/cases/import-target",
        data={"task_id": "msd_task02_heart"},
        files={"image": ("demo.nii.gz", gzip.compress(image.to_bytes()))},
    )
    assert upload.status_code == 200, upload.text
    case = upload.json()["case_id"]
    task = "msd_task02_heart"
    params = {"case_id": case, "task_id": task}
    catalog = api.get(base + "/imaging/tasks").json()
    assert {"case_id": case, "task_id": task, "dataset_id": task, "name": "demo.nii.gz"} in catalog["cases"]
    prompt = {
        "plane": "axial",
        "slice_index": 3,
        "label_value": 1,
        "box": [7, 8, 24, 29],
        "seed_xy": [12, 13],
    }
    args = params | {"request_id": "test", "method_id": "seeded_region_growing", "prompt": prompt}
    reply = api.post(base + "/segmentation/runs", json=args)
    assert reply.status_code == 200, reply.text
    run = api.get(base + "/segmentation/runs/test").json()
    assert run["status"] == "succeeded", run
    vid = run["label_version_id"]
    args = params | {"label_version_id": vid}
    frame = api.get(base + "/imaging/frame", params=args).json()
    assert frame["slice_index"] == 3 and frame["label_value"] == 1
    assert store.load_image_case(case).label is None
    edit = args | {
        "plane": "axial",
        "slice_index": 3,
        "label_value": 1,
        "box": prompt["box"],
        "intent": "remove",
        "expected_revision": 0,
        "mode": "vision",
        "consent_external": False,
    }
    saved = api.post(base + "/assistant/profiles", json={
        "name":"视觉复核", "base_url":"https://vision.example.test/v1", "model":"saved-vision", "api_key":"synthetic-key"})
    assert saved.status_code == 200
    from app import review_agent
    original_review = review_agent.review_vision
    configs = []
    def check_review(*args, **kwargs):
        configs.append(kwargs["config"])
        return original_review(*args, **kwargs)
    monkeypatch.setattr(review_agent, "review_vision", check_review)
    proposal = api.post(base + "/corrections/preview", json=edit)
    assert proposal.status_code == 200, proposal.text
    result = proposal.json()
    assert result["run_mode"] == "local"
    assert configs == [("https://vision.example.test/v1", "saved-vision", "synthetic-key")]
    context = result["slice_context"]
    assert context == frame["slice_context"] | {"roi": context["roi"]}
    assert (context["target_name"], context["label_value"], context["slice_number"], context["slice_count"]) == ("左心房", 1, 4, 9)
    assert context["plane"] == "axial" and context["modality"] == "MRI"
    assert sum(context["roi"]["draft_label_counts"].values()) == context["roi"]["covered_pixels"]
    assert api.get(base + "/imaging/frame", params=args).json()["last_review_box"] == prompt["box"]
    assert api.get(base + "/imaging/frame", params=args | {"slice_index": 4}).json()["last_review_box"] is None

    # The editor's question is delivered verbatim with rendered views, independently
    # of the keyword parser or the existence of any graph-cut suggestion.
    import json
    from app.review_agent import vision
    calls = []
    question = {k: edit[k] for k in ("case_id", "task_id", "label_version_id", "expected_revision",
                                       "plane", "slice_index", "label_value", "box")}
    question["message"] = "连接处有点细，可以说说怎么改吗？"
    def remote(payload, config):
        assert config == ("https://vision.example.test/v1", "saved-vision", "synthetic-key")
        calls.append(payload)
        parts = payload["messages"][1]["content"]
        assert question["message"] in [p.get("text") for p in parts]
        assert case not in json.dumps(payload)
        assert sum(p["type"] == "image_url" for p in parts) >= 3
        return {"view_check":"3456","reply":"可先核对轮廓再试一层。","action":"none"}, "mock-request"
    monkeypatch.setattr(vision, "_completion", remote)
    monkeypatch.setattr(vision, "_config", lambda: ("test", "test-vision", ""))
    monkeypatch.setattr(vision.secrets, "randbelow", lambda _:2456)
    assert api.post(base + "/corrections/ask", json=question).status_code == 403
    assert not calls
    question["consent_external"] = True
    assert api.post(base + "/corrections/ask", json=question | {"expected_revision": 2}).status_code == 409
    assert not calls
    for box in (None, prompt["box"]):
        reply = api.post(base + "/corrections/ask", json=question | {"box":box})
        assert reply.status_code == 200, reply.text
        assert reply.json()["reply"] == "可先核对轮廓再试一层。"
        assert reply.json()["model"] == "saved-vision" and reply.json()["request_id"] == "mock-request"
    selection = {
        "preview_id": result["preview_id"],
        "accepted_region_ids": [],
        "expected_revision": 0,
        "manual_remove": {"bbox": prompt["box"], "mask": encode_mask(np.ones((21, 17), np.uint8))},
    }
    unscored = api.post(base + "/corrections/score", json=selection).json()
    assert not unscored["available"] and unscored["mask_digest"]
    # Independent reference added only after the candidate and its digest already exist.
    ref = tmp_path / "evaluation" / task
    ref.mkdir(parents=True)
    nib.save(nib.Nifti1Image((a != 0).astype(np.uint8), affine), ref / (case + ".nii.gz"))
    scored = api.post(base + "/corrections/score", json=selection).json()
    assert (
        scored["available"] and scored["delta"] < 0 and scored["mask_digest"] == unscored["mask_digest"]
    )
    body = selection | {"request_id": "accept", "mask_digest": scored["mask_digest"]}
    saved = api.post(base + "/corrections/accept", json=body).json()
    assert saved["revision"] == 1 and api.post(base + "/corrections/accept", json=body).json() == saved
    view = args | {"plane": "axial", "slice_index": 3, "display_only": True, "include_labels": True}
    snapshot = api.get(base + "/imaging/frame", params=view | {"view_revision": 0}).json()
    latest = api.get(base + "/imaging/frame", params=view).json()
    assert snapshot["revision"] == 0 and snapshot["mask"] == frame["mask"]
    assert latest["revision"] == 1 and latest["mask"] != snapshot["mask"]
    assert snapshot["label_layers"] != latest["label_layers"]
    history_path = base + f"/imaging/versions/{vid}/history"
    source = api.get(history_path).json()["history"][0]
    assert source["propagatable"] and source["box"] == prompt["box"] and source["intent"] == "remove"
    assert api.post(base + "/corrections/preview", json=edit).status_code == 409
    for idx, expected in [(4, 200), (6, 422)]:
        near = edit | {
            "expected_revision": 1,
            "source_edit_id": saved["edit_id"],
            "slice_index": idx,
            "mode": "local",
        }
        assert api.post(base + "/corrections/preview", json=near).status_code == expected
    prefix = base + f"/imaging/versions/{vid}"
    restored = api.post(
        prefix + "/restore", json={"request_id": "undo", "revision": 0, "expected_revision": 1}
    ).json()
    assert restored["revision"] == 2
    assert not any(h.get("propagatable") for h in api.get(history_path).json()["history"])
    assert api.post(prefix + "/finish", json={"expected_revision": 2}).json()["completed"]
    reopened = api.post(prefix + "/reopen", json={"request_id": "fork"}).json()
    assert reopened["label_version_id"] != vid
    with ZipFile(io.BytesIO(api.get(prefix + "/export").content)) as archive:
        vol = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read("labels.nii.gz")))
        assert vol.shape == image.shape and np.allclose(vol.affine, affine) and np.any(vol.dataobj)
