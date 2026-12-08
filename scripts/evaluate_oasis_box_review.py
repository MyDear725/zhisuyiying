"""One-box OASIS label-22 replay. Run freeze, then evaluate (both offline)."""
import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings
from app.imaging import extract_slice
from app.store import load_image_case

LABEL = 22
SLICE = 96  # Displayed slice 97, zero-based index.
DEMO = "oasis_0067_MR2_1"
OLD_BOX = (46, 158, 64, 188)
WIDTH, HEIGHT = 18, 30


def cases():
    directory = get_settings().data_dir / "derived/oasis_local/cases"
    subjects = {}
    for path in sorted(directory.glob("oasis_[0-9]*.npz")):
        subjects.setdefault(path.stem.split("_")[1], path)
    if DEMO not in [p.stem for p in subjects.values()]:
        raise ValueError("Missing the recorded OASIS case")
    return list(subjects.values())


def triplet(volume):
    return np.stack([extract_slice(volume, "coronal", SLICE + k) for k in (-1, 0, 1)])


def freeze(folder):
    from app import bi_jros, imaging_workspace
    from app.segmentation_methods import brbs

    folders = folder / "frozen"
    folders.mkdir(parents=True, exist_ok=True)
    for path in cases():
        case = load_image_case(path.stem)
        draft, draft_meta = bi_jros.predict(case.image)
        second, second_meta = brbs.predict(case)
        if path.stem == DEMO:
            db_uri = (get_settings().data_dir / "app.db").resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(db_uri, uri=True) as conn:
                conn.row_factory = sqlite3.Row
                for vid, predicted in [(18, draft), (16, second)]:
                    saved = imaging_workspace.volume(conn, vid, 0)[0]
                    if not np.array_equal(saved, predicted):
                        raise ValueError(f"Frozen output differs from original version {vid}")
        np.savez_compressed(folders / path.name, draft=triplet(draft), second=triplet(second),
                            draft_sha=draft_meta["checkpoint_sha256"], second_sha=second_meta["checkpoint_sha256"])
        print("Frozen", path.stem, flush=True)


def roi_for(box, shape):
    x, y, u, v = box
    roi = np.zeros(shape, dtype=bool)
    roi[y:v, x:u] = True
    return roi


def expert_box(target, reference):
    """Simulated expert points inside the largest connected error and gives only a rectangle."""
    components, n = ndimage.label(target != reference, np.ones((3, 3)))
    if not n:
        raise ValueError("Cannot select an error box on an exact draft")
    index = np.argmax(np.bincount(components.ravel())[1:]) + 1
    points = np.argwhere(components == index)
    y, x = points[((points - points.mean(axis=0)) ** 2).sum(axis=1).argmin()]
    x = int(np.clip(x - WIDTH // 2, 0, target.shape[1] - WIDTH))
    y = int(np.clip(y - HEIGHT // 2, 0, target.shape[0] - HEIGHT))
    return x, y, x + WIDTH, y + HEIGHT


def window_sums(mask):
    table = np.pad(mask.astype(int), ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    return table[HEIGHT:, WIDTH:] - table[:-HEIGHT, WIDTH:] - table[HEIGHT:, :-WIDTH] + table[:-HEIGHT, :-WIDTH]


def control_box(target, reference, positive):
    """Choose the least erroneous non-overlapping boundary window; exclude empty background."""
    positives = window_sums(target)
    eligible = (positives >= 20) & (WIDTH * HEIGHT - positives >= 20)
    eligible &= window_sums(roi_for(positive, target.shape)) == 0
    if not eligible.any():
        raise ValueError("No eligible low-error control")
    cost = np.where(eligible, window_sums(target != reference), WIDTH * HEIGHT + 1)
    y, x = map(int, np.unravel_index(cost.argmin(), cost.shape))
    return x, y, x + WIDTH, y + HEIGHT


def corroborate(case, draft, second, box, disagrees):
    """Two experimental gates: neighbouring support with 2 mm tolerance, then local MR appearance."""
    x, y, u, v = box
    spacing = np.array(case.spacing2d("coronal"))
    # The evidence halo is never edited. At this resolution adjacent slices can be 1 mm apart.
    radius = np.ceil(12 / spacing).astype(int)
    extent = np.s_[:, max(0, y-radius[0]):v+radius[0], max(0, x-radius[1]):u+radius[1]]
    neighborhood = np.zeros_like(draft, dtype=bool)
    neighborhood[extent] = True
    image = triplet(case.image)
    low, high = np.percentile(image[neighborhood], [10, 90])
    intensity_scale = max((high - low) / 4, 1e-6)
    target_pixels = np.argwhere(disagrees)
    tolerant = np.zeros_like(disagrees)
    supported = tolerant.copy()
    if not len(target_pixels):
        return tolerant, supported
    query = np.column_stack((np.ones(len(target_pixels), dtype=int), target_pixels))
    def features(zyx):
        physical = zyx * np.r_[case.zooms[1], spacing] / 4.0
        gray = image[tuple(zyx.T)] / intensity_scale
        return np.column_stack((physical, gray))
    # Compare the five closest agreed examples of each label in physical and intensity space.
    # Require both source and destination to be represented locally, else abstain.
    agreement = neighborhood & (draft == second)
    source = draft[tuple(query.T)]
    destination = second[tuple(query.T)]
    distances = {}
    for label in np.union1d(source, destination):
        points = np.argwhere(agreement & (draft == label))
        if len(points) >= 5:
            distances[label] = cKDTree(features(points)).query(features(query), k=5)[0].mean(axis=1)
        else:
            distances[label] = np.full(len(query), np.inf)
    for label in np.unique(destination):
        nbr_ok = np.ones(disagrees.shape, dtype=bool)
        for layer in (second[0], second[2]):
            hit = layer == label
            if not hit.any():
                nbr_ok[:] = False
                break
            nbr_ok &= ndimage.distance_transform_edt(~hit, sampling=spacing) <= 2.0
        selected = (destination == label) & nbr_ok[tuple(target_pixels.T)]
        tolerant[tuple(target_pixels[selected].T)] = True
        for other in np.unique(source[selected]):
            apply = (selected & (source == other) & np.isfinite(distances[other])
                     & (distances[label] < distances[other]))
            supported[tuple(target_pixels[apply].T)] = True
    return tolerant, supported


def candidates(case, draft, second, box):
    """No evaluator labels or error type enter this function."""
    from app.imaging_routes import task_for, slice_context
    from app.review_agent import propose
    from evaluate_review_ablation import compose

    task = task_for("oasis_local")
    old = draft[1]
    target = old == LABEL
    roi = roi_for(box, target.shape)
    known = np.ones(target.shape, dtype=bool)
    frames = dict(image=case.image_slice("coronal", SLICE), labels=old, target_mask=target,
                  protected_mask=(old != 0) & ~target, valid_mask=known, label_coverage=known,
                  spacing=case.spacing2d("coronal"), neighbors=[
                      dict(image=case.image_slice("coronal", SLICE + off), labels=draft[off + 1],
                           target_mask=draft[off + 1] == LABEL, valid_mask=known, offset=off) for off in (-1, 1)])
    ctx = dict(case_id=case.case_id, task_id="oasis_local", task=task, modality=task["modality"],
               protocol=task["protocol"], label_value=LABEL, intent="reshape",
               plane="coronal", slice_index=SLICE, box=box, mode="local", consent=False)
    ctx["slice_context"] = slice_context(case, {"method_id":"bi_jros_direct"}, task, "coronal", SLICE, LABEL)
    reply = propose(ctx, frames)
    masks = {"draft": old}
    for arm, regions in [("current_default", [r for r in reply["regions"] if r["status"] == "suggested"]),
                         ("current_all", reply["regions"])]:
        binary = compose(target, regions)
        labels = old.copy()
        labels[target & ~binary] = 0
        labels[~target & binary] = LABEL
        masks[arm] = labels
    # Experimental box-only policy. Both neighbours must give the exact destination
    # class at this pixel, including when the proposed change crosses two foreground classes.
    alternative = second[1]
    disagrees = roi & (old != alternative) & (target | (alternative == LABEL))
    stable = disagrees & (second[0] == alternative) & (second[2] == alternative)
    tolerant, supported = corroborate(case, draft, second, box, disagrees)
    for arm, include in [("second_only", disagrees),
                         ("stable_background", stable & ((old == 0) | (alternative == 0))),
                         ("stable_all_pairs", stable), ("nearby_pairs", tolerant),
                         ("nearby_and_mri", supported)]:
        masks[arm] = np.where(include, alternative, old)
    for arm, value in masks.items():
        if not np.array_equal(value[~roi], old[~roi]):
            raise AssertionError(f"{arm} modified outside the prompt")
    return masks, dict(status=reply["status"], suggested=sum(r["status"] == "suggested" for r in reply["regions"]),
                       regions=len(reply["regions"]), sources=[c["source_id"] for c in reply["citations"]])


def score(draft, predicted, reference, box):
    roi = roi_for(box, draft.shape)
    target, result, truth = (m == LABEL for m in (draft, predicted, reference))
    add, remove = roi & ~target & result, roi & target & ~result
    def count(a):
        return int(a.sum())
    def dice(a, b):
        n = count(a) + count(b)
        return 2 * count(a & b) / n if n else None
    return dict(roi_dice=dice(result & roi, truth & roi), slice_dice=dice(result, truth),
                tp=count(roi & result & truth), fp=count(roi & result & ~truth), fn=count(roi & ~result & truth),
                add_right=count(add & truth), add_wrong=count(add & ~truth),
                remove_right=count(remove & ~truth), remove_wrong=count(remove & truth),
                multi_fixed=count(roi & (predicted == reference) & (draft != reference)),
                multi_broken=count(roi & (predicted != reference) & (draft == reference)),
                changed_still_wrong=count(roi & (draft != predicted) & (draft != reference) & (predicted != reference)),
                missed_in_other_class=count(roi & truth & (draft != LABEL) & (draft != 0)))


def evaluate(folder):
    rows, logs = [], []
    for path in cases():
        case = load_image_case(path.stem)
        with np.load(folder / "frozen" / path.name, allow_pickle=False) as frozen:
            draft, second = frozen["draft"], frozen["second"]
            hashes = {k: str(frozen[k]) for k in ("draft_sha", "second_sha")}
        # Only the simulated expert and the final scorer access the paired reference.
        with np.load(path, allow_pickle=False) as source:
            ref = extract_slice(source["label"], "coronal", SLICE)
        target = draft[1] == LABEL
        positive = OLD_BOX if path.stem == DEMO else expert_box(target, ref == LABEL)
        control = control_box(target, ref == LABEL, positive)
        for kind, box in [("error", positive), ("control", control)]:
            masks, log = candidates(case, draft, second, box)
            logs.append(dict(case=path.stem, kind=kind, box=box, **hashes, **log))
            for arm, labels in masks.items():
                rows.append(dict(case=path.stem, kind=kind, box=",".join(map(str, box)), arm=arm,
                                 **score(draft[1], labels, ref, box)))
            if path.stem == DEMO and kind == "error":
                np.savez_compressed(folder / "demo-overlays.npz", image=case.image_slice("coronal", SLICE),
                                    ref=ref, box=box, **masks)
    with (folder / "per-box.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    (folder / "receipts.json").write_text(json.dumps(logs, indent=2), encoding="utf-8")
    print(f"Scored {len(rows)} arm/box pairs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "evaluate"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    (freeze if args.stage == "freeze" else evaluate)(args.output)
