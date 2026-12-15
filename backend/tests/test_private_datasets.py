"""Synthetic NIfTI import, reference isolation, and saved-version progress."""
import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import io
import json
from zipfile import ZipFile

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, make_client
from app.imaging import encode_mask, extract_slice


ADMIN = "/api/admin"
BASE = ADMIN + "/imaging/private-datasets"
CONFIG = {"name": "婴儿脑随访", "series": "T2w", "labels": {"7": "侧脑室", "1001": "白质"},
          "request_id": "dataset-create"}
SHAPE = (12, 19, 7)
AFFINE = np.asarray([[0, -1.2, 0, 25], [1.4, 0, 0, -30], [0, 0, 2.1, 4], [0, 0, 0, 1]])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "samples.sqlite"))
    with make_client() as c:
        yield c


def image(data, affine=AFFINE, unit="mm"):
    volume = nib.Nifti1Image(data, affine)
    volume.header.set_xyzt_units(unit)
    return volume


def nifti_file(name, volume):
    payload = volume.to_bytes()
    return (name, gzip.compress(payload, mtime=0) if name.endswith(".gz") else payload, "application/octet-stream")


def files():
    intensities = np.arange(np.prod(SHAPE), dtype=np.float32).reshape(SHAPE)
    labels = np.zeros(SHAPE, np.uint16)
    labels[4:9, 6:12, 2:5] = 7
    labels[1:4, 4:8, 1:6] = 1001
    # Same physical voxels but different axis order, flips, and spatial units.
    canonical = nib.as_closest_canonical(image(labels))
    meters = canonical.affine.copy()
    meters[:3, :] /= 1000
    return {"image": nifti_file("scan.nii", image(intensities)),
            "reference": nifti_file("ref.nii.gz", image(np.asarray(canonical.dataobj), meters, "meter"))}, canonical


def create(client):
    result = client.post(BASE, json=CONFIG, headers=TEACHER)
    assert result.status_code == 200, result.text
    return result.json()["task_id"]


def test_infant_separates_uncertain_boundary_and_rejects_locked_pixels():
    from app.review_agent import infant
    from app.review_agent.edit_plan import decode_region, encode

    mask = np.zeros((15, 20), bool)
    mask[:, :7] = True
    first, second = mask.copy(), mask.copy()
    first[3:10, 7] = True
    second[3:7, 7] = True
    locked = np.zeros_like(mask)
    locked[9, 7] = True
    images = dict(target_mask=mask, image=mask.astype(float), protected_mask=np.zeros_like(mask),
                  locked_mask=locked, label_coverage=np.ones_like(mask), spacing=(1., 1.),
                  neighbors=[dict(image=n.astype(float), target_mask=n, valid_mask=np.ones_like(mask))
                             for n in (first, second)])
    out = dict(regions=[dict(bbox=[7,3,8,10], add_mask=encode(np.ones((7,1),bool)))], tool_receipts=[])
    preview = infant.refine(out, dict(box=[4,2,12,12], intent="add"), images, "13-16M")
    assert preview["recommended_ids"] == ["R1"]
    a, b = preview["regions"]
    assert a["added_pixels"] == 4 and b["added_pixels"] == 2
    np.testing.assert_array_equal(decode_region(a, "add_mask", mask.shape), second & ~mask)
    np.testing.assert_array_equal(decode_region(b, "add_mask", mask.shape), first & ~second & ~locked)


def test_infant_local_and_constrained_review(client, monkeypatch):
    from app import db, imaging_workspace as ws
    from app.config import get_settings
    from app.segmentation_methods import ours_medsam2 as ours
    from app.review_agent import infant, vision
    import httpx

    def post(path, body):
        return client.post(ADMIN + "/corrections/" + path, json=body, headers=TEACHER)

    payload = dict(name="synthetic-private", region="head", series="T1", labels=ours.LABELS)
    tid = client.post(BASE, json=payload, headers=TEACHER).json()["task_id"]
    volume = np.zeros((40, 40, 5), np.uint8)
    volume[5:35, 5:35] = 150
    sample = client.post(BASE + "/" + tid + "/samples", headers=TEACHER,
                         files={"image": nifti_file("synthetic.nii.gz", image(volume, np.eye(4)))},
                         data={"request_id": "sample-1", "age_months": "10"}).json()
    cid = sample["case_id"]
    draft = (volume > 0).astype(np.uint8) * 10
    draft[13:16, 13:16, 2] = 0
    draft[19:21, 19:21, 2] = 0
    draft[25:27, 24:26, 2] = 9
    draft[1:3, 1:3, 2] = 10
    conn = db.connect(get_settings().db_path)
    try:
        vid = ws.new_run(conn, "demo", cid, tid, ours.METHOD, "axial", draft,
                         {"scope":"volume", "target_ids":list(range(1,27))}, {}, "sig")["label_version_id"]
    finally:
        conn.close()
    ctx = dict(case_id=cid, task_id=tid, label_version_id=vid, plane="axial", slice_index=2, label_value=10)
    frame = client.get(ADMIN + "/imaging/frame", params=ctx, headers=TEACHER).json()
    assert frame["infant_review"]
    ctx.update(expected_revision=0, box=[9,9,31,31])
    calls = []
    monkeypatch.setattr(vision, "resolve_config", lambda conn: ("stub", "fake-vision", "never-used"))
    monkeypatch.setattr(infant.secrets, "randbelow", lambda _: 123)
    response = {"view_check":"1123", "reply":"复核完成", "reviews":[]}

    def completion(payload, config):
        calls.append(payload["messages"][1]["content"])
        if response.get("timeout"):
            raise httpx.ReadTimeout("timeout")
        return response, "stub-1"

    monkeypatch.setattr(vision, "_completion", completion)
    assert post("preview", ctx | dict(mode="vision", intent="add")).status_code == 422
    local = post("preview", ctx | dict(intent="add")).json()
    assert local["run_mode"] == "infant_local" and local["age_group"] == "06-12M"
    assert local["protected_pixels"] == 4
    assert [r["added_pixels"] for r in local["regions"]] == [9,4]
    assert local["recommended_ids"] == ["R1", "R2"]
    remove = post("preview", ctx | dict(box=[0,0,40,40], intent="remove")).json()
    assert any(r["kind"]=="island" and r["removed_pixels"]==4 for r in remove["regions"])
    reshape = post("preview", ctx | dict(intent="reshape")).json()
    assert any(r["kind"]=="hole" for r in reshape["regions"])
    ask = ctx | dict(message="只补小的缺口", consent_external=True, preview_id=local["preview_id"])
    assert post("ask", ask | dict(consent_external=False)).status_code == 403
    assert post("ask", ask | dict(box=[10,10,31,31])).status_code == 409
    assert post("ask", ask | dict(preview_id=None)).status_code == 422
    assert post("ask", ask | dict(preview_id=None, box=None)).status_code == 422
    assert not calls
    response["reviews"] = [dict(region_id="R1", verdict="uncertain", reason="较大的暂不处理"),
                           dict(region_id="R3", verdict="select", reason="较小的缺口")]
    assert post("ask", ask).status_code == 502
    response["reviews"][1]["region_id"] = "R2"
    response["paint"] = [[0,0]]
    assert post("ask", ask).status_code == 502
    del response["paint"]
    response["timeout"] = True
    assert post("ask", ask).status_code == 502
    del response["timeout"]
    res = post("ask", ask).json()
    ranked = res["preview"]
    assert ranked["recommended_ids"] == ["R2"] and res["action"] == "add"
    assert ranked["preview_id"] != local["preview_id"]
    assert [r["add_mask"] for r in ranked["regions"]] == [r["add_mask"] for r in local["regions"]]
    facts = json.loads(calls[0][0]["text"])
    assert facts["age_group"] == "06-12M" and facts["target_name"] == ours.LABELS["10"]
    assert not {"case_id", "task_name", "task_id", "label_version_id"}.intersection(facts)
    assert {"current_slice","neighbor_-1","neighbor_+1","candidate_tiles"} <= set(res["views"])
    assert len([x for x in calls[0] if x["type"]=="image_url"]) == len(res["views"])
    response["reviews"][1]["verdict"] = "skip"
    abstain = post("ask", ask).json()
    assert not abstain["preview"]["recommended_ids"] and abstain["action"] == "none"
    selection = dict(preview_id=ranked["preview_id"], expected_revision=0, accepted_region_ids=["R2"])
    score = post("score", selection).json()
    assert not score["available"]
    assert post("accept", selection | dict(request_id="accepted",mask_digest=score["mask_digest"])).status_code == 200
    assert post("ask", ask).status_code == 409
    conn = db.connect(get_settings().db_path)
    try:
        draft[19:21, 19:21, 2] = 10
        np.testing.assert_array_equal(ws.volume(conn, vid, 1)[0], draft)
        row = conn.execute("SELECT delta FROM imaging_history WHERE version_id=? AND revision=1", (vid,)).fetchone()
        receipt = json.loads(row["delta"])["candidate_review"]
        assert receipt["region_ids"] == receipt["confirmed_ids"] == ["R2"]
    finally:
        conn.close()


def test_ours_template_months_and_legacy_compatibility(client, tmp_path):
    from app.config import get_settings
    from app.segmentation_methods import ours_medsam2 as ours
    from app import store

    preset = client.get(BASE + "/templates/ours", headers=TEACHER).json()
    assert preset["labels"] == ours.LABELS and len(preset["labels"]) == 26
    payload = {"name": "合成 T1", "region": "head", "series": "T1", "labels": preset["labels"]}
    task = client.post(BASE, json=payload, headers=TEACHER).json()
    assert task["ours_t1"] and ours.METHOD in task["methods"]
    tid = task["task_id"]
    path = BASE + "/" + tid
    manifest = tmp_path / "private_datasets" / tid / "samples.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    legacy = json.dumps(dict(schema_version=1, task_id=tid, samples={"old": {"age_months": 9, "sequence": "T1"}}))
    manifest.write_text(legacy, encoding="utf-8")

    def upload(month, key, endpoint=path):
        fields = {"request_id": key}
        if month is not None:
            fields["age_months"] = str(month)
        return client.post(endpoint + "/samples", files={"image": files()[0]["image"]}, data=fields, headers=TEACHER)

    for bad in (None, 5, 25, 8.5, "17.0", "bad"):
        assert upload(bad, "invalid-request").status_code == 422
    assert not client.get(path, headers=TEACHER).json()["cases"]
    for age in (6,12,13,16,17,20,21,24):
        key = f"infant-case-{age}"
        response = upload(age, key)
        assert response.status_code == 200, response.text
        sample = response.json()
        assert sample["age_months"] == age and sample["weight_group"] == ours.age_group(age)
        profile = ours._sample(get_settings(), store.load_image_case(sample["case_id"]))
        assert profile["age_months"] == age and profile["sequence"] == "T1"
        assert upload(age, key).json() == sample
        assert upload(7, key).status_code == 409
    assert len(client.get(path, headers=TEACHER).json()["cases"]) == 8
    assert len(ours.sample_index(get_settings(),tid)) == 9 and manifest.read_text(encoding="utf-8") == legacy
    custom = client.post(BASE, json=payload | {"series":"T2"}, headers=TEACHER).json()
    assert not custom["ours_t1"]
    assert upload(13, "wrong-sequence", BASE+"/"+custom["task_id"]).status_code == 422


def test_import_browse_draw_finish_and_reopen(client, tmp_path, monkeypatch):
    from app import db, imaging_evaluation, store
    from app.config import get_settings
    from app.method_registry import task_for
    from app.review_agent import vision

    assert client.post(BASE, json=CONFIG).status_code == 403
    tid = create(client)
    assert create(client) == tid
    assert client.post(BASE, json=CONFIG | {"name": "另一数据集"}, headers=TEACHER).status_code == 409
    p = BASE + "/" + tid
    assert client.get(p, headers=TEACHER).json()["cases"] == []
    pair, canonical = files()
    body = {"request_id": "sample-one", "name": "随访一"}
    upload = client.post(p + "/samples", files=pair, data=body, headers=TEACHER)
    assert upload.status_code == 200, upload.text
    case = upload.json()["case_id"]
    assert client.post(p + "/samples", files=pair, data=body, headers=TEACHER).json() == upload.json()
    assert client.post(p + "/samples", files=pair, data=body | {"name": "changed"}, headers=TEACHER).status_code == 409
    second = client.post(p + "/samples", files={"image": pair["image"]},
                         data={"request_id": "sample-two"}, headers=TEACHER).json()
    assert not second["has_reference"] and second["case_id"] != case

    inventory = client.get(ADMIN + "/imaging/tasks", headers=TEACHER).json()
    task = next(t for t in inventory["tasks"] if t["task_id"] == tid)
    assert task["private"] and task["labels"] == {"0": "背景", **CONFIG["labels"]}
    assert {"task_id": tid, "dataset_id": tid, "case_id": case, "name": "随访一"} in inventory["cases"]
    assert client.get("/api/thumbs/" + case + "/0.png").status_code == 403
    assert tid not in {d["id"] for d in client.get("/api/datasets").json()["datasets"]}
    assert store.load_image_case(case).label is None and store.load_case(case).label is None
    reference_url = p + "/samples/" + case + "/reference"
    params = {"case_id": case, "task_id": tid}
    assert client.get(p + "/samples/" + second["case_id"] + "/reference",
                      params={"plane": "axial", "slice_index": 1}, headers=TEACHER).status_code == 404
    assert client.get(reference_url, params={"plane": "axial", "slice_index": 1}).status_code == 403
    for plane in ("axial", "coronal", "sagittal"):
        q = {"plane": plane, "slice_index": 3}
        ref = client.get(reference_url, params=q, headers=TEACHER).json()
        expected = extract_slice(np.asarray(canonical.dataobj), plane, 3)
        assert (ref["height"], ref["width"]) == expected.shape
        reconstructed = np.zeros(expected.shape, np.uint16)
        for key, encoded in ref["label_layers"].items():
            bits = np.unpackbits(np.frombuffer(base64.b64decode(encoded), np.uint8), bitorder="little")
            reconstructed[bits[:expected.size].reshape(expected.shape).astype(bool)] = int(key)
        assert np.array_equal(reconstructed, expected)
        frame = client.get(ADMIN + "/imaging/frame", params=params | q, headers=TEACHER).json()
        assert not any(base64.b64decode(frame["mask"]))
        assert (ref["height"], ref["width"]) == (frame["height"], frame["width"])

    methods = client.get(ADMIN + "/methods", params=params, headers=TEACHER).json()["methods"]
    assert [m["method_id"] for m in methods] == ["seeded_region_growing"]
    created = client.post(ADMIN + "/imaging/manual-drafts", headers=TEACHER,
                          json=params | {"request_id": "manual-one"}).json()
    vid = created["label_version_id"]
    vp = ADMIN + "/imaging/versions/" + str(vid)
    detail = client.get(p, headers=TEACHER).json()
    assert (detail["sample_count"], detail["completed_count"], detail["in_progress_count"]) == (2, 0, 1)
    assert [(s["label_version_id"], s["status"]) for s in detail["cases"]] == [(vid, "in_progress"), (None, "unstarted")]
    layer = extract_slice(np.asarray(canonical.dataobj), "axial", 3)
    y, x = map(int, np.argwhere(layer == 1001)[0])
    patch = {"bbox": [x, y, x+1, y+1], "mask": encode_mask(np.ones((1, 1), np.uint8))}
    editing = {"expected_revision": 0, "plane": "axial", "slice_index": 3, "label_value": 1001}
    saved = client.post(vp + "/manual-edits", headers=TEACHER,
                        json=editing | {"request_id": "edit-one", "manual_add": patch})
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    frame = client.get(ADMIN + "/imaging/frame", headers=TEACHER, params=params | {
        "plane": "axial", "slice_index": 3, "label_version_id": vid, "include_labels": True}).json()
    assert frame["private_case"] and set(frame["label_layers"]) == {"1001"}

    monkeypatch.setattr(vision, "_completion", lambda *args, **kw: pytest.fail("Unexpected provider call"))
    ctx = params | editing | {"expected_revision": 1, "label_version_id": vid}
    assert client.post(ADMIN + "/corrections/ask", json=ctx | {"message": "检查这一片"}, headers=TEACHER).status_code == 403
    assert client.post(ADMIN + "/corrections/ask", json=ctx | {"message": "检查", "consent_external": "yes"},
                       headers=TEACHER).status_code == 422
    local = client.post(ADMIN + "/corrections/preview", headers=TEACHER,
                        json=ctx | {"box": [1, 1, 7, 7], "intent": "reshape", "mode": "vision"})
    assert local.status_code == 200 and local.json()["run_mode"] == "local"
    assert local.json()["slice_context"]["task_name"] != CONFIG["name"]

    # Independent scorer sees the correct class on the verified grid.
    settings = get_settings()
    conn = db.connect(settings.db_path)
    try:
        mask = layer == 1001
        result = imaging_evaluation.score(settings, store.load_image_case(case), task_for(tid, conn), {}, "axial",
                                          3, 1001, (mask, mask, mask), np.ones_like(mask), "checked")
        assert result["available"] and result["after"] == 1.0
    finally:
        conn.close()
    assert client.post(vp + "/finish", headers=TEACHER, json={"expected_revision": 1}).json()["completed"]
    assert client.get(BASE, headers=TEACHER).json()["datasets"][0]["completed_count"] == 1
    with ZipFile(io.BytesIO(client.get(vp + "/export", headers=TEACHER).content)) as archive:
        assert json.loads(archive.read("manifest.json"))["labels"]["1001"] == "白质"
        output = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read("labels.nii.gz")))
        assert output.shape == SHAPE and np.allclose(output.affine, AFFINE)
        assert np.count_nonzero(np.asarray(output.dataobj) == 1001) == 1
    fork = client.post(vp + "/reopen", headers=TEACHER, json={"request_id": "reopen"}).json()
    after = client.get(p, headers=TEACHER).json()
    assert (after["completed_count"], after["in_progress_count"]) == (0, 1)
    assert after["cases"][0]["label_version_id"] == fork["label_version_id"] != vid


def test_invalid_pairs_and_failed_write_leave_no_sample(client, tmp_path, monkeypatch):
    from app import target_volume
    tid = create(client)
    path = BASE + "/" + tid
    pair, _ = files()
    shifted = AFFINE.copy()
    shifted[1, 3] += 1.0
    for invalid in (image(np.ones(SHAPE, np.uint8), shifted), image(np.zeros((4, 3, 2), np.uint8)),
                    image(np.full(SHAPE, 2, np.uint8)), image(np.full(SHAPE, 7.00000001, np.float64))):
        response = client.post(path + "/samples", data={"request_id": "retry"}, headers=TEACHER,
                               files=pair | {"reference": nifti_file("label.nii", invalid)})
        assert response.status_code == 422, response.text
        assert not list(tmp_path.rglob("target_*"))

    replace = target_volume.os.replace
    def interrupt(source, destination):
        if source.name == "verified-reference.nii.gz":
            raise OSError("disk failure")
        return replace(source, destination)

    with monkeypatch.context() as m:
        m.setattr(target_volume.os, "replace", interrupt)
        with pytest.raises(OSError, match="disk failure"):
            client.post(path + "/samples", files=pair, data={"request_id": "retry"}, headers=TEACHER)
    assert not list(tmp_path.rglob("target_*"))
    assert client.get(path, headers=TEACHER).json()["sample_count"] == 0

    def send():
        return client.post(path + "/samples", files=pair, data={"request_id": "retry"}, headers=TEACHER).json()
    with ThreadPoolExecutor(max_workers=2) as threads:
        a, b = list(threads.map(lambda _: send(), range(2)))
    assert a["case_id"] == b["case_id"] and client.get(path, headers=TEACHER).json()["sample_count"] == 1


def decode_surface(mesh):
    vertices = np.frombuffer(base64.b64decode(mesh["vertices"], validate=True), "<f4").reshape(-1, 3)
    faces = np.frombuffer(base64.b64decode(mesh["faces"], validate=True), "<u4").reshape(-1, 3)
    assert np.isfinite(vertices).all() and faces.size and faces.max() < len(vertices)
    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    assert np.einsum("ij,ij->", triangles[:, 0], normals) > 0  # outward winding in RAS
    return vertices, faces


def test_sample_surfaces_follow_geometry_and_saved_revision(client):
    pair, canonical = files()
    tid = create(client)
    path = BASE + "/" + tid + "/samples"
    case = client.post(path, files=pair, data={"request_id": "surface"}, headers=TEACHER).json()["case_id"]
    url = f"{path}/{case}/surface"
    assert client.get(url, params={"source": "image"}).status_code == 403
    other_task = client.post(BASE, headers=TEACHER, json=CONFIG | {"request_id": "other"}).json()["task_id"]
    wrong_url = f"{BASE}/{other_task}/samples/{case}/surface"
    assert client.get(wrong_url, params={"source": "reference"}, headers=TEACHER).status_code == 404
    for query in ({"source": "bad"}, {"source": "image", "level": 101}, {"source": "version"}):
        assert client.get(url, params=query, headers=TEACHER).status_code == 422
    image_surface = client.get(url, params={"source": "image"}, headers=TEACHER)
    assert image_surface.status_code == 200, image_surface.text
    assert "no-store" in image_surface.headers["cache-control"]
    image_data = image_surface.json()
    assert image_data["source"] == "image" and image_data["level"] == 25
    raw_mesh, = image_data["meshes"]
    assert raw_mesh["label"] == 0
    vertices, _ = decode_surface(raw_mesh)
    higher = client.get(url, params={"source": "image", "level": 75}, headers=TEACHER).json()
    assert higher["level"] == 75 and higher["meshes"][0]["vertices"] != raw_mesh["vertices"]
    assert len(vertices) > 10
    ref = client.get(url, params={"source": "reference"}, headers=TEACHER).json()
    assert [m["label"] for m in ref["meshes"]] == [7, 1001]
    for mesh in ref["meshes"]:
        ijk = nib.affines.apply_affine(np.linalg.inv(canonical.affine), decode_surface(mesh)[0])
        labelled = np.argwhere(np.asarray(canonical.dataobj) == mesh["label"])
        assert np.allclose(ijk.min(axis=0), labelled.min(axis=0) - 0.5, atol=1e-4)
        assert np.allclose(ijk.max(axis=0), labelled.max(axis=0) + 0.5, atol=1e-4)

    second = client.post(path, files={"image": pair["image"]}, data={"request_id": "second"},
                         headers=TEACHER).json()["case_id"]
    other_url = f"{path}/{second}/surface"
    assert client.get(other_url, params={"source": "reference"}, headers=TEACHER).status_code == 404
    context = {"case_id": case, "task_id": tid, "request_id": "draft"}
    version = client.post(ADMIN + "/imaging/manual-drafts", headers=TEACHER, json=context).json()
    vid = version["label_version_id"]
    query = {"source": "version", "version_id": vid}
    assert client.get(other_url, params=query, headers=TEACHER).status_code == 404
    blank = client.get(url, params=query, headers=TEACHER).json()
    assert blank["meshes"] == [] and blank["revision"] == 0 and blank["version_id"] == vid
    patch = {"bbox": [0, 0, 1, 1], "mask": encode_mask(np.ones((1, 1), np.uint8))}
    saved = client.post(f"{ADMIN}/imaging/versions/{vid}/manual-edits", headers=TEACHER, json={
        "expected_revision": 0, "plane": "axial", "slice_index": 0, "label_value": 1001,
        "request_id": "surface-edit", "manual_add": patch})
    assert saved.status_code == 200, saved.text
    edited = client.get(url, params=query, headers=TEACHER).json()
    assert edited["revision"] == 1 and edited["meshes"][0]["label"] == 1001
    assert len(decode_surface(edited["meshes"][0])[1]) == 8


@pytest.mark.parametrize("private", [False, True])
def test_editor_surface_uses_image_or_exact_saved_revision(client, private):
    pair, canonical = files()
    task = create(client) if private else "msd_task04_hippocampus"

    def upload(request_id):
        if private:
            reply = client.post(f"{BASE}/{task}/samples", files=pair,
                                data={"request_id": request_id}, headers=TEACHER)
        else:
            reply = client.post(ADMIN + "/cases/import-target", headers=TEACHER,
                                data={"task_id": task}, files={"image": pair["image"]})
        reply.raise_for_status()
        return reply.json()["case_id"]

    context = {"task_id": task, "case_id": upload("first")}
    url = ADMIN + "/imaging/surface"
    image_query = context | {"source": "image"}
    assert client.get(url, params=image_query).status_code == 403
    response = client.get(url, params=image_query, headers=TEACHER)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    result = response.json()
    assert result["level"] == 25 and result["coordinate_system"] == "RAS" and result["units"] == "mm"
    mesh, = result["meshes"]
    assert mesh["label"] == 0
    decode_surface(mesh)
    higher = client.get(url, params=image_query | {"level": 65}, headers=TEACHER).json()
    assert higher["meshes"][0]["vertices"] != mesh["vertices"]
    for invalid in ({"source": "reference"}, {"level": 101}, {"source": "version"}, {"view_revision": 0}):
        assert client.get(url, params=image_query | invalid, headers=TEACHER).status_code == 422

    draft = client.post(ADMIN + "/imaging/manual-drafts", json=context | {"request_id": "draft"}, headers=TEACHER)
    vid = draft.json()["label_version_id"]
    query = context | {"source": "version", "label_version_id": vid}
    label = 1001 if private else 1
    saved = client.post(f"{ADMIN}/imaging/versions/{vid}/manual-edits", headers=TEACHER, json={
        "expected_revision": 0, "plane": "axial", "slice_index": 2, "label_value": label,
        "request_id": "single-voxel", "manual_add": {"bbox": [0, 0, 1, 1],
        "mask": encode_mask(np.ones((1, 1), np.uint8))}})
    saved.raise_for_status()
    current = client.get(url, params=query, headers=TEACHER).json()
    assert current["revision"] == 1 and current["version_id"] == vid
    painted, = current["meshes"]
    assert painted["label"] == label
    voxel = nib.affines.apply_affine(np.linalg.inv(canonical.affine), decode_surface(painted)[0])
    np.testing.assert_allclose(voxel[:, 2].min(), 1.5, atol=1e-4)
    np.testing.assert_allclose(voxel[:, 2].max(), 2.5, atol=1e-4)
    original = client.get(url, params=query | {"view_revision": 0}, headers=TEACHER).json()
    assert original["revision"] == 0 and original["meshes"] == []
    for invalid in ({"view_revision": 2}, {"case_id": upload("second")}, {"level": 10}):
        assert client.get(url, params=query | invalid, headers=TEACHER).status_code == 422


def test_surface_budget_handles_noise_oblique_axes_and_constant_data(monkeypatch):
    from app import sample_surfaces as surfaces
    monkeypatch.setattr(surfaces, "MAX_FACES", 1500)
    generator = np.random.default_rng(127)
    geometry = np.array([[-1.4, .22, 0, -98], [0, 2.1, .12, 27], [.13, 0, 1.7, 51], [0, 0, 0, 1]])
    volume = generator.integers(0, 4, size=(51, 37, 43), dtype=np.uint16)
    exclusive = surfaces.label_meshes({0: volume}, geometry)
    assert [m["label"] for m in exclusive] == [1, 2, 3]
    assert sum(len(decode_surface(m)[1]) for m in exclusive) <= 1500
    assert surfaces.image_meshes(np.ones((5, 6, 7), np.float32), geometry, 1, 1, 25) == []
    single = np.zeros((1, 5, 8), np.uint16)
    single[0, 2, 7] = 45
    mesh, = surfaces.label_meshes({0: single}, geometry)
    ijk = nib.affines.apply_affine(np.linalg.inv(geometry), decode_surface(mesh)[0])
    np.testing.assert_allclose(ijk.min(axis=0), [-.5, 1.5, 6.5], atol=1e-4)
    np.testing.assert_allclose(ijk.max(axis=0), [.5, 2.5, 7.5], atol=1e-4)


def test_private_upload_limits_apply_to_each_unpacked_volume(client, monkeypatch):
    from app import target_volume
    tid = create(client)
    url = BASE + "/" + tid + "/samples"
    pair, _ = files()
    # The sample route permits multipart NIfTI uploads beyond the normal JSON body limit.
    with make_client(max_body=1024) as api:
        assert api.post(url, files=pair, data={"request_id": "normal"}, headers=TEACHER).status_code == 200
    # This compressed label fits on the wire, but the decoded NIfTI exceeds the per-file limit.
    monkeypatch.setattr(target_volume, "FILE_LIMIT", 1024)
    packed = nifti_file("oversize.nii.gz", image(np.zeros(SHAPE, np.uint16)))
    assert len(packed[1]) < 1024
    tiny = nifti_file("small.nii", image(np.zeros((2, 2, 2), np.uint8)))
    response = client.post(url, files={"image": tiny, "reference": packed},
                           data={"request_id": "oversize"}, headers=TEACHER)
    assert response.status_code == 413
    assert client.get(BASE + "/" + tid, headers=TEACHER).json()["sample_count"] == 1


@pytest.mark.parametrize("labels", [{"0": "背景"}, {"-1": "无效"}, {"011": "无效"}, {"65536": "无效"}, {"1": " "}])
def test_invalid_classes(client, labels):
    assert client.post(BASE, headers=TEACHER, json=CONFIG | {"labels": labels}).status_code == 422
    assert client.get(BASE, headers=TEACHER).json()["datasets"] == []


def test_resource_region_and_cover_are_reported_without_public_catalog_entries(client):
    body = CONFIG | {"region": "head"}
    data = client.post(BASE, headers=TEACHER, json=body).json()
    assert data["region"] == "head" and data["cover_case_id"] is None
    assert client.post(BASE, headers=TEACHER, json=body).json()["task_id"] == data["task_id"]
    assert client.post(BASE, headers=TEACHER, json=body | {"region": "thorax"}).status_code == 409
    pair, _ = files()
    uploaded = client.post(BASE + "/" + data["task_id"] + "/samples", files=pair,
                           data={"request_id": "region-cover"}, headers=TEACHER)
    assert uploaded.status_code == 200
    summary, = client.get(BASE, headers=TEACHER).json()["datasets"]
    assert summary["cover_case_id"] == uploaded.json()["case_id"] and summary["sample_count"] == 1
    assert client.get(BASE).status_code == 403
    assert data["task_id"] not in {d["id"] for d in client.get("/api/datasets").json()["datasets"]}


def test_older_brain_catalog_is_migrated_in_place(tmp_path):
    from app import db, private_datasets
    from app.segmentation_methods import ours_medsam2

    conn = db.connect(tmp_path / "older.sqlite")
    try:
        conn.execute("CREATE TABLE imaging_private_datasets(task_id TEXT PRIMARY KEY, name TEXT NOT NULL,"
                     "series TEXT NOT NULL, labels_json TEXT NOT NULL, created_at TEXT NOT NULL)")
        for task_id, labels in [("existing-brain", {"0": "背景", **ours_medsam2.LABELS}), ("unknown", {"1": "结构"})]:
            conn.execute("INSERT INTO imaging_private_datasets VALUES (?,?,?,?,?)",
                         (task_id, task_id, "T1", json.dumps(labels), "2026-12-09"))
        db.init_schema(conn)
        db.init_schema(conn)
        assert private_datasets.find_task(conn, "existing-brain")["region"] == "head"
        assert private_datasets.find_task(conn, "unknown")["region"] == "other"
    finally:
        conn.close()
