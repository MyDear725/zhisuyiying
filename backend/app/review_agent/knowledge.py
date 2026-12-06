"""Task publications establish label scope. Project heuristics are identified separately."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi


@lru_cache(maxsize=1)
def catalog():
    path = Path(__file__).resolve().parents[3] / "config" / "review_knowledge" / "rules.json"
    return json.loads(path.read_text(encoding="utf-8"))


def retrieve(context, knowledge):
    task = context["task_id"]
    items = catalog() if knowledge is None else knowledge
    modality = str(context.get("modality") or "").upper().replace("MRI","MR")
    # A task registered for exactly one modality can supply the missing modality.
    if not modality:
        candidates = {m for item in items if task in item["tasks"] for m in item["modalities"]}
        if len(candidates) == 1:
            modality = candidates.pop().replace("MRI","MR")
        elif task.startswith("amos_ct"):
            modality = "CT"
        elif task.startswith("amos_mri"):
            modality = "MR"
    version = str(context.get("protocol_version") or "v2")
    def matches(item):
        if item["kind"] == "method":
            return True
        return (context.get("knowledge_enabled", True) and
                task in item["tasks"] and version in item["protocol_versions"] and
                modality in [m.replace("MRI","MR") for m in item["modalities"]] and
                (not task.startswith("amos_ct") or modality == "CT") and
                (not task.startswith("amos_mri") or modality == "MR") and
                context["label_value"] in item["labels"] and context["intent"] in item["intents"])
    return [item for item in items if matches(item)]


def build_priors(context, entries, neighbors, images, crop, shape, spacing):
    fg_cost = np.zeros(shape,dtype=float)
    bg_cost = np.zeros(shape,dtype=float)
    fields = {}
    reports = []
    target = (_target_at_crop(context, images, crop))
    rules = {i['source_id'] for i in entries} if context.get('task_rules_enabled', True) else set()
    if 'msd-heart' in rules and context['intent'] in ('add', 'reshape'):
        if target.any():
            distance = ndi.distance_transform_edt(~target, sampling=spacing)
            penalty = 0.18 * np.clip(distance-2.0, 0, 6.0)
            fg_cost += penalty
            fields['heart_draft_distance'] = penalty > 0
        reports.append({'prior_id':'heart_draft_distance','source_id':'msd-heart',
                        'status':'available' if target.any() else 'missing_draft_target',
                        'implementation':'project_heuristic','free_distance_mm':2.,'maximum_cost':1.08})
    if neighbors:
        # Local continuity is an engineering prior using a saved segmentation.
        # Unknown coverage contributes zero weight; it never becomes a negative vote.
        fg_penalty = np.zeros(shape,dtype=float)
        bg_penalty = np.zeros(shape,dtype=float)
        counts = np.zeros(shape,dtype=float)
        for n in neighbors:
            known, adjacent_target = n["valid"][crop], n["mask"][crop]
            counts += known
            fg_penalty += known & ~adjacent_target
            bg_penalty += known & adjacent_target
        denom = np.maximum(counts,1)
        if 'msd-lung' in rules and context['intent'] in ('remove','reshape'):
            guarded = (fg_penalty > 0) & target
            fg_penalty[guarded] = 0
            if guarded.any():
                fields['lung_neighbor_absence_guard'] = guarded
            reports.append({'prior_id':'lung_neighbor_absence_guard','source_id':'msd-lung',
                            'status':'available' if guarded.any() else 'no_known_adjacent_absence',
                            'implementation':'project_heuristic','affected_pixels':int(guarded.sum())})
        fg_cost += 0.9*fg_penalty/denom
        bg_cost += 0.9*bg_penalty/denom
        if counts.any():
            fields["adjacent_saved_label"] = abs(fg_penalty - bg_penalty) > 0
    if 'amos-kidney-sides' in rules:
        trusted = (context.get("verified_bilateral_localization") is True
                   and context.get("orientation_verified") is True)
        if trusted and "trusted_target_mask" in images and "trusted_contralateral_mask" in images:
            own = np.asarray(images["trusted_target_mask"],bool)
            other = np.asarray(images["trusted_contralateral_mask"],bool)
            if own.shape != images["image"].shape or other.shape != own.shape:
                raise ValueError("双侧定位掩膜网格不一致")
            if own.any() and other.any() and not np.any(own & other):
                ds = ndi.distance_transform_edt(~own,sampling=spacing)[crop]
                dc = ndi.distance_transform_edt(~other,sampling=spacing)[crop]
                penalty = np.clip((ds-dc)/8.0,0,1)
                fg_cost += 1.8*penalty
                fields["amos-kidney-sides"] = penalty > 0
        reports.append({"prior_id":"amos-kidney-sides","status":
                        "available" if "amos-kidney-sides" in fields else "missing_verified_bilateral_landmarks"})
    return dict(foreground_cost=fg_cost,background_cost=bg_cost,active=bool(fields),
                enabled=context.get("use_priors",context.get("priors_enabled",True)) is not False,
                fields=fields, reports=reports)


def _target_at_crop(context, images, crop):
    if 'target_mask' in images:
        return np.asarray(images['target_mask'],dtype=bool)[crop]
    return np.asarray(images['labels'])[crop] == context['label_value']
