import json
from types import SimpleNamespace

import pytest

from app import private_datasets
from app.segmentation_methods import ours_medsam2 as ours


def test_age_specific_checkpoint_boundaries():
    expected = ["06-12M"] * 7 + ["13-16M"] * 4 + ["17-20M"] * 4 + ["21-24M"] * 4
    assert [ours.age_group(month) for month in range(6, 25)] == expected
    assert all(ours.age_group(x) is None for x in (None, "17", 16.5, 5, 25, True))


def test_matching_ids_with_swapped_laterality_do_not_enable_ours():
    labels = {"0": "背景", **ours.LABELS}
    row = {"task_id": "private_demo", "name": "demo", "series": "T1", "labels_json": json.dumps(labels)}
    assert ours.METHOD in private_datasets._task(row)["methods"]
    labels["25"], labels["26"] = labels["26"], labels["25"]
    row["labels_json"] = json.dumps(labels)
    assert ours.METHOD not in private_datasets._task(row)["methods"]


def test_case_specific_age_and_t1_are_required_before_loading_assets(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path)
    case = SimpleNamespace(case_id="target_b", meta={"dataset_id": "private_demo"})
    path = tmp_path / "private_datasets/private_demo/samples.json"
    path.parent.mkdir(parents=True)
    data = {"schema_version": 1, "task_id": "private_demo", "samples": {"target_a": {"age_months": 17, "sequence": "T1"}}}
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(ours, "_paths", lambda: pytest.fail("unverified metadata reached model"))
    assert "月龄" in ours.availability(case, settings)
    data["samples"]["target_b"] = {"age_months": 17, "sequence": "unknown"}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert "T1" in ours.availability(case, settings)
