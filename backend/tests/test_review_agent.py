import base64
import json

import numpy as np
import pytest

from app.review_agent import propose


def specimen(intent="reshape", task="msd_task02_heart", modality="MRI"):
    yy, xx = np.mgrid[:48, :63]
    obj = (xx - 32) ** 2 + (yy - 24) ** 2 <= 11 ** 2
    old = obj.copy()
    old[18:25, 36:46] = False
    old[23:30, 41:48] = True
    image = np.where(obj, 220, -35).astype("float32")
    labels = old.astype("uint16")
    context = dict(task_id=task, modality=modality, label_value=1, box=[30, 15, 51, 34],
                   plane="axial", slice_index=10, intent=intent, mode="local", consent=False)
    return context, dict(image=image, labels=labels, spacing=[1.3, 0.8], neighbors=[])


def unpack(output, shape, field):
    result = np.zeros(shape, bool)
    for region in output["regions"]:
        x, y, u, v = region["bbox"]
        patch = np.frombuffer(base64.b64decode(region[field]), np.uint8).reshape(v-y, u-x)
        assert set(np.unique(patch)).issubset({0, 1})
        result[y:v, x:u] |= patch.astype(bool)
    return result


def test_remove_component_previews_only_complete_editable_islands_on_the_saved_slice():
    c, f = specimen("remove")
    c.update(box=[10, 10, 26, 25], edit_goal="remove_component")
    labels = np.zeros_like(f["labels"])
    labels[12:16, 12:16] = 1
    labels[16, 16] = 1  # diagonal continuity
    labels[18:20, 17:20] = 7
    labels[22, 24:32] = 1  # extends past the box
    f.update(labels=labels, image=np.zeros_like(f["image"]))
    out = propose(c, f)
    expected = np.zeros_like(labels, bool)
    expected[12:16, 12:16] = expected[16, 16] = True
    np.testing.assert_array_equal(unpack(out, labels.shape, "remove_mask"), expected)
    assert not unpack(out, labels.shape, "add_mask").any()
    assert out["regions"][0]["removed_pixels"] == 17
    assert out["tool_receipts"][0]["tool"] == "remove_component"
    labels[18, 11] = 1
    out = propose(c, f)
    assert len(out["regions"]) == 2 and all(r["status"] == "needs_review" for r in out["regions"])
    f["locked_mask"] = expected
    labels[18, 11] = 0
    assert not propose(c, f)["regions"]


@pytest.mark.parametrize("task,modality", [("msd_task02_heart","MRI"), ("msd_task06_lung","CT")])
@pytest.mark.parametrize("intent", ["add", "remove", "reshape"])
def test_graphcut_localized_directional_evidence(intent, task, modality):
    context, images = specimen(intent, task, modality)
    original = images["labels"].copy()
    out = propose(context, images)
    np.testing.assert_equal(images["labels"], original)
    add, remove = [unpack(out, original.shape, p+"_mask") for p in ("add","remove")]
    assert add.any() == (intent != "remove")
    assert remove.any() == (intent != "add")
    assert not (add & (images["image"] < 0)).any()
    assert not (remove & (images["image"] > 0)).any()
    assert not np.any((add | remove)[:15])
    for r in out["regions"]:
        assert r["source_ids"] and r["evidence_ids"] and "total" in r["energy_delta"]
        assert isinstance(r["with_without_prior_changed"], bool)
    assert out["tool_receipts"][0]["tool"] == "graph_cut"
    assert out["run_mode"] == "local"
    json.dumps(out, allow_nan=False)


def test_widen_previews_only_the_attached_outer_layer():
    from scipy.ndimage import binary_dilation

    context, frames = specimen("add")
    original = frames["labels"] == 1
    result = propose({**context, "edit_goal":"widen"}, frames)
    added = unpack(result, original.shape, "add_mask")
    assert added.any() and not np.any(added & ~binary_dilation(original))
    assert not unpack(result, original.shape, "remove_mask").any()
    assert result["slice_context"]["roi"]["edit_goal"] == "widen"
    assert all(r["status"] == "needs_review" for r in result["regions"])


def test_protection_and_overlap():
    c, f = specimen("add", "amos_ct", "CT")
    c["label_value"] = 305
    f["labels"] *= 305
    f["labels"][20:24,38:41] = 804
    out = propose(c, f)
    conflict = unpack(out, f["labels"].shape, "conflict_mask")
    assert np.all(conflict[20:24,38:41])
    assert not np.any(unpack(out, f["labels"].shape, "add_mask")[20:24,38:41])
    c["label_protocol"] = "overlap"
    f["target_mask"] = f["labels"] == 305
    overlap = propose(c, f)
    assert unpack(overlap, f["labels"].shape, "add_mask")[21,39]


def test_weak_image_abstains_and_target_binding():
    c, f = specimen("remove", "msd_task02_heart", "CT")
    f["image"][:] = 0
    out = propose(c, f)
    assert not out["regions"] and out["status"] == "abstained" and out["reason"]
    assert all("msd-heart" != source["source_id"] for source in out["citations"])


def test_external_consent_denial_timeout_and_untrusted_citations():
    c, f = specimen()
    c["mode"] = "vision"
    calls = []
    def invalid(payload):
        calls.append(payload)
        return {"view_check":"absent", "reviews":[{"region_id":"r1", "source_ids":["invented"]}]}
    denied = propose(c, f, provider=invalid)
    assert not calls and denied["run_mode"] == "local" and denied["vision_views_used"] == []
    c["consent"] = True
    failed = propose(c, f, provider=invalid)
    assert len(calls) == 1 and failed["run_mode"] == "local" and failed["regions"]
    assert failed["degraded_reason"] and failed["vision_views_used"] == []
    assert "case_id" not in json.dumps(calls)
    def timeout(_):
        raise TimeoutError("do not expose host/token")
    timed = propose(c, f, provider=timeout)
    assert timed["degraded_reason"] == "vision_timeout" and timed["regions"] == denied["regions"]


def test_source_delta_is_directional_hint_not_pixel_copy():
    c, f = specimen("add")
    delta = np.zeros_like(f["image"],bool)
    delta[15:25, 35:45] = True
    c["source_delta"] = dict(source_edit_id="saved-1", add_mask=delta, remove_mask=~np.ones_like(delta))
    out = propose(c, f)
    assert out["source_edit_id"] == "saved-1" and out["regions"]
    assert not np.any(unpack(out, delta.shape, "add_mask") & (f["image"] < 0))
    f["image"][:] = 50
    assert not propose(c, f)["regions"]


def test_prior_recomputes_cut_and_unknown_coverage_is_neutral():
    c, f = specimen("add")
    f["image"][20:24,38:41] = 85
    labels = f["labels"].copy()
    labels[20:24,38:41] = 1
    neighbor = dict(image=f["image"],labels=labels,offset=1)
    f["neighbors"] = [neighbor]
    on = propose(c, f)
    off = propose({**c,"use_priors":False}, f)
    with_cut, without_cut = [unpack(out, labels.shape, "add_mask") for out in (on, off)]
    count = np.count_nonzero(with_cut != without_cut)
    assert count == 12 == on["tool_receipts"][0]["with_without_prior_pixels"]
    assert any(r["with_without_prior_changed"] and "adjacent_saved_label" in r["prior_ids"] for r in on["regions"])
    neighbor["valid_mask"] = np.zeros_like(labels, bool)
    unknown = propose(c, f)
    np.testing.assert_equal(unpack(unknown, labels.shape,"add_mask"),without_cut)
    assert "adjacent_saved_label" not in unknown["tool_receipts"][0]["prior_ids"]


def test_kidney_relation_requires_two_verified_observations():
    c, f = specimen("add", "amos_ct", "CT")
    c["label_value"] = 2
    f["labels"] *= 2
    f["trusted_target_mask"] = np.zeros_like(f["labels"], bool)
    f["trusted_target_mask"][24,26] = True
    f["trusted_contralateral_mask"] = np.zeros_like(f["labels"], bool)
    f["trusted_contralateral_mask"][24,48] = True
    unverified = propose(c, f)
    assert unverified["tool_receipts"][1]["relations"][0]["status"].startswith("missing_")
    verified = propose({**c,"verified_bilateral_localization":True,"orientation_verified":True},f)
    assert "amos-kidney-sides" in verified["tool_receipts"][0]["prior_ids"]
    assert "amos-kidney-sides" in verified["regions"][0]["prior_ids"]


@pytest.mark.parametrize("bad",[None,"unknown_region","unknown_source","contradiction"])
def test_vision_checks_region_evidence_and_image_receipt(monkeypatch, bad):
    monkeypatch.setattr("app.review_agent.vision.secrets.randbelow",lambda _: 3456)
    c,f = specimen()
    c.update(consent=True,mode="vision",case_id="never-upload-this-case-identifier")
    def provider(payload):
        assert c["case_id"] not in json.dumps(payload)
        parts = payload["messages"][1]["content"]
        assert sum(item["type"]=="image_url" for item in parts)==4
        assert parts[1]["text"] == "current_slice"
        from PIL import Image
        from io import BytesIO
        whole = Image.open(BytesIO(base64.b64decode(parts[2]["image_url"]["url"].split(",")[1])))
        assert abs(whole.width / whole.height - f["image"].shape[1] / f["image"].shape[0]) < .01
        body = json.loads(parts[0]["text"])
        assert body["slice_context"]["slice_number"] == 11 and body["slice_context"]["label_value"] == 1
        assert body["slice_context"]["roi"]["box_xyxy"] == c["box"]
        facts = body["regions"]
        row = facts[0]
        assert "4456" not in json.dumps([p["text"] for p in parts if p["type"]=="text"])
        return {"view_check":"4456","reviews":[{"region_id":"forged" if bad=="unknown_region" else row["region_id"],
                "source_ids":["forged"] if bad=="unknown_source" else row["source_ids"],
                "evidence_id":row["evidence_ids"][0],"verdict":"disagrees",
                "visual_cue":"protected_overlap" if bad=="contradiction" else "visible_edge_misaligned"}]}
    out = propose(c,f,provider=provider)
    if bad:
        assert out["run_mode"]=="local" and out["vision_views_used"]==[]
        assert all("vision_review" not in r for r in out["regions"])
    else:
        assert out["run_mode"]=="vision" and out["tool_receipts"][-1]["image_only_nonce_verified"]
        assert out["regions"][0]["status"]=="needs_review"
        assert out["regions"][0]["vision_review"]["verdict"]=="disagrees"


def test_locks_and_nonfinite_pixels_never_change():
    c,f = specimen()
    locked = (f["image"] > 0) & (f["labels"]==0)
    f["image"][24,44] = np.nan
    f["locked_mask"] = locked
    out = propose(c,f)
    changed = unpack(out,locked.shape,"add_mask") | unpack(out,locked.shape,"remove_mask")
    assert not (changed & locked).any() and not changed[24,44]


def test_editable_space_has_no_reference_dependencies():
    class ForbiddenReference:
        def __array__(self, *args, **kwargs):
            raise AssertionError("review tried to read an evaluator-only object")
    c,f = specimen()
    c["score"] = c["reference"] = f["ground_truth"] = ForbiddenReference()
    assert propose(c,f)["regions"]


def test_task_policy_changes_a_cut_on_identical_images():
    c,f = specimen("add")
    f["labels"][17:27,34:45] = 0
    f["image"][18:25,34:45] = 108
    paired = [propose({**c,"task_rules_enabled":enabled},f) for enabled in (True,False)]
    cuts = [unpack(out,f["image"].shape,"add_mask") for out in paired]
    assert np.count_nonzero(cuts[0] != cuts[1]) == 77
    assert "heart_draft_distance" in paired[0]["tool_receipts"][0]["prior_ids"]

    mask = np.zeros((44,50),np.int16)
    mask[12:32,12:35] = 1
    image = mask.astype(np.float32)*100
    image[12:32,29:35] = 45
    c.update(task_id="msd_task06_lung",modality="CT",intent="remove",box=[22,9,38,34])
    f = dict(image=image,labels=mask,spacing=[1,1],neighbors=[dict(offset=1,image=image,labels=np.zeros_like(mask))])
    paired = [propose({**c,"task_rules_enabled":enabled},f) for enabled in (True,False)]
    cuts = [unpack(out,mask.shape,"remove_mask") for out in paired]
    assert not cuts[0].any() and cuts[1].sum() == 120
    assert "lung_neighbor_absence_guard" in paired[0]["tool_receipts"][0]["prior_ids"]


def test_unprocessed_labels_never_supply_background_samples():
    c,f = specimen('add')
    f['label_coverage'] = f['labels'] != 0
    assert propose(c,f)['status']=='abstained'
    neighbor = dict(image=f['image'].copy(),labels=f['labels'].copy(),offset=-1)
    delta = neighbor['labels'] != 0
    c['source_delta'] = dict(source_edit_id='saved',add_mask=delta)
    f.update(labels=np.zeros_like(f['labels']),label_coverage=np.zeros_like(delta),neighbors=[neighbor])
    out = propose(c,f)
    assert out['regions'] and out['tool_receipts'][0]['background_source']=='adjacent_saved_draft'
