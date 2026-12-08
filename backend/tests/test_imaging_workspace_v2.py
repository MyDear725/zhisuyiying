import base64
import numpy as np
import pytest
from app import db
from app import imaging_workspace as ws
from app.services import ServiceError


def test_saved_mask_exactly_matches_selection_and_retries(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    db.init_schema(conn)
    initial = np.zeros((6, 7, 4), np.uint16)
    initial[3, 3, 2] = 300
    rec = ws.new_run(
        conn,
        "run-1",
        "demo",
        "synthetic",
        "method",
        "axial",
        initial,
        {"scope": "volume"},
        {},
        "signature",
    )
    vid = rec["label_version_id"]
    base = {
        "case_id": "demo",
        "task_id": "synthetic",
        "label_version_id": vid,
        "plane": "axial",
        "slice_index": 2,
        "label_value": 1,
        "box": [1, 1, 5, 5],
        "expected_revision": 0,
    }
    preview = ws.remember(conn, base, {"regions": []})
    patch = {"bbox": [1, 1, 5, 5], "mask": base64.b64encode(bytes([1] * 16)).decode()}
    sel = {
        "preview_id": preview["preview_id"],
        "accepted_region_ids": [],
        "manual_add": patch,
        "expected_revision": 0,
        "request_id": "save-one",
    }
    digest = ws.compose(conn, sel)["mask_digest"]
    saved = ws.accept(conn, sel | {"mask_digest": digest})
    assert saved["mask_digest"] == digest
    assert ws.accept(conn, sel | {"mask_digest": digest}) == saved
    assert ws.volume(conn, vid)[0][3, 3, 2] == 300
    with pytest.raises(ServiceError) as stale:
        ws.accept(conn, sel | {"request_id": "stale"})
    assert stale.value.status == 409
    ws.restore(conn, vid, {"revision": 0, "expected_revision": 1, "request_id": "undo"})
    assert np.array_equal(ws.volume(conn, vid)[0], initial)
    conn.close()
