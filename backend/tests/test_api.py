"""接口测试：完整学习流程、输入校验、持久化、答案不泄露、教师候选标签流程。"""
import base64
import gzip
import io
import json

import nibabel as nib
import numpy as np
import pytest

from conftest import TEACHER, make_client, requires_data

pytestmark = requires_data


def _gt(case_id, si):
    from app.store import load_case
    return load_case(case_id).target_slice("sagittal", si, [1, 2])


def _b64(m):
    return base64.b64encode(np.ascontiguousarray(m, np.uint8).tobytes()).decode()


def _first(client, mode):
    return next(e for e in client.get("/api/exercises", params={"mode": mode}).json())


def _payload(ex, masks):
    return {"label_version_id": ex["answer_label_version_id"],
            "masks": [{"slice_index": si, "height": ex["height"], "width": ex["width"], "mask": _b64(m)}
                      for si, m in masks.items()]}


def test_full_learning_flow(client):
    item = _first(client, "practice")
    ex = client.get(f"/api/exercises/{item['id']}").json()
    assert ex["hints_allowed"] and len(ex["target_slices"]) == 3
    sl = client.get(f"/api/exercises/{ex['id']}/slices/{ex['target_slices'][0]}").json()
    assert sl["height"] == ex["height"] and len(sl["data"]) == ex["height"] * ex["width"]
    att = client.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
    assert att["status"] == "in_progress" and att["attempt_no"] == 1
    # 同一题目再次进入会恢复同一个进行中的作答
    assert client.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()["id"] == att["id"]

    t0, t1, t2 = ex["target_slices"]
    perfect = _gt(ex["case_id"], t0)
    r = client.put(f"/api/attempts/{att['id']}/draft", json=_payload(ex, {t0: perfect}))
    assert r.status_code == 200, r.text
    st = client.get(f"/api/attempts/{att['id']}").json()
    assert [m["slice_index"] for m in st["masks"]] == [t0]
    assert st["masks"][0]["mask"] == _b64(perfect)

    h1 = client.post(f"/api/attempts/{att['id']}/hints", json={"level": 1, "slice_index": t0}).json()
    assert len(h1["references"]) == 4 and all("labels" not in r for r in h1["references"])
    assert all(r["case_id"] != ex["case_id"] for r in h1["references"])
    h2 = client.post(f"/api/attempts/{att['id']}/hints", json={"level": 2, "slice_index": t0}).json()
    assert all("labels" in r for r in h2["references"])
    h3 = client.post(f"/api/attempts/{att['id']}/hints", json={"level": 3}).json()
    assert "观察要点" in h3["teaching_note"]

    shifted = np.roll(_gt(ex["case_id"], t1), 3, axis=1)
    res = client.post(f"/api/attempts/{att['id']}/submit",
                      json=_payload(ex, {t0: perfect, t1: shifted})).json()  # t2 未画
    per = {s["slice_index"]: s for s in res["slices"]}
    assert per[t0]["dice"] == 1.0 and 0 < per[t1]["dice"] < 1 and per[t2]["dice"] == 0.0
    assert per[t2]["submitted"] is False
    assert res["max_hint_level"] == 3 and len(res["hints"]) == 3
    assert any(f["rule"] == "R2" for f in res["feedback"])
    assert res["summary"]["area_unit"] == "mm²"
    em = np.frombuffer(base64.b64decode(per[t1]["error_map"]), np.uint8)
    assert set(np.unique(em).tolist()) <= {0, 1, 2, 3} and (em == 3).any()

    # 重复提交被拒绝；结果可再次读取
    assert client.post(f"/api/attempts/{att['id']}/submit", json=_payload(ex, {})).status_code == 409
    assert client.get(f"/api/attempts/{att['id']}/result").status_code == 200

    # 错题本与再次练习
    assert client.put(f"/api/bookmarks/{ex['id']}/mistake").status_code == 200
    assert [e["id"] for e in client.get("/api/bookmarks", params={"kind": "mistake"}).json()] == [ex["id"]]
    att2 = client.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
    assert att2["id"] != att["id"] and att2["attempt_no"] == 2 and att2["masks"] == []
    res2 = client.post(f"/api/attempts/{att2['id']}/submit",
                       json=_payload(ex, {t: _gt(ex["case_id"], t) for t in ex["target_slices"]})).json()
    assert res2["summary"]["dice"] == 1.0 and res2["max_hint_level"] == 0
    cmp_ = client.get("/api/compare", params={"a": att["id"], "b": att2["id"]}).json()
    assert cmp_["dice_change"] > 0
    hist = client.get("/api/history").json()
    assert [a["id"] for a in hist["attempts"]] == [att["id"], att2["id"]]
    assert hist["attempts"][0]["assisted"] and not hist["attempts"][1]["assisted"]
    recs = client.get("/api/review/recommendations").json()
    assert recs["items"] and recs["items"][0]["exercise"]["id"] == ex["id"]
    home = client.get("/api/home").json()["summary"]
    assert home["submitted_attempts"] == 2 and home["completed_exercises"] == 1 and home["mean_latest_dice"] == 1.0
    done = client.get("/api/exercises", params={"filter": "done"}).json()
    assert [e["id"] for e in done] == [ex["id"]]


def test_mask_validation_errors(client):
    ex = client.get(f"/api/exercises/{_first(client, 'practice')['id']}").json()
    att = client.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
    t0 = ex["target_slices"][0]
    url = f"/api/attempts/{att['id']}/submit"
    wrong = {"label_version_id": ex["answer_label_version_id"],
             "masks": [{"slice_index": t0, "height": ex["height"] + 1, "width": ex["width"],
                        "mask": _b64(np.zeros((ex["height"] + 1, ex["width"])))}]}
    r = client.post(url, json=wrong)
    assert r.status_code == 422 and "尺寸" in r.json()["detail"]
    short = {"label_version_id": ex["answer_label_version_id"],
             "masks": [{"slice_index": t0, "height": ex["height"], "width": ex["width"],
                        "mask": _b64(np.zeros(10))}]}
    r = client.post(url, json=short)
    assert r.status_code == 422 and "长度" in r.json()["detail"]
    vals = _payload(ex, {t0: np.full((ex["height"], ex["width"]), 7)})
    r = client.post(url, json=vals)
    assert r.status_code == 422 and "取值" in r.json()["detail"]
    non_target = next(i for i in range(ex["n_slices"]) if i not in ex["target_slices"])
    r = client.post(url, json=_payload(ex, {non_target: np.zeros((ex["height"], ex["width"]))}))
    assert r.status_code == 422 and "目标切片" in r.json()["detail"]
    bad_lv = _payload(ex, {t0: np.zeros((ex["height"], ex["width"]))})
    bad_lv["label_version_id"] += 99999
    assert client.post(url, json=bad_lv).status_code == 409
    # 失败的提交不会改变作答状态
    assert client.get(f"/api/attempts/{att['id']}").json()["status"] == "in_progress"
    assert client.get("/api/exercises/999999").status_code == 404


def test_request_size_limit(tmp_db):
    with make_client(max_body=4096) as c:
        ex = c.get(f"/api/exercises/{_first(c, 'practice')['id']}").json()
        att = c.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
        big = {"label_version_id": 1, "masks": [{"slice_index": 0, "height": 100, "width": 100,
                                                 "mask": "A" * 20000}]}
        r = c.post(f"/api/attempts/{att['id']}/submit", json=big)
        assert r.status_code == 413 and "过大" in r.json()["detail"]


def test_persistence_across_restart(tmp_db):
    with make_client() as c:
        ex = c.get(f"/api/exercises/{_first(c, 'practice')['id']}").json()
        att = c.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
        t0 = ex["target_slices"][0]
        m = _gt(ex["case_id"], t0)
        c.put(f"/api/attempts/{att['id']}/draft", json=_payload(ex, {t0: m}))
        c.put(f"/api/bookmarks/{ex['id']}/favorite")
        ex_b = c.get(f"/api/exercises/{_first(c, 'exam')['id']}").json()
        att_b = c.post(f"/api/exercises/{ex_b['id']}/attempts", json={}).json()
        c.post(f"/api/attempts/{att_b['id']}/submit", json=_payload(ex_b, {}))
        c.put(f"/api/bookmarks/{ex_b['id']}/mistake")
    # 新的应用实例（模拟服务重启）
    with make_client() as c2:
        st = c2.get(f"/api/attempts/{att['id']}").json()
        assert st["status"] == "in_progress" and st["masks"][0]["mask"] == _b64(m)
        assert c2.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()["id"] == att["id"]
        assert [e["id"] for e in c2.get("/api/bookmarks", params={"kind": "favorite"}).json()] == [ex["id"]]
        assert [e["id"] for e in c2.get("/api/bookmarks", params={"kind": "mistake"}).json()] == [ex_b["id"]]
        hist = c2.get("/api/history").json()
        assert [a["id"] for a in hist["attempts"]] == [att_b["id"]]
        assert c2.get(f"/api/attempts/{att_b['id']}/result").json()["summary"]["dice"] == 0.0


FORBIDDEN_KEYS = {"gt_mask", "gt_parts", "labels", "answer_mask", "error_map", "mask_gt", "teaching_note",
                  "dataset_gt_mask"}


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


@pytest.mark.parametrize("mode", ["exam", "practice"])
def test_no_answer_leak_before_submit(client, mode):
    ex = client.get(f"/api/exercises/{_first(client, mode)['id']}").json()
    gt_b64 = {_b64(_gt(ex["case_id"], t)) for t in ex["target_slices"]}
    responses = [client.get(f"/api/exercises/{ex['id']}"), client.get("/api/exercises"),
                 client.get("/api/home"), client.get("/api/meta"), client.get("/api/history")]
    responses += [client.get(f"/api/exercises/{ex['id']}/slices/{i}") for i in range(ex["n_slices"])]
    att = client.post(f"/api/exercises/{ex['id']}/attempts", json={})
    responses.append(att)
    aid = att.json()["id"]
    t0 = ex["target_slices"][0]
    responses.append(client.put(f"/api/attempts/{aid}/draft",
                                json=_payload(ex, {t0: np.zeros((ex["height"], ex["width"]))})))
    responses.append(client.get(f"/api/attempts/{aid}"))
    h1 = client.post(f"/api/attempts/{aid}/hints", json={"level": 1, "slice_index": t0})
    if mode == "exam":
        assert h1.status_code == 403
    else:
        responses.append(h1)
    res = client.get(f"/api/attempts/{aid}/result")
    assert res.status_code == 409
    ref = client.get(f"/api/reference/cases/{ex['case_id']}/slices/{t0}")
    assert ref.status_code == 403
    assert client.get(f"/api/admin/exercises/{ex['id']}/preview/{t0}").status_code == 403
    assert client.get(f"/api/admin/labels/{ex['answer_label_version_id']}/slices/{t0}").status_code == 403
    for r in responses:
        assert r.status_code == 200, r.text
        body = r.json()
        own = body if not isinstance(body, dict) or "references" not in body else \
            {k: v for k, v in body.items() if k != "references"}
        leaked = FORBIDDEN_KEYS & set(_keys(own))
        assert not leaked, f"{r.request.url} 泄露字段 {leaked}"
        text = r.text
        assert not any(g in text for g in gt_b64), f"{r.request.url} 包含 GT 掩膜编码"
    # 提示中的参考病例不是当前影像
    if mode == "practice":
        assert all(x["case_id"] != ex["case_id"] for x in h1.json()["references"])
        thumbs = client.get(f"/api/thumbs/{ex['case_id']}/{t0}.png")
        assert thumbs.status_code == 200 and thumbs.headers["content-type"] == "image/png"


def test_answer_version_change_invalidates_attempt(client):
    ex = client.get(f"/api/exercises/{_first(client, 'practice')['id']}").json()
    att = client.post(f"/api/exercises/{ex['id']}/attempts", json={}).json()
    cand = client.post(f"/api/admin/cases/{ex['case_id']}/candidates/generate", headers=TEACHER).json()
    rev = client.post(f"/api/admin/labels/{cand['id']}/approve", headers=TEACHER, json={"note": "ok"}).json()
    r = client.patch(f"/api/admin/exercises/{ex['id']}", headers=TEACHER, json={"answer_label_version_id": rev["id"]})
    assert r.status_code == 200
    r = client.post(f"/api/attempts/{att['id']}/submit", json=_payload(ex, {}))
    assert r.status_code == 409 and "答案版本" in r.json()["detail"]


def test_teacher_candidate_workflow(client):
    assert client.get("/api/admin/import-status").status_code == 403
    st = client.get("/api/admin/import-status", headers=TEACHER).json()
    assert st["report"]["validation"]["valid_pairs"] == 260
    exs = client.get("/api/admin/exercises", headers=TEACHER).json()
    ex = exs[0]
    case_id = ex["case_id"]
    # 生成候选：属于 auto_candidate / pending，不能直接作为评分答案
    cand = client.post(f"/api/admin/cases/{case_id}/candidates/generate", headers=TEACHER).json()
    assert cand["source"] == "auto_candidate" and cand["review_status"] == "pending"
    r = client.patch(f"/api/admin/exercises/{ex['id']}", headers=TEACHER, json={"answer_label_version_id": cand["id"]})
    assert r.status_code == 422 and "候选" in r.json()["detail"]
    t0 = ex["target_slices"][0]
    hidden = client.get(f"/api/admin/labels/{cand['id']}/slices/{t0}", headers=TEACHER).json()
    assert "dataset_gt_mask" not in hidden and "dice_vs_dataset_gt" not in hidden
    sl = client.get(f"/api/admin/labels/{cand['id']}/slices/{t0}?include_gt=true", headers=TEACHER).json()
    assert 0 <= sl["dice_vs_dataset_gt"] <= 1
    # 候选不是 GT 的拷贝（迁移自其他影像）
    assert sl["mask"] != sl["dataset_gt_mask"]
    # 教师修改候选
    h, w = sl["height"], sl["width"]
    edited = np.zeros((h, w), np.uint8)
    edited[5:10, 5:10] = 1
    r = client.put(f"/api/admin/labels/{cand['id']}/slices/{t0}", headers=TEACHER,
                   json={"height": h, "width": w, "mask": _b64(edited)})
    assert r.status_code == 200
    rev = client.post(f"/api/admin/labels/{cand['id']}/approve", headers=TEACHER, json={"note": "复核"}).json()
    assert rev["source"] == "reviewed_label" and rev["review_status"] == "approved" and rev["parent_id"] == cand["id"]
    # 已确认后原候选不能再改
    assert client.put(f"/api/admin/labels/{cand['id']}/slices/{t0}", headers=TEACHER,
                      json={"height": h, "width": w, "mask": _b64(edited)}).status_code == 409
    r = client.patch(f"/api/admin/exercises/{ex['id']}", headers=TEACHER, json={"answer_label_version_id": rev["id"]})
    assert r.status_code == 200 and r.json()["answer_label"]["source"] == "reviewed_label"
    # 学生按新答案评分
    detail = client.get(f"/api/exercises/{ex['id']}").json()
    att = client.post(f"/api/exercises/{ex['id']}/attempts", json={"new": True}).json()
    res = client.post(f"/api/attempts/{att['id']}/submit", json=_payload(detail, {t0: edited})).json()
    per = {s["slice_index"]: s for s in res["slices"]}
    assert per[t0]["dice"] == 1.0 and res["label_version"]["source"] == "reviewed_label"
    labels = client.get(f"/api/admin/cases/{case_id}/labels", headers=TEACHER).json()
    assert {l["source"] for l in labels} == {"dataset_gt", "auto_candidate", "reviewed_label"}
    actions = [a["action"] for l in labels for a in l["reviews"]]
    assert {"generate", "edit", "approve", "set_answer"} <= set(actions)
    # 停用题目后学生不可见
    client.patch(f"/api/admin/exercises/{ex['id']}", headers=TEACHER, json={"status": "disabled"})
    assert client.get(f"/api/exercises/{ex['id']}").status_code == 404
    assert ex["id"] not in [e["id"] for e in client.get("/api/exercises").json()]
    stats = client.get("/api/admin/stats", headers=TEACHER).json()
    assert stats["total_submitted"] == 1


def test_candidate_import_validation(client):
    from app.store import load_case
    ex = client.get("/api/admin/exercises", headers=TEACHER).json()[1]
    case = load_case(ex["case_id"])
    m = case.meta
    vol = np.zeros(m["orig_shape"], np.uint8)
    vol[10:15, 10:20, 10:20] = 1
    img = nib.Nifti1Image(vol, np.array(m["orig_affine"]))
    data = gzip.compress(img.to_bytes())
    r = client.post(f"/api/admin/cases/{ex['case_id']}/candidates/import", headers=TEACHER,
                    files={"file": ("cand.nii.gz", data)}, data={"method": "external_model_x"})
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "auto_candidate" and r.json()["method"] == "imported:external_model_x"
    wrong = nib.Nifti1Image(np.zeros((5, 5, 5), np.uint8), np.eye(4))
    r = client.post(f"/api/admin/cases/{ex['case_id']}/candidates/import", headers=TEACHER,
                    files={"file": ("bad.nii.gz", gzip.compress(wrong.to_bytes()))})
    assert r.status_code == 422 and "尺寸" in r.json()["detail"]
    r = client.post(f"/api/admin/cases/{ex['case_id']}/candidates/import", headers=TEACHER,
                    files={"file": ("x.png", b"123")})
    assert r.status_code == 422
