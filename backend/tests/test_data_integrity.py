"""真实数据完整性：配对、尺寸、方向、标签取值、分组与题库约束。"""
import json
import sqlite3

import nibabel as nib
import numpy as np

from conftest import DATA_DIR, REAL_DB, requires_data

pytestmark = requires_data


def _report():
    return json.loads((DATA_DIR / "derived" / "init_report.json").read_text(encoding="utf-8"))


def test_pairing_complete():
    r = _report()
    fc = r["file_counts"]
    assert fc["imagesTr"] == fc["labelsTr"] == fc["dataset_json_training_entries"] == 260
    assert fc["imagesTs"] == 130
    assert fc["imagesTr_not_in_dataset_json"] == [] and fc["labelsTr_without_image"] == []
    assert r["validation"]["valid_pairs"] + r["validation"]["excluded_count"] == 260
    # 系统隐藏文件被排除并给出原因
    assert all(s["reason"] for s in r["extraction"]["skipped"])
    assert not any(n.startswith("._") for n in (p.name for p in (DATA_DIR / "raw" / "extracted").rglob("*")))


def test_derived_volumes_consistent_with_raw():
    conn = sqlite3.connect(str(REAL_DB))
    cases = conn.execute("SELECT case_id, image_file, label_file FROM cases WHERE dataset_id='msd_task04_hippocampus' ORDER BY case_id").fetchall()
    assert len(cases) == _report()["validation"]["valid_pairs"]
    root = DATA_DIR / "raw" / "extracted" / "Task04_Hippocampus"
    for cid, img_f, lab_f in cases[::13]:  # 抽样核对原始文件
        z = np.load(DATA_DIR / "derived" / "cases" / f"{cid}.npz")
        assert z["image"].shape == z["label"].shape
        img = nib.as_closest_canonical(nib.load(str(root / img_f)))
        lab = nib.as_closest_canonical(nib.load(str(root / lab_f)))
        assert img_f.split("/")[-1] == lab_f.split("/")[-1]
        assert np.allclose(img.affine, lab.affine)
        assert nib.aff2axcodes(img.affine) == ("R", "A", "S")
        assert np.array_equal(np.asarray(lab.dataobj).astype(np.uint8), z["label"])
        assert np.allclose(np.asarray(img.dataobj, dtype=np.float32), z["image"])
        assert set(np.unique(z["label"]).tolist()) <= {0, 1, 2}


def test_orientation_consistent_with_labels():
    chk = _report()["validation"]["orientation_label_check"]
    assert chk["inconsistent"] == 0 and chk["consistent"] > 0


def test_splits_and_exercise_constraints():
    conn = sqlite3.connect(str(REAL_DB))
    names = {r[0] for r in conn.execute("SELECT image_file FROM cases")}
    assert not any(n.startswith("imagesTs") for n in names), "imagesTs 不得进入带答案的题库"
    # 每个病例只属于一个分组；题目只来自练习/评估分组；检索库只来自参考库
    bad = conn.execute("SELECT COUNT(*) FROM exercises e JOIN cases c ON c.case_id=e.case_id"
                       " WHERE c.split='reference'").fetchone()[0]
    assert bad == 0
    bad = conn.execute("SELECT COUNT(*) FROM retrieval_index r JOIN cases c ON c.case_id=r.case_id"
                       " WHERE c.split!='reference'").fetchone()[0]
    assert bad == 0
    exam_mode = conn.execute("SELECT DISTINCT e.mode FROM exercises e JOIN cases c ON c.case_id=e.case_id"
                             " WHERE c.split='eval'").fetchall()
    assert exam_mode == [("exam",)]
    # 目标切片均满足筛选规则
    for ex_case, tj in conn.execute("SELECT case_id, target_slices_json FROM exercises"):
        for si in json.loads(tj):
            q = conn.execute("SELECT qualifies, is_target, fg_area_px FROM slices WHERE case_id=? AND slice_index=?",
                             (ex_case, si)).fetchone()
            assert q[0] == 1 and q[1] == 1 and q[2] >= 40
    assert _report()["split"]["subject_independent"] is False
