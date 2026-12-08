import numpy as np
import pytest

from app import method_registry
from app.segmentation_methods import brbs


def test_only_oasis_advertises_brbs():
    matches = [t for t in method_registry.tasks() if brbs.METHOD in t["methods"]]
    assert [t["task_id"] for t in matches] == ["oasis_local"]
    assert set(map(int,matches[0]["labels"])) == set(brbs.LABELS)


def test_verified_grids_only(monkeypatch):
    monkeypatch.delenv("ZSYY_BRBS_SOURCE",raising=False)
    assert "网格" in brbs.availability((128,128,128),np.eye(4))
    assert "网格" in brbs.availability((160,192,224),np.diag([1,1,2,1]))
    assert "源码" in brbs.availability((128,128,128),np.diag([1.25,1.5,1.75,1]))
    assert "源码" in brbs.availability((160,192,224),np.eye(4))


def test_few_shot_method_cards_have_no_prompts(monkeypatch):
    case = type("Case",(),{"image":np.empty((160,192,224),np.uint8),"meta":{"canonical_affine":np.eye(4)}})
    task = next(t for t in method_registry.tasks() if t["task_id"]=="oasis_local")
    monkeypatch.setattr(method_registry.pretrained,"availability",lambda *_:None)
    for method in ["bi_jros_direct","brbs_direct"]:
        card = method_registry._card(method,case,task)
        assert card["family"] == "few_shot" and card["prompt_requirements"] == []
        assert card["coverage"]["scope"] == "volume"


def test_preprocessing_matches_corrected_archive_protocol():
    image = np.zeros((160,192,224),dtype=np.float32)
    image[20:70,60:120,50:110] = 300
    image[60,80,90] = 1000
    cube = brbs.prepare_image(image)
    assert cube.shape == (128,)*3 and cube.min()==0 and cube.max()==1
    with pytest.raises(ValueError,match="强度"):
        brbs.prepare_image(np.ones((128,)*3,dtype=np.float32))
    classes = np.arange(128,dtype=np.uint8)[:,None,None] % len(brbs.LABELS)
    classes = np.broadcast_to(classes,(128,128,128))
    restored = brbs.native_labels(classes,image.shape)
    assert restored.shape == image.shape and set(np.unique(restored)) == set(brbs.LABELS)
    assert brbs.native_labels(classes,(128,)*3)[2,0,0] == 11


def test_checkpoint_integrity_precedes_subprocess(tmp_path,monkeypatch):
    for filename in ["models/UNet.py","utils/STN.py"]:
        f = tmp_path/filename
        f.parent.mkdir(exist_ok=True)
        f.write_text("# wrong source",encoding="utf-8")
    weight=tmp_path/"best_Seger_epoch_185.pth"
    weight.write_bytes(b"wrong weights")
    monkeypatch.setenv("ZSYY_BRBS_SOURCE",str(tmp_path))
    monkeypatch.setenv("ZSYY_BRBS_CHECKPOINT",str(weight))
    assert "SHA" in brbs.availability((160,192,224),np.eye(4))


def test_truncated_checkpoint_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(brbs, "SOURCE_HASHES", {})
    weight = tmp_path / "best_Seger_epoch_185.pth"
    with weight.open("wb") as stream:
        stream.truncate(6_029_312)
    assert "23,566,526" in brbs.verified_assets(tmp_path, weight)


def test_checkpoint_probe_cannot_report_success_on_load_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(brbs.subprocess, "run", lambda *args, **kwargs:
                        brbs.subprocess.CompletedProcess(args[0], 1, stderr=b"RuntimeError: unexpected EOF"))
    reason = brbs._runtime(tmp_path / "python", 1, tmp_path, tmp_path / "weight", "failed")
    assert "unexpected EOF" in reason
