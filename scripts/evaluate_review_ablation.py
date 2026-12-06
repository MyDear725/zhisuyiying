"""Paired fixed-box review replay. Real images run locally and have no evaluator labels.

python scripts/evaluate_review_ablation.py --assets PATH --legacy-data PATH --output report.json
Add --synthetic-vision to send only the procedural phantom to the configured image service.
"""

import argparse
import base64
import hashlib
import io
import json
import sqlite3
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import PROJECT_ROOT
from app.imaging import PLANES, extract_slice
from app.review_agent import propose


def sha(data):
    return hashlib.sha256(np.ascontiguousarray(data).tobytes()).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def metrics(mask, truth, spacing):
    """Isolated synthetic evaluator; never passed to propose."""
    denominator = int(mask.sum() + truth.sum())
    both_empty = denominator == 0
    left = mask ^ ndimage.binary_erosion(mask)
    right = truth ^ ndimage.binary_erosion(truth)
    distance = None
    if left.any() and right.any():
        to_ref = ndimage.distance_transform_edt(~right, sampling=spacing)[left]
        to_mask = ndimage.distance_transform_edt(~left, sampling=spacing)[right]
        distance = round(float(max(np.percentile(to_ref, 95), np.percentile(to_mask, 95))), 4)
    return {
        "dice": None if both_empty else round(2 * int((mask & truth).sum()) / denominator, 6),
        "both_empty": both_empty,
        "fp": int((mask & ~truth).sum()),
        "fn": int((truth & ~mask).sum()),
        "hd95_mm": distance,
    }


def compose(before, regions):
    after = before.copy()
    for region in regions:
        x, y, u, v = region["bbox"]
        current = after[y:v, x:u]
        for field, state in (("add_mask", True), ("remove_mask", False)):
            delta = np.frombuffer(base64.b64decode(region[field], validate=True), np.uint8).reshape(
                v - y, u - x
            )
            current[delta != 0] = state
    return after


def paired(context, frames, provenance, *, synthetic_truth=None, synthetic_vision=False):
    current = frames["labels"] == context["label_value"]
    settings = [
        ("keep", {}),
        ("image_cut", {"use_priors": False, "knowledge_enabled": False}),
        ("image_adjacent", {"use_priors": True, "knowledge_enabled": False}),
        ("retrieve_only", {"use_priors": True, "knowledge_enabled": True, "task_rules_enabled": False}),
        ("task_rules", {"use_priors": True, "knowledge_enabled": True, "task_rules_enabled": True}),
    ]
    if synthetic_vision and synthetic_truth is not None and context["intent"] == "reshape":
        settings.extend(
            [
                ("vision_without_priors", {"mode": "vision", "consent": True, "use_priors": False}),
                ("vision_with_priors", {"mode": "vision", "consent": True, "use_priors": True}),
            ]
        )
    result = dict(
        context=context,
        provenance=provenance,
        initial_sha256=sha(current.astype(np.uint8)),
        frame_sha256=sha(frames["image"]),
        fixed_box_count=1,
        arms=[],
    )
    candidate_masks = {}
    for name, flags in settings:
        if name == "keep":
            outcome = {
                "status": "unchanged",
                "regions": [],
                "tool_receipts": [],
                "citations": [],
                "reason": "保留初稿。",
                "evidence": [],
            }
        else:
            outcome = propose({**context, **flags}, frames)
        regions = outcome["regions"]
        after = compose(current, regions)
        mask_digest = sha(after.astype(np.uint8))
        arm = dict(
            arm=name,
            status=outcome["status"],
            reason=outcome["reason"],
            run_mode=outcome.get("run_mode", "local"),
            added=int((after & ~current).sum()),
            removed=int((~after & current).sum()),
            final_sha256=mask_digest,
            region_count=len(regions),
            needs_review=sum(r["status"] == "needs_review" for r in regions),
            source_ids=[c["source_id"] for c in outcome["citations"]],
            receipts=outcome["tool_receipts"],
            regions=[
                {
                    k: r[k]
                    for k in (
                        "region_id",
                        "bbox",
                        "action",
                        "prior_ids",
                        "source_ids",
                        "evidence_ids",
                        "energy_delta",
                        "with_without_prior_changed",
                        "status",
                        "added_pixels",
                        "removed_pixels",
                        "conflict_pixels",
                        "boundary_shift_mm",
                        "reason",
                    )
                }
                | ({"vision_review": r["vision_review"]} if "vision_review" in r else {})
                for r in regions
            ],
            evidence=outcome["evidence"],
        )
        if synthetic_truth is not None:
            arm["metrics"] = metrics(after, synthetic_truth, frames["spacing"])
            arm["harmful_pixel_count"] = int(((after != current) & (after != synthetic_truth)).sum())
            arm["harmful_regions"] = sum(
                np.count_nonzero(compose(current, [r]) != synthetic_truth)
                > np.count_nonzero(current != synthetic_truth)
                for r in regions
            )
        if synthetic_truth is None:
            arm["_patches"] = regions
        candidate_masks[name] = after
        result["arms"].append(arm)
    result["adjacency_changed_pixels"] = int(
        np.count_nonzero(candidate_masks["image_cut"] != candidate_masks["image_adjacent"])
    )
    result["retrieval_changed_pixels"] = int(
        np.count_nonzero(candidate_masks["image_adjacent"] != candidate_masks["retrieve_only"])
    )
    result["task_rules_changed_pixels"] = int(
        np.count_nonzero(candidate_masks["retrieve_only"] != candidate_masks["task_rules"])
    )
    if synthetic_truth is None:
        result["_frozen"] = (
            candidate_masks,
            frames.get("score_scope", frames["label_coverage"]),
            frames["spacing"],
        )
    result["real_vision"] = (
        "synthetic_only" if synthetic_truth is not None else "skipped_no_patient_image_transmission"
    )
    return result


def directed_draft(data, case, vid):
    # Read only the raw frozen direct prediction from an independent local copy.
    with sqlite3.connect((data / "app.db").resolve().as_uri() + "?mode=ro", uri=True) as conn:
        row = conn.execute(
            """SELECT m.labels_npz,m.metadata_json FROM model_volumes m
            JOIN label_versions v ON m.label_version_id=v.id WHERE v.case_id=? AND v.id=?
            AND v.method='bi_jros_seg_decoder_v1'""",
            (case, vid),
        ).fetchone()
    if not row:
        raise FileNotFoundError("缺少登记的直接推理初稿")
    with np.load(io.BytesIO(row[0]), allow_pickle=False) as snapshot:
        return snapshot["labels"], json.loads(row[1])["checkpoint_sha256"]


def load_case(item, assets, data):
    case = item["case"]
    image_path = data / item["legacy_image"] if "legacy_image" in item else assets / (case + ".nii.gz")
    volume_nii = nib.as_closest_canonical(nib.load(image_path))
    image = volume_nii.get_fdata(dtype=np.float32)
    if "legacy_direct_id" in item:
        labels, ckpt = directed_draft(data, case, item["legacy_direct_id"])
        contexts = [
            dict(plane=item["plane"], slice_index=i, label_value=item["label_value"], box=item["box"])
            for i in item["slice_indices"]
        ]
        coverage = {"scope": "volume"}
        draft_source = {
            "method": "bi_jros_seg_decoder_v1",
            "checkpoint_sha256": ckpt,
            "legacy_id": item["legacy_direct_id"],
        }
    else:
        method = item.get("method", "seeded_region_growing")
        stem = assets / (case + "_" + method)
        labels = np.load(str(stem) + ".npy", mmap_mode="r", allow_pickle=False)
        log = json.loads(Path(str(stem) + ".json").read_text(encoding="utf-8"))
        if log["task_id"] != item["task_id"] or file_sha(str(stem) + ".npy") != log["volume_sha256"]:
            raise ValueError("初稿校验值或任务不匹配")
        if file_sha(image_path) != log["image_sha256"]:
            raise ValueError("影像与运行回执不匹配")
        coverage = log["coverage"]
        contexts = [item.get("review_prompt") or log["prompt"]]
        draft_source = {
            "method": log.get("method", method),
            "scenario": method,
            "prompt_origin": log["prompt_origin"],
            "draft_sha256": log["volume_sha256"],
        }
    if labels.shape != image.shape or labels.dtype.kind not in "uib":
        raise ValueError("初稿与显示网格不匹配")
    for item_ctx in contexts:
        c = {
            **item_ctx,
            "task_id": item["task_id"],
            "modality": item["modality"],
            "mode": "local",
            "consent": False,
        }
        pl, idx, label = c["plane"], c["slice_index"], c["label_value"]
        spec = PLANES[pl]
        spacing = volume_nii.header.get_zooms()
        frame = lambda vol, k: extract_slice(vol, pl, k)

        def covered(k):
            mask = np.full(frame(labels, k).shape, coverage["scope"] == "volume", bool)
            for patch in coverage.get("regions", []):
                if (
                    coverage.get("plane") == pl
                    and patch["slice_index"] == k
                    and patch["label_value"] == label
                ):
                    x, y, u, v = patch["box"]
                    mask[y:v, x:u] = True
            return mask

        frames = {
            "image": frame(image, idx),
            "labels": frame(labels, idx),
            "label_coverage": covered(idx),
            "spacing": [float(spacing[spec.row_axis]), float(spacing[spec.col_axis])],
            "neighbors": [
                {
                    "image": frame(image, idx + offset),
                    "labels": frame(labels, idx + offset),
                    "valid_mask": covered(idx + offset),
                    "offset": offset,
                }
                for offset in (-1, 1)
                if 0 <= idx + offset < image.shape[spec.fixed_axis]
            ],
        }
        if item.get("score_shared_box"):
            x, y, u, v = c["box"]
            roi = np.zeros(frames["image"].shape, bool)
            roi[y:v, x:u] = True
            frames["score_scope"] = roi & frames["label_coverage"]
        info = {
            "case": case,
            "split": item["split"],
            "group": item["group"],
            "group_source": item["group_source"],
            "proposal_reference_access": False,
            "coverage_scope": coverage["scope"],
            "score_scope": "shared_roi" if item.get("score_shared_box") else coverage["scope"],
            "review_box_origin": item.get("review_box_origin"),
            "draft": draft_source,
            "canonical_shape": list(image.shape),
            "canonical_affine": volume_nii.affine.tolist(),
        }
        for intent in ("add", "remove", "reshape"):
            yield paired({**c, "intent": intent}, frames, info)


def phantom(use_vision):
    yy, xx = np.mgrid[:48, :63]
    truth = (xx - 32) ** 2 + (yy - 24) ** 2 <= 11**2
    old = truth.copy()
    old[18:25, 36:46] = False
    old[23:30, 41:48] = True
    image = np.where(truth, 220, -35).astype(np.float32)
    near = old.copy()
    near[20:24, 38:41] = True
    image[20:24, 38:41] = 85
    f = dict(
        image=image,
        labels=old.astype(np.int16),
        spacing=[1.3, 0.8],
        neighbors=[dict(offset=1, image=np.roll(image, 1, axis=0), labels=near.astype(np.int16))],
    )
    for intent in ("add", "remove", "reshape"):
        c = dict(
            task_id="msd_task02_heart",
            modality="MRI",
            intent=intent,
            label_value=1,
            plane="axial",
            slice_index=10,
            box=[30, 15, 51, 34],
            mode="local",
            consent=False,
        )
        yield paired(
            c,
            f,
            {
                "case": "procedural-phantom",
                "group": "synthetic",
                "split": "synthetic",
                "reference": "procedural geometry used only after prediction",
            },
            synthetic_truth=truth,
            synthetic_vision=use_vision,
        )


def score_frozen(rows, refs, assets, data):
    """Evaluation phase starts only after every proposal for every scan has been frozen."""
    cache = {}
    for row in rows:
        if "_frozen" not in row:
            continue
        masks, valid, spacing = row.pop("_frozen")
        old = masks["keep"]
        ctx, meta = row["context"], row["provenance"]
        case = meta["case"]
        spec = refs.get(case)
        reference = None
        reason = "no_verified_reference"
        if spec and spec["task_id"] == ctx["task_id"]:
            if case not in cache:
                path = (assets if spec["root"] == "assets" else data) / spec["file"]
                if path.is_file() and file_sha(path) == spec["sha256"]:
                    cache[case] = nib.as_closest_canonical(nib.load(path))
                else:
                    cache[case] = None
            nii = cache[case]
            if nii is None:
                reason = "reference_missing_or_hash_mismatch"
            elif tuple(nii.shape) != tuple(meta["canonical_shape"]) or not np.allclose(
                nii.affine, meta["canonical_affine"], atol=1e-4, rtol=0
            ):
                reason = "reference_grid_mismatch"
            elif not valid.any():
                reason = "invalid_reference_or_empty_coverage"
            else:
                if (case, ctx["plane"], ctx["slice_index"]) not in cache:
                    cache[case, ctx["plane"], ctx["slice_index"]] = extract_slice(
                        np.asanyarray(nii.dataobj), ctx["plane"], ctx["slice_index"]
                    )
                values = cache[case, ctx["plane"], ctx["slice_index"]]
                if (
                    np.isfinite(values).all()
                    and np.equal(values, np.rint(values)).all()
                    and np.isin(values, spec["native_values"]).all()
                    and ctx["label_value"] in spec["native_values"]
                ):
                    reference = (values == ctx["label_value"]) & valid
                else:
                    reason = "reference_value_schema_mismatch"
        row["evaluation"] = {
            "status": "scored" if reference is not None else reason,
            "coverage_pixels": int(valid.sum()),
            "source": spec["source"] if spec else None,
            "sha256": spec["sha256"] if spec else None,
            "target_pixels_in_coverage": int(reference.sum()) if reference is not None else None,
        }
        for arm in row["arms"]:
            patches = arm.pop("_patches", [])
            if reference is None:
                continue
            after = masks[arm["arm"]] & valid
            base = old & valid
            measures = metrics(after, reference, spacing)
            if not valid.all():
                measures["hd95_mm"] = None  # a truncated contour does not define whole-target HD95
            arm["metrics"] = measures
            before = row["arms"][0]["metrics"]["dice"]
            after_dice = measures["dice"]
            arm["dice_delta_vs_keep"] = (
                None if before is None or after_dice is None else round(after_dice - before, 6)
            )
            add, rem = after & ~base, base & ~after
            arm["edit_counts"] = {
                "correct_add": int((add & reference).sum()),
                "false_add": int((add & ~reference).sum()),
                "correct_remove": int((rem & ~reference).sum()),
                "false_remove": int((rem & reference).sum()),
            }
            arm["harmful_regions"] = sum(
                np.count_nonzero(((compose(old, [p]) & valid) != reference))
                > np.count_nonzero(base != reference)
                for p in patches
            )
            arm["actionable_region_count"] = sum(
                bool(p["added_pixels"] or p["removed_pixels"]) for p in patches
            )


def expert_prompts(refs, assets):
    """Separate evaluator process: choose one deterministic ROI, never a best-performing slice."""
    output = {}
    for case, spec in refs.items():
        if not spec.get("simulate_expert"):
            continue
        path = assets / spec["file"]
        if not path.exists() or file_sha(path) != spec["sha256"]:
            continue
        label = spec.get("expert_label_value", 1)
        reference = np.asanyarray(nib.as_closest_canonical(nib.load(path)).dataobj) == label
        if not reference.any():
            continue
        index = int(np.argmax(reference.sum(axis=(0, 1))))
        frame = extract_slice(reference, "axial", index)
        ys, xs = np.where(frame)
        py = int(np.ceil((ys.max() - ys.min() + 1) * 0.20))
        px = int(np.ceil((xs.max() - xs.min() + 1) * 0.20))
        box = [
            max(0, xs.min() - px),
            max(0, ys.min() - py),
            min(frame.shape[1], xs.max() + 1 + px),
            min(frame.shape[0], ys.max() + 1 + py),
        ]
        output[case] = {
            "plane": "axial",
            "slice_index": index,
            "label_value": label,
            "box": list(map(int, box)),
        }
    return output


def prepare_drafts(prompts, items, assets, data, scenario):
    """New target-only process consumes four integers and the fixed slice/label; no reference access."""
    from app.segmentation_methods.seeded import segment

    for case, prompt in prompts.items():
        item = next(r for r in items if r["case"] == case)
        image_path = data / item["legacy_image"] if "legacy_image" in item else assets / (case + ".nii.gz")
        nii = nib.as_closest_canonical(nib.load(image_path))
        task = {
            "labels": {"0": "背景", str(prompt["label_value"]): "目标"},
            "protocol": "exclusive",
            "plane": prompt["plane"],
        }
        result = segment(nii.get_fdata(dtype=np.float32), task, prompt)
        stem = assets / (case + "_" + scenario)
        np.save(str(stem) + ".npy", result["volume"])
        record = {
            "method": "seeded_region_growing",
            "task_id": item["task_id"],
            "prompt": prompt,
            "coverage": result["coverage"],
            "prompt_origin": (
                "fixed historical ROI and slice for all three subject-separated OASIS holdouts"
                if scenario == "fixed_holdout"
                else "simulated expert bounding box, maximum target-area axial slice, 20% margins; no reference pixels passed to segmentation or review"
            ),
            "seeds": result["metadata"]["seeds"],
            "volume_sha256": file_sha(str(stem) + ".npy"),
            "image_sha256": file_sha(image_path),
        }
        Path(str(stem) + ".json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def markdown_report(report):
    real = [r for r in report["rows"] if r["provenance"]["split"] != "synthetic"]
    scored = [r for r in real if r["evaluation"]["status"] == "scored"]
    vision = [a for r in report["rows"] for a in r["arms"] if a["arm"].startswith("vision_")]
    measured = [r["arms"][4] for r in scored]
    deltas = [a["dice_delta_vs_keep"] for a in measured if a["dice_delta_vs_keep"] is not None]

    def number(n):
        return "—" if n is None else f"{n:.6f}"

    def effect(n):
        return sum(r[n] > 0 for r in real)

    lines = [
        "# 多器官纠错同框消融实测",
        "",
        f"实图共 {len(set(r['provenance']['case'] for r in real))} 个扫描编号，{len(real)} 个切片与操作组合，{len(scored)} 个组合有可评分参考。"
        f"另有 {len(report['skipped'])} 个登记场景因影像或初稿缺失跳过。每个组合复用同一张已保存初稿、同一框、同一片和同一操作。",
        "",
        f"接受全部建议后，{len(deltas)} 组前后 Dice 均有定义，其中 {sum(d > 0 for d in deltas)} 组上升、{sum(d < 0 for d in deltas)} 组下降、{sum(d == 0 for d in deltas)} 组持平。"
        f"其余 {len(measured) - len(deltas)} 组至少一方比较结果属于双空。独立评估的 {sum(a['actionable_region_count'] for a in measured)} 个可操作区域中，{sum(a['harmful_regions'] for a in measured)} 个单独接受后增加了错误像素。相同扫描的多个操作重复使用原图，不是独立受试者。",
        "",
        f"实图中，加入邻片空间项改变了 {effect('adjacency_changed_pixels')}/{len(real)} 组候选，"
        f"仅检索文字改变了 {effect('retrieval_changed_pixels')}/{len(real)} 组，执行任务规则后改变了 {effect('task_rules_changed_pixels')}/{len(real)} 组。"
        "检索用本地任务、类别、模态和协议字段匹配。来源说明任务定义。距离权重及邻片规则由项目实现。",
        "",
        "## 每个病例与操作的结果",
        "",
        "统计假设接受全部可操作的本地建议，包括待复核区域。表中片号从 0 计。Dice 只计入方法实际覆盖的已知区域。"
        "“有害/建议”统计接受该区域后错误像素增加的区域数及可操作区域数。保护冲突没有可写像素。",
        "",
        "|病例与提示|切片|操作|初稿 Dice|接受后 Dice|新增/删除|FP/FN|有害/建议|邻片/任务规则改变像素|",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in real:
        p, c = r["provenance"], r["context"]
        a, b = r["arms"][4], r["arms"][0]
        m = a.get("metrics", {})
        scenario = p["draft"].get("scenario", "历史初稿")
        scenario = {
            "seeded_region_growing": "几何框",
            "expert_seeded": "模拟专家框",
            "fixed_holdout": "受试者留出框",
        }.get(scenario, scenario)
        if p.get("review_box_origin"):
            scenario += " · " + p["review_box_origin"]
        harm = (
            str(a.get("harmful_regions", "—"))
            + "/"
            + str(
                a.get(
                    "actionable_region_count",
                    sum(k["added_pixels"] + k["removed_pixels"] > 0 for k in a["regions"]),
                )
            )
        )
        lines.append(
            f"|{p['case']} · {scenario}|{c['slice_index']}|{c['intent']}|{number(b.get('metrics', {}).get('dice'))}|"
            f"{number(m.get('dice'))}|{a['added']}/{a['removed']}|{m.get('fp', '—')}/{m.get('fn', '—')}|{harm}|"
            f"{r['adjacency_changed_pixels']}/{r['task_rules_changed_pixels']}|"
        )
    lines += [
        "",
        "传统初稿与全监督初稿同框对比时仅在共同 ROI 内计分。全卷监督能力和独立全卷 Dice 另见方法验收。初稿覆盖仅为单框时，框外未运行像素不参加评分，整器官 HD95 留空。完整覆盖的 OASIS 切片另在 JSON 中记录对称 HD95（毫米）。"
        "脑部两片均来自同一受试者和历史冻结输出。其 Testseg 仅作本地技术一致性比较，训练重叠和参考独立性未核实。"
        "OASIS 技术留出按受试者编号排序，排除开发组 0067 后取前三人，每人取首份扫描，固定冠状片 95 及相同框。MSD 使用公开扫描编号，部分任务缺少跨影像受试者映射。人工操作时间未测。",
        "",
        "## 非脑逐区回执",
        "",
        "按固定规则取模拟专家框 reshape 的首个可操作区域。能量差为单独接受此区域相对初稿的代价变化。",
        "",
        "|病例|区域与半开坐标|增/删|外观/边缘/改动/先验|边界位移 mm|先验开关改变|证据与来源|",
        "|---|---|---:|---|---:|---|---|",
    ]
    for r in real:
        p = r["provenance"]
        if p["draft"].get("scenario") != "expert_seeded" or r["context"]["intent"] != "reshape":
            continue
        a = r["arms"][4]
        region = next((k for k in a["regions"] if k["added_pixels"] or k["removed_pixels"]), None)
        if region:
            e = region["energy_delta"]
            terms = "/".join(str(e[k]) for k in ("appearance", "boundary", "change", "prior"))
            ids = ", ".join(region["evidence_ids"] + region["source_ids"])
            lines.append(
                f"|{p['case']}|{region['region_id']} {region['bbox']}|{region['added_pixels']}/{region['removed_pixels']}|{terms}|"
                f"{region['boundary_shift_mm']}|{'是' if region['with_without_prior_changed'] else '否'}|{ids}|"
            )
    lines += [
        "",
        "## 视觉核验与对照",
        "",
        f"真实病例均使用本地模式。合成修边例的视觉条件按先验关闭、开启各执行一次，本次请求 {len(vision)} 次，"
        f"通过随机影像码及逐区证据核验 {sum(a['run_mode'] == 'vision' for a in vision)} 次。视觉只审核固定的本地候选。",
        "",
    ]
    for a in vision:
        rec = a["receipts"][-1]
        decisions = ", ".join(
            r["region_id"] + " " + r["vision_review"]["verdict"]
            for r in a["regions"]
            if "vision_review" in r
        )
        lines.append(
            f"- {a['arm']}，模型 {rec.get('model', '—')}，{len(rec.get('views', []))} 张已核验视图，逐区结果 {decisions or rec['status']}。"
        )
    lines += [
        "",
        "## 复现",
        "",
        "在已集成分割方法和复核模块的仓库根目录运行。`ASSETS` 包含校验过的原图、初稿 NPY 及运行回执，`DATA` 指向历史数据独立副本。"
        "三个模拟框来自专用选框进程，先选择指定类别面积最大的轴位切片（并列取首片），再将外接框各边扩张 20%。心、肺使用类别 1，腹部 CT 使用左肾类别 3。"
        "初稿进程只读取框和原图，使用框中心及四角默认种子。复核冻结全部结果后，评分阶段才读取清单内已校验的参考。",
        "",
        "```powershell",
        '$fixture = "backend/tests/fixtures/review_agent"',
        '$common = @("--assets", $env:ASSETS, "--legacy-data", $env:DATA)',
        'python scripts/evaluate_review_ablation.py @common --references "$fixture/scoring_references.json" --export-expert-boxes expert-boxes.json',
        "python scripts/evaluate_review_ablation.py @common --build-expert-drafts expert-boxes.json",
        "python scripts/evaluate_review_ablation.py @common --build-holdout-drafts",
        '$env:ZSYY_VISION_MODEL = "qwen3-vl-plus"',
        'python scripts/evaluate_review_ablation.py @common --references "$fixture/scoring_references.json" --synthetic-vision --output ablation.json --report ablation.md',
        "```",
        "",
        "完整 JSON 保留每个条件的初稿/结果摘要、逐区域能量、来源 ID、开关差异和视觉服务回执。独立参考清单记录来源、语义与 SHA-256。",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--legacy-data", type=Path, required=True)
    parser.add_argument(
        "--manifest", type=Path, default=PROJECT_ROOT / "backend/tests/fixtures/review_agent/ablation_manifest.json"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path, help="Write a compact Markdown summary and region evidence.")
    parser.add_argument("--synthetic-vision", action="store_true")
    parser.add_argument(
        "--references",
        type=Path,
        help="Optional pinned reference registry. Read only by the scoring phase.",
    )
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument(
        "--build-holdout-drafts",
        action="store_true",
        help="Generate target-only baselines for the fixed technical holdout prompts.",
    )
    phases.add_argument(
        "--export-expert-boxes", type=Path, help="Run only the simulated box-selection phase."
    )
    phases.add_argument(
        "--build-expert-drafts", type=Path, help="Run only target-only baseline inference from a box JSON."
    )
    args = parser.parse_args()
    items = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.export_expert_boxes:
        if not args.references:
            parser.error("--references required for simulated expert boxes")
        refs = json.loads(args.references.read_text(encoding="utf-8"))
        args.export_expert_boxes.write_text(
            json.dumps(expert_prompts(refs, args.assets), indent=2), encoding="utf-8"
        )
        return
    if args.build_expert_drafts:
        prepare_drafts(
            json.loads(args.build_expert_drafts.read_text(encoding="utf-8")),
            items,
            args.assets,
            args.legacy_data,
            "expert_seeded",
        )
        return
    if args.build_holdout_drafts:
        prompts = {r["case"]: r["review_prompt"] for r in items if r["split"] == "subject_holdout"}
        prepare_drafts(prompts, items, args.assets, args.legacy_data, "fixed_holdout")
        return
    if not args.output:
        parser.error("--output is required for paired replay")
    groups = {}
    for case in items:
        if groups.setdefault(case["group"], case["split"]) != case["split"]:
            raise ValueError("同一受试者分配到多个数据划分")
    out = {
        "selection": "accept all actionable local regions, including uncertain regions; no clinician selection",
        "rows": list(phantom(args.synthetic_vision)),
        "skipped": [],
    }
    for item in items:
        try:
            out["rows"].extend(list(load_case(item, args.assets, args.legacy_data)))
        except FileNotFoundError:
            out["skipped"].append({"case": item["case"], "reason": "缺少已登记影像或有限覆盖初稿。"})
    refs = json.loads(args.references.read_text(encoding="utf-8")) if args.references else {}
    score_frozen(out["rows"], refs, args.assets, args.legacy_data)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(markdown_report(out), encoding="utf-8")
    print(f"{len(out['rows'])} paired intent/slice rows; {len(out['skipped'])} skipped volumes")


if __name__ == "__main__":
    main()
