"""Paired OASIS one-click correction on the platform's single-atlas Bi-JROS draft.

Run prepare, multiverseg, nninteractive, then report (see the generated protocol).
Target Testseg is available only to the click simulator and the evaluator.
"""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
from scipy import ndimage
from nninteractive_click import NNInteractive, local_change


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/derived/oasis_local"
MULTI = ROOT / ".run/multiverseg-eval"
NN = ROOT / ".run/nninteractive-eval/weights/nnInteractive_v1.0"
SLICES = (73, 97, 121)
LABEL = 22
RADIUS = 12


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), "utf-8")


def read(path):
    return json.loads(path.read_text("utf-8"))


def frame(volume, index):
    return np.ascontiguousarray(volume[:, index, :].T[::-1, ::-1])


def array(case, key):
    with np.load(DATA / "cases" / (case + ".npz"), allow_pickle=False) as data:
        return data[key]


def deepest(include, exclude):
    distances = [ndimage.distance_transform_edt(m) for m in (include, exclude)]
    polarity = int(distances[1].max() > distances[0].max())
    distance = distances[polarity]
    y, x = np.unravel_index(distance.argmax(), distance.shape)
    if distance[y, x] > 0:
        return {"x": int(x), "y": int(y), "add": polarity == 0}
    return None


def prepare(work):
    from bi_jros_worker import load_model, transfer_atlas

    manifest = read(DATA / "source_manifest.json")
    support, = [r["case_id"] for r in manifest if r["split"] == "reference"]
    subjects = {}
    for record in sorted(manifest, key=lambda r: r["case_id"]):
        if record["split"] == "eval":
            subjects.setdefault(record["subject_id"], record["case_id"])
    reference, labels = array(support, "image"), array(support, "label")
    model, model_info = load_model(ROOT / ".run/Bi-JROS", ROOT / ".run/bi-jros-encoder-95.ckpt")
    cases = []
    for subject, case in subjects.items():
        image = array(case, "image")
        draft, _ = transfer_atlas(model, reference, labels, image, "cuda")
        np.save(work / (case + ".npy"), draft, allow_pickle=False)
        pending = []
        for number in SLICES:
            i = number - 1
            current, previous, following = [frame(draft, j) for j in (i, i-1, i+1)]
            atlas = frame(labels, i) == LABEL
            # All scans are on the same OASIS grid. Treat the unwarped atlas as a weak vote.
            add_votes = (previous == LABEL) & (following == LABEL) & atlas & (current == 0)
            del_votes = (previous != LABEL) & (following != LABEL) & ~atlas & (current == LABEL)
            pending.append({"slice": number, "auto": deepest(add_votes, del_votes)})
        truth = array(case, "label")
        for item in pending:
            index = item["slice"] - 1
            base, gt = frame(draft, index), frame(truth, index) == LABEL
            item["simulated"] = deepest(gt & (base == 0), ~gt & (base == LABEL))
        cases.append({"subject": subject, "id": case, "items": pending})
        print(case, flush=True)
    dump(work / "prompts.json", {"reference": support, "checkpoint": model_info["checkpoint_sha256"], "cases": cases})


def disk(shape, click, radius):
    y, x = np.ogrid[:shape[0], :shape[1]]
    return (y - click["y"])**2 + (x - click["x"])**2 <= radius**2


class MultiverSeg:
    def __init__(self, reference):
        from multiverseg_click import load_model
        self.model = load_model(MULTI)
        self.reference = array(reference, "image")
        self.labels = array(reference, "label")

    def set_case(self, image, draft):
        self.image, self.draft = image, draft

    def predict(self, i, click):
        from multiverseg_click import predict
        return predict(self.model, frame(self.image, i), frame(self.draft, i) == LABEL,
                       frame(self.reference, i), frame(self.labels, i) == LABEL, click, window=None, prior=.99)


def measure(mask, base, gt):
    dice = lambda m: 2 * int(np.sum(m & gt)) / int(m.sum() + gt.sum())
    changed = mask ^ base
    return {"dice_before": dice(base), "dice_after": dice(mask), "delta": dice(mask)-dice(base),
            "corrected_pixels": int((changed & (mask == gt)).sum()),
            "spoiled_pixels": int((changed & (mask != gt)).sum())}


def prepare_add(work):
    protocol = read(work / "prompts.json")
    for case in protocol["cases"]:
        draft = np.load(work / (case["id"] + ".npy"), allow_pickle=False)
        truth = array(case["id"], "label")
        for item in case["items"]:
            i = item["slice"]-1
            editable_miss = (frame(draft, i) == 0) & (frame(truth, i) == LABEL)
            item["simulated_add"] = deepest(editable_miss, np.zeros_like(editable_miss))
    dump(work / "prompts.json", protocol)


def evaluate(work, engine, extra_add):
    protocol = read(work / "prompts.json")
    runner = {"multiverseg": MultiverSeg, "nninteractive": NNInteractive}.get(engine)
    model = runner(NN if engine == "nninteractive" else protocol["reference"]) if runner else None
    rows = []
    for case in protocol["cases"]:
        draft = np.load(work / (case["id"] + ".npy"), allow_pickle=False)
        if model:
            model.set_case(array(case["id"], "image"), draft == LABEL if engine == "nninteractive" else draft)
        predictions = []
        for item in case["items"]:
            i = item["slice"]-1
            labels = frame(draft, i)
            base = labels == LABEL
            for regime in (("simulated_add",) if extra_add else ("auto", "simulated")):
                click = item[regime]
                mask = base
                started = perf_counter()
                if click and model:
                    mask = local_change(model.predict(i, click), labels, LABEL, click, RADIUS)
                elif click:
                    dab = disk(base.shape, click, 1.5)
                    mask = (base | ((labels == 0) & dab)) if click["add"] else (base & ~dab)
                assert not np.any((mask ^ base) & (labels != 0) & ~base)
                predictions.append((item["slice"], regime, click, base, mask, perf_counter()-started))
        truth = array(case["id"], "label")
        for number, regime, click, base, mask, elapsed in predictions:
            rows.append({"id": case["id"], "subject": case["subject"], "slice": number, "mode": regime,
                         "click": click, "seconds": elapsed, **measure(mask, base, frame(truth, number-1) == LABEL)})
        print(engine, case["id"], flush=True)
        dump(work / (engine+("-add" if extra_add else "")+".json"), rows)


ENGINES = ("brush", "multiverseg", "nninteractive")


def report(work, out):
    protocol = read(work / "prompts.json")
    tables = {name: read(work / (name+".json")) + read(work / (name+"-add.json")) for name in ENGINES}
    for rows in tables.values():
        assert len(rows) == len(protocol["cases"]) * len(SLICES) * 3
    for triple in zip(*tables.values()):
        for key in ("id", "slice", "mode", "click", "dice_before"):
            assert triple[0][key] == triple[1][key] == triple[2][key]
    # Exploratory routing selected after observing these data; requires external validation.
    tables["routed"] = [m if m["click"] and m["click"]["add"] else n
                         for m, n in zip(tables["multiverseg"], tables["nninteractive"])]
    summary = {}
    for mode in ("simulated", "simulated_add", "balanced", "auto"):
        for group in ("all", "other_subjects", "demo97"):
            stats = {}
            for name, rows in tables.items():
                selected = [r for r in rows if (r["mode"] == mode or mode == "balanced" and r["mode"] in ("simulated","simulated_add")) and
                            (group == "all" or (group == "other_subjects" and r["subject"] != "0067") or
                             (group == "demo97" and r["subject"] == "0067" and r["slice"] == 97))]
                deltas = np.array([r["delta"] for r in selected])
                stats[name] = {"n": len(selected), "before": np.mean([r["dice_before"] for r in selected]),
                    "after": np.mean([r["dice_after"] for r in selected]), "avg_delta": np.mean(deltas),
                    "median_delta": np.median(deltas), "up": int((deltas > 0).sum()),
                    "down": int((deltas < 0).sum()), "unchanged": int((deltas == 0).sum())}
            summary[mode+"/"+group] = stats
    out.mkdir(parents=True, exist_ok=True)
    dump(out / "paired-results.json", {"protocol": protocol, "summary": summary, "rows": tables,
         "slice_numbers": SLICES, "label": LABEL, "radius": RADIUS,
         "models": {"nninteractive": "nnInteractive v1.0, package 1.1.3, nnunetv2 2.6.2, full 3-D draft as initial segmentation",
                    "multiverseg": "MultiverSeg v1 nf256 res128, same-index reference image and mask, draft at +/-logit(.99), single point"},
         "scope": "Native whole-slice Dice for class 22; sign-consistent, 8-connected change containing the click within a 12-pixel disk. Other classes locked. Brush diameter 3. Each prompt restarts from the same baseline. Fixed reference oasis_atlas and first scan per subject prefix. auto: strongest local disagreement with both neighbors and same-grid support, no target labels. simulated: deepest editable error (all negative in this cohort). simulated_add: supplementary deepest editable missed foreground per slice. balanced: both simulated scenarios, equally weighted. Testseg supplies only the simulated clicks and evaluation. Routed combines add=MultiverSeg and remove=nnInteractive retrospectively on the same cohort. Testseg provenance, atlas identity and pretrained model exposure unverified."})
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "prepare-add", *ENGINES, "report"))
    parser.add_argument("--extra-add", action="store_true", help="Evaluate one additional simulated missed-region click per slice")
    parser.add_argument("--work", type=Path, default=ROOT / ".run/paired-assistant-oasis")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    if args.phase == "prepare":
        prepare(args.work)
    elif args.phase == "prepare-add":
        prepare_add(args.work)
    elif args.phase == "report":
        report(args.work, args.out or args.work)
    else:
        evaluate(args.work, args.phase, args.extra_add)
