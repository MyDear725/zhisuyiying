import numpy as np

from app.assistant import advise, allowed_tools
from app.cortex_review import check_preview, compare_evidence, filter_additions, inspect_box
from app.imaging import decode_mask


def test_cortex_review_protects_classes_and_requires_local_evidence():
    labels = np.zeros((15, 15), np.uint8)
    labels[:, :4], labels[:, 4:8] = 11, 22
    image = np.choose(np.where(labels == 11, 2, labels == 22), [10., 50., 90.])
    neighbor = labels.copy()
    neighbor[:, 8] = 22
    candidate = np.zeros_like(labels)
    candidate[5, [3, 7, 8, 9, 10]] = 1
    image[5, [8, 10]] = 50
    kept, evidence = filter_additions(image, labels, [neighbor], candidate)
    assert evidence["proposed"] == 3
    assert np.array_equal(np.argwhere(kept), [[5, 8]])
    assert not filter_additions(image, labels, [], candidate)[0].any()
    assert not filter_additions(np.ones_like(image), labels, [neighbor], candidate)[0].any()


def test_cortex_tool_is_scoped_to_the_verified_mapping():
    context = dict(stage="correction", dataset_id="oasis_local", method="bi_jros", selected_class=22, cortex_review=True)
    assert advise("自动复核", "local", context)["action"] == "review_cortex"
    for change in (dict(method="bi_jros_atlas"), dict(selected_class=11), dict(dataset_id="uploaded_brain"),
                   dict(cortex_review=False), dict(stage="edit")):
        assert "review_cortex" not in allowed_tools(context | change)


def test_knowledge_preview_flags_conflicting_edits_without_mutating_inputs():
    labels = np.zeros((30, 30), np.uint8)
    labels[:, :8], labels[:, 8:18] = 11, 22
    image = np.choose(np.where(labels == 11, 2, labels == 22), [10., 50., 90.])
    neighbor = labels.copy()
    neighbor[:, 18] = 22
    image[15, 18] = 50
    image[15, 19] = 90
    proposed = labels == 22
    proposed[15, 12] = False
    proposed[15, 18:20] = True
    old_labels, old_proposed = labels.copy(), proposed.copy()
    flags, info = check_preview(image, labels, [neighbor], proposed)
    assert info["available"]
    assert flags[15, 12] and not flags[15, 18] and flags[15, 19]
    assert np.array_equal(labels, old_labels) and np.array_equal(proposed, old_proposed)
    flags, info = check_preview(np.ones_like(image), labels, [], proposed)
    assert not info["available"] and not flags.any()
    context = dict(stage="correction", dataset_id="oasis_local", method="bi_jros", selected_class=22)
    assert advise("知识复核", "local", context)["action"] == "check_anatomy"
    assert "check_anatomy" not in allowed_tools(context | {"selected_class": 11})


def test_each_edit_has_its_own_region_and_local_intensity():
    labels = np.zeros((64, 32), np.uint8)
    labels[:, :8], labels[:, 8:18] = 11, 22
    image = np.choose(np.where(labels == 11, 2, labels == 22), [10., 50., 90.])
    image[32:] *= 2
    before = labels.copy()
    proposed = labels == 22
    proposed[15, 12] = False
    proposed[48, 12] = False
    flags, info = check_preview(image, labels, [labels.copy()], proposed)
    assert len(info["regions"]) == 2 and info["available"]
    first, second = sorted(info["regions"], key=lambda region: region["box"][1])
    assert first["operation"] == second["operation"] == "remove"
    assert first["size"] == second["size"] == 1
    assert first["median_intensity"] == 50 and second["median_intensity"] == 100
    assert first["gray_min"] != second["gray_min"]
    assert first["flagged_pixels"] == [15*32+12]
    assert second["flagged_pixels"] == [48*32+12]
    assert np.array_equal(flags, before.astype(bool) & (labels == 22) & ~proposed)


def test_three_votes_do_not_write_disputed_pixels_or_other_classes():
    labels = np.zeros((24, 24), np.uint8)
    labels[:, :5], labels[:, 5:10] = 11, 22
    image = np.choose(np.where(labels == 11, 2, labels == 22), [10., 50., 90.])
    image[8:11, 10] = 50
    atlas = labels == 22
    atlas[8, 10] = True
    result = inspect_box(image, labels, [labels], [3, 7, 14, 13], (1, 1), atlas, {"available": True})
    agreed = decode_mask(result["agreement_mask"], *labels.shape)
    assert agreed[8, 10] and not agreed[9, 10]
    assert result["protected"] == 12 and not agreed[labels != 0].any()
    disputed = [i for group in result["regions"] for i in group["pixels"]]
    assert 9*24+10 in disputed and not agreed.flat[disputed].any()
    assert len(disputed) == len(set(disputed))
    assert not np.any(agreed & decode_mask(result["weak_mask"], *labels.shape))
    unavailable = compare_evidence(image, labels, [labels], agreed, None, {"available": False})
    assert unavailable["reference"]["available"] is False and unavailable["regions"] == []
