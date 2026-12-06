import io

import nibabel as nib
import numpy as np
import pytest
from starlette.datastructures import UploadFile

from app import assistant, atlas_transfer
from app.quality_review import isolated_islands
from app.services import ServiceError


def volume(array, affine=None):
    image = nib.Nifti1Image(array, np.eye(4) if affine is None else affine)
    return UploadFile(io.BytesIO(image.to_bytes()), filename="case.nii")


def test_unpack_support_and_reject_mismatched_affine(monkeypatch):
    monkeypatch.setattr(atlas_transfer, "GRID", (3, 4, 5))
    pixels = np.arange(60, dtype=np.uint8).reshape(3, 4, 5)
    labels = (pixels > 30).astype(np.uint8) * 207
    result, _ = atlas_transfer.read_volume(volume(labels), "参考标签", mask=True)
    assert np.array_equal(result, labels)
    moved = np.eye(4)
    moved[0, 3] = 2
    with pytest.raises(ServiceError, match="空间不一致"):
        atlas_transfer.transfer(None, None, volume(pixels), volume(labels, moved), volume(pixels), None, "test-case-id")
    with pytest.raises(ServiceError, match="同一幅影像"):
        atlas_transfer.transfer(None, None, volume(pixels), volume(labels), volume(pixels), None, "test-case-id")
    with pytest.raises(ServiceError, match="整数"):
        atlas_transfer.read_volume(volume(labels.astype(np.float32) / 2), "参考标签", mask=True)


def test_assistant_requires_support_before_running():
    for ready in (False, True):
        ctx = {"stage": "atlas", "inputs_ready": ready}
        reply = assistant.advise("帮我画", "local", ctx)
        assert reply.get("action") == ("start_atlas_transfer" if ready else None)
    assert "start_atlas_transfer" not in assistant.allowed_tools({"stage": "edit", "method": "medsam"})
    assert assistant.available_classes({"method":"bi_jros_atlas", "label_values":[0, 207]}) == [207]


def test_only_unconfirmed_isolated_islands_are_suggested():
    current = np.zeros((12, 12), np.uint8)
    current[5:9, 5:9] = 22
    current[4, 4] = 22  # Diagonal continuation of the main component.
    current[1, 1] = current[1, 9] = 22
    current[9, 1] = 11
    previous = np.zeros_like(current)
    previous[2, 2] = 22  # One-pixel positional tolerance for the first island.
    diff, count = isolated_islands(current, previous, previous, 22)
    assert count == diff.sum() == 1 and diff[1, 9]
    assert not isolated_islands(current, None, previous, 22)[0].any()
    assert not isolated_islands(current[:3], previous[:3], previous[:3], 22)[0].any()


def test_atlas_review_commands_respect_unsaved_and_pending_state():
    ctx = {"stage":"edit", "method":"bi_jros_atlas", "review_pending":True}
    for phrase, tool in (("先看哪里", "open_review"), ("为什么先看这片", "review_reason"),
                         ("预览孤立小块", "preview_islands"), ("先放一放", "defer_review"),
                         ("这处没问题", "check_review")):
        assert assistant.advise(phrase, "local", ctx)["action"] == tool
    for other in ({"dirty":True}, {"review_pending":False}, {"method":"medsam"}):
        assert "check_review" not in assistant.allowed_tools(ctx | other)
