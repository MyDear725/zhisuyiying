"""Replay both MultiverSeg adapters with fixed Bi-JROS drafts and the same two expert clicks."""
import argparse
import json
from pathlib import Path

import numpy as np

from benchmark_correction_assistants import LABEL, MULTI, ROOT, array, frame, measure
from multiverseg_click import load_model, predict
from nninteractive_click import local_change


def replay(model, image, labels, support, support_mask, clicks, legacy):
    base = labels == LABEL
    working = labels.copy()
    staged = {}
    params = {"window": None, "prior": .99} if legacy else {}
    for stage, click in zip(("remove", "then_add"), clicks):
        # The second forward uses the accepted result of the first. Other labels stay locked.
        proposal = predict(model, image, working == LABEL, support, support_mask, click, **params)
        refined = local_change(proposal, working, LABEL, click)
        protected = (labels != 0) & ~base
        assert not np.any(refined & protected)
        working[working == LABEL] = 0
        working[refined] = LABEL
        staged[stage] = refined
    return staged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / ".run/paired-assistant-oasis")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    protocol = json.loads((args.inputs / "prompts.json").read_bytes())
    model = load_model(MULTI)
    support, mask = (array(protocol["reference"], key) for key in ("image", "label"))
    results = []
    for record in protocol["cases"]:
        case = record["id"]
        target = array(case, "image")
        draft = np.load(args.inputs / (case + ".npy"), allow_pickle=False)
        predictions = []
        for item in record["items"]:
            i = item["slice"] - 1
            clicks = [item["simulated"], item["simulated_add"]]
            if not clicks[0] or clicks[0]["add"] or not clicks[1] or not clicks[1]["add"]:
                raise ValueError(f"Expected one signed click in each direction for {case}, slice {i+1}")
            labels = frame(draft, i)
            for name in ("previous", "updated"):
                staged = replay(model, frame(target, i), labels, frame(support, i),
                                frame(mask, i) == LABEL, clicks, legacy=name == "previous")
                predictions.append((i, clicks, labels == LABEL, name, staged))
        # Only the simulated expert chose points using Testseg; inference sees only the coordinates and signs.
        truth = array(case, "label")
        for i, clicks, base, name, staged in predictions:
            gt = frame(truth, i) == LABEL
            results.append({"subject": record["subject"], "case": case, "slice": i+1, "version": name,
                            "clicks": clicks, "before_to_first": measure(staged["remove"], base, gt),
                            "first_to_second": measure(staged["then_add"], staged["remove"], gt),
                            "before_to_second": measure(staged["then_add"], base, gt)})
    report = {"support": protocol["reference"], "class": LABEL, "bi_jros_sha256": protocol["checkpoint"],
              "protocol": "Same 1-atlas draft, same native-grid slice and two signed coordinates in both arms. One remove click saved, then one add click on the updated draft. Other classes locked; same 12-pixel change radius. Dice is for the whole slice/label. The development subject 0067 was used to select the new configuration. Other 12 subjects are from the same OASIS archive used in earlier evaluations; not an external clinical validation.",
              "settings": {"previous": "whole slice 128x128, mask prior 0.99",
                           "updated": "native 128x128 common-grid window around click; whole slice fallback if reference crop has no target; mask prior 0.8"},
              "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), "utf-8")


if __name__ == "__main__":
    main()
