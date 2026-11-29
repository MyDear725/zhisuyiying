"""多数据集接口：注册新数据集 -> 导入（流水线）-> 与默认数据集并存 -> 题目/检索/评分按数据集隔离。

新数据集是在测试中现场生成的合成椭球体 NIfTI（nifti_folder 格式），不依赖网络；
默认数据集（海马）使用真实派生数据的只读链接，数据库为临时副本。
"""
import json
import shutil
import sqlite3

import nibabel as nib
import numpy as np
import pytest

from conftest import DATA_DIR, REAL_DB, TEACHER, make_client, requires_data

PHANTOM = "phantom_ellipsoid"


def _write_phantom(root, n=10):
    (root / "imagesTr").mkdir(parents=True)
    (root / "labelsTr").mkdir(parents=True)
    rng = np.random.default_rng(0)
    aff = np.diag([1.2, 1.2, 2.0, 1.0])
    zz, yy, xx = np.meshgrid(np.arange(24), np.arange(28), np.arange(20), indexing="ij")
    for i in range(n):
        r = 5 + (i % 4)
        lab = (((zz - 12) / r) ** 2 + ((yy - 14) / (r + 2)) ** 2 + ((xx - 10) / (r - 1)) ** 2 <= 1).astype(np.uint8)
        img = (100 + 300 * lab.astype(np.float32) + rng.normal(0, 25, lab.shape)).astype(np.float32)
        nib.save(nib.Nifti1Image(img, aff), str(root / "imagesTr" / f"phantom_{i:03d}.nii.gz"))
        nib.save(nib.Nifti1Image(lab, aff), str(root / "labelsTr" / f"phantom_{i:03d}.nii.gz"))
    # 系统垃圾文件应被忽略
    (root / "imagesTr" / "._phantom_000.nii.gz").write_bytes(b"junk")


def _spec(local_dir):
    return {
        "id": PHANTOM, "format": "nifti_folder",
        "dataset": {"name": "合成椭球体（测试用）", "local_dir": str(local_dir), "allowed_label_values": [0, 1],
                    "label_names": {"0": "背景", "1": "椭球体"}, "modality": "MRI", "license": "测试数据（本测试生成）"},
        "training_target": {"id": "ellipsoid", "name": "椭球体", "foreground_labels": [1]},
        "plane": "axial",
        "slice_selection": {"min_area_px": 20, "min_fraction_of_max": 0.5, "targets_per_case": 2, "min_target_spacing": 2},
        "retrieval": {"resize_hw": [32, 32]},
    }


@pytest.fixture()
def multi(tmp_path, monkeypatch):
    if not REAL_DB.is_file():
        pytest.skip("真实数据未初始化")
    data = tmp_path / "data"
    (data / "derived").mkdir(parents=True)
    for name in ("cases", "retrieval"):
        try:
            (data / "derived" / name).symlink_to(DATA_DIR / "derived" / name, target_is_directory=True)
        except OSError:
            shutil.copytree(DATA_DIR / "derived" / name, data / "derived" / name)
    shutil.copy(DATA_DIR / "derived" / "init_report.json", data / "derived" / "init_report.json")
    src, dst = sqlite3.connect(str(REAL_DB)), sqlite3.connect(str(data / "app.db"))
    src.backup(dst)
    src.close()
    for t in ("hint_usages", "scores", "attempt_masks", "attempts", "bookmarks"):
        dst.execute(f"DELETE FROM {t}")
    dst.commit()
    dst.close()
    monkeypatch.setenv("ZSYY_DATA_DIR", str(data))
    monkeypatch.setenv("ZSYY_DB_PATH", str(data / "app.db"))
    monkeypatch.setenv("ZSYY_FRONTEND_DIST", str(tmp_path / "no_dist"))
    phantom = tmp_path / "phantom_src"
    _write_phantom(phantom)
    return data, phantom


@requires_data
def test_register_import_and_isolation(multi):
    from app import datasets as dsm
    from app import db as dbm
    from app.config import get_settings, load_dataset_config
    from app.pipeline import run_init

    data, phantom = multi
    with make_client() as c:
        # 注册：无教师角色 403；不合法配置 422 并列出问题；目录内数据集 409
        assert c.post("/api/admin/datasets", json={"spec": _spec(phantom)}).status_code == 403
        bad = _spec(phantom) | {"id": "Bad-ID", "plane": "oblique"}
        bad["training_target"] = {"id": "x", "name": "x", "foreground_labels": [3]}
        r = c.post("/api/admin/datasets", json={"spec": bad}, headers=TEACHER)
        assert r.status_code == 422 and "id" in r.json()["detail"] and "plane" in r.json()["detail"]
        assert "foreground_labels" in r.json()["detail"]
        r = c.post("/api/admin/datasets", json={"spec": _spec(phantom) | {"id": "msd_task02_heart"}}, headers=TEACHER)
        assert r.status_code == 409
        r = c.post("/api/admin/datasets", headers=TEACHER, json={
            "spec": _spec(phantom), "region": "abdomen", "organ": "椭球体", "organ_en": "Ellipsoid", "accent": "#84A59D"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "ready" and r.json()["spec_summary"]["plane"] == "axial"

    # 导入（与 scripts/init_data.py --dataset 相同的流水线）
    base = get_settings()
    conn = dbm.connect(base.db_path)
    s = dsm.settings_for(base, PHANTOM, conn)
    conn.close()
    assert s.derived_dir == data / "derived" / PHANTOM and s.raw_dir == data / "raw" / PHANTOM
    cfg = dsm.validate_spec(load_dataset_config(s))
    report = run_init(s, cfg)
    assert report["validation"]["valid_pairs"] == 10 and report["validation"]["excluded_count"] == 0
    assert report["file_counts"]["imagesTr"] == 10  # ._ 文件被忽略
    assert sum(report["split"]["counts"].values()) == 10
    assert (data / "derived" / PHANTOM / "cases" / "phantom_000.nii.gz".replace(".nii.gz", ".npz")).is_file()

    with make_client() as c:
        ds = {d["id"]: d for d in c.get("/api/datasets").json()["datasets"]}
        assert ds[PHANTOM]["status"] == "installed" and ds[PHANTOM]["n_exercises"] > 0
        assert ds[dsm.DEFAULT_DATASET_ID]["status"] == "installed"
        assert ds["msd_task02_heart"]["status"] in ("ready", "installed")
        assert ds["msd_task09_spleen"]["status"] == "catalog"

        # 题目按数据集筛选，元数据来自各自配置
        ph = c.get(f"/api/exercises?mode=all&dataset={PHANTOM}").json()
        hip = c.get(f"/api/exercises?mode=all&dataset={dsm.DEFAULT_DATASET_ID}").json()
        assert ph and all(e["dataset_id"] == PHANTOM and e["target_name"] == "椭球体" for e in ph)
        assert hip and all(e["target_name"] == "整个海马" for e in hip)
        assert len([e for e in c.get("/api/exercises?mode=all").json() if e["dataset_id"] in (PHANTOM, dsm.DEFAULT_DATASET_ID)]) == len(ph) + len(hip)

        ex = next(e for e in ph if e["mode"] == "practice")
        det = c.get(f"/api/exercises/{ex['id']}").json()
        assert det["plane"] == "axial" and (det["height"], det["width"]) == (28, 24)  # 轴状面 = y×x（RAS：行=A→P）
        assert "椭球体" in det["instructions"]
        sl = c.get(f"/api/exercises/{ex['id']}/slices/{det['target_slices'][0]}").json()
        assert (sl["height"], sl["width"]) == (det["height"], det["width"]) and "labels" not in sl
        assert c.get(f"/api/thumbs/{ex['case_id']}/{det['target_slices'][0]}.png").status_code == 200

        # 用教师预览拿到标准答案作答 -> Dice = 1
        att = c.post(f"/api/exercises/{ex['id']}/attempts", json={"new": True}).json()
        masks = []
        for t in det["target_slices"]:
            p = c.get(f"/api/admin/exercises/{ex['id']}/preview/{t}", headers=TEACHER).json()
            assert p["labels"] is None  # 未配置 parts_feedback 的数据集不返回分部标签
            masks.append({"slice_index": t, "height": p["height"], "width": p["width"], "mask": p["answer_mask"]})
        r = c.post(f"/api/attempts/{att['id']}/submit", json={"label_version_id": det["answer_label_version_id"], "masks": masks})
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["summary"]["dice"] == pytest.approx(1.0)
        assert res["exercise"]["dataset_id"] == PHANTOM
        assert all("前部" not in f["text"] for f in res["feedback"])

        # 检索只在同一数据集的参考库中进行
        refs = c.get(f"/api/reference/cases?dataset={PHANTOM}").json()
        assert refs and all(r["dataset_id"] == PHANTOM for r in refs)
        hits = c.get(f"/api/reference/cases/{refs[0]['case_id']}/slices/{refs[0]['thumb_slice']}/similar?k=3").json()["results"]
        assert hits and all(h["case_id"].startswith("phantom_") and h["case_id"] != refs[0]["case_id"] for h in hits)
        href = next(r for r in c.get("/api/reference/cases").json() if r["dataset_id"] == dsm.DEFAULT_DATASET_ID)
        hh = c.get(f"/api/reference/cases/{href['case_id']}/slices/{href['thumb_slice']}/similar?k=3").json()["results"]
        assert hh and all(h["case_id"].startswith("hippocampus_") for h in hh)

        # 候选生成使用本数据集的检索索引
        cand = c.post(f"/api/admin/cases/{ex['case_id']}/candidates/generate", headers=TEACHER)
        assert cand.status_code == 200, cand.text
        st = c.get(f"/api/admin/import-status?dataset={PHANTOM}", headers=TEACHER).json()
        assert st["dataset_id"] == PHANTOM and sum(st["db_counts"]["cases"].values()) == 10
        assert st["report"]["dataset_id"] == PHANTOM


def test_migration_adds_dataset_columns(tmp_path):
    from app import db as dbm
    p = tmp_path / "old.db"
    conn = sqlite3.connect(str(p))
    conn.execute("CREATE TABLE cases (case_id TEXT PRIMARY KEY, split TEXT)")
    conn.execute("CREATE TABLE import_runs (id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, report_json TEXT)")
    conn.execute("CREATE TABLE retrieval_index (row_id INTEGER PRIMARY KEY, case_id TEXT, plane TEXT, slice_index INTEGER,"
                 " method_id TEXT, built_at TEXT)")
    conn.execute("INSERT INTO cases VALUES ('hippocampus_001', 'reference')")
    conn.commit()
    conn.close()
    c = dbm.connect(p)
    dbm.migrate(c)
    dbm.migrate(c)  # 幂等
    assert c.execute("SELECT dataset_id FROM cases").fetchone()[0] == "msd_task04_hippocampus"
    assert "dataset_row" in {r[1] for r in c.execute("PRAGMA table_info(retrieval_index)")}


def test_catalog_specs_are_valid():
    from app import datasets as dsm
    from app.config import PROJECT_ROOT
    cat = dsm.catalog()
    ids = [d["id"] for d in cat["datasets"]]
    assert len(ids) == len(set(ids)) and dsm.DEFAULT_DATASET_ID in ids
    regions = {r["id"] for r in cat["regions"]}
    for d in cat["datasets"]:
        assert d["region"] in regions and d["license"]
        if d.get("spec"):
            spec = json.loads((PROJECT_ROOT / "config" / d["spec"]).read_text(encoding="utf-8"))
            assert dsm.validate_spec(spec)["id"] == d["id"]
