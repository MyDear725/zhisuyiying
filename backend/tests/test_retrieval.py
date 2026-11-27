"""检索：排除当前影像、不使用查询 GT、元数据过滤。"""
import inspect
import sqlite3

import numpy as np

from conftest import DATA_DIR, REAL_DB, requires_data

pytestmark = requires_data


def _settings():
    from app.config import get_settings
    return get_settings()


def test_feature_signature_has_no_label_input():
    from app.retrieval import compute_feature
    params = list(inspect.signature(compute_feature).parameters)
    assert params == ["img2d", "p_low", "p_high", "cfg"]


def test_query_excludes_same_image_and_uses_reference_only(tmp_db):
    from app import services
    conn = sqlite3.connect(str(REAL_DB))
    ref_cases = {r[0] for r in conn.execute("SELECT case_id FROM cases WHERE split='reference'")}
    a_ref = sorted(ref_cases)[0]
    a_prac = conn.execute("SELECT case_id FROM cases WHERE split='practice' ORDER BY case_id").fetchone()[0]
    for cid in (a_ref, a_prac):
        si = conn.execute("SELECT slice_index FROM slices WHERE case_id=? AND qualifies=1 LIMIT 1", (cid,)).fetchone()[0]
        res = services.similar_slices(_settings(), cid, "sagittal", si, k=8)
        ids = [r["case_id"] for r in res["results"]]
        assert cid not in ids
        assert set(ids) <= ref_cases
        assert len(ids) == len(set(ids)) == 8  # 每个病例最多一张
        cos = [r["cosine"] for r in res["results"]]
        assert cos == sorted(cos, reverse=True)


def test_query_gt_does_not_affect_results(tmp_db, monkeypatch):
    """把查询病例的标签替换为全零/全一，检索结果必须完全不变。"""
    from app import services, store
    conn = sqlite3.connect(str(REAL_DB))
    cid = conn.execute("SELECT case_id FROM cases WHERE split='practice' ORDER BY case_id").fetchone()[0]
    si = conn.execute("SELECT slice_index FROM slices WHERE case_id=? AND is_target=1 LIMIT 1", (cid,)).fetchone()[0]
    before = services.similar_slices(_settings(), cid, "sagittal", si)["results"]
    orig = store.load_case

    def tampered(case_id):
        c = orig(case_id)
        if case_id == cid:
            return store.CaseVolume(c.case_id, c.image, np.ones_like(c.label) * 2, c.meta)
        return c

    monkeypatch.setattr(services, "load_case", tampered)
    after = services.similar_slices(_settings(), cid, "sagittal", si)["results"]
    assert before == after


def test_metadata_filter():
    from app.retrieval import load_index
    idx = load_index(DATA_DIR / "derived" / "retrieval")
    q = idx.features[0]
    assert idx.search(q, plane="coronal", modality="MRI", target="whole_hippocampus",
                      exclude_case_ids=set(), k=4) == []
    assert idx.search(q, plane="sagittal", modality="CT", target="whole_hippocampus",
                      exclude_case_ids=set(), k=4) == []
    assert idx.meta["uses_labels"] is False and idx.meta["source_split"] == "reference"
