"""Inference with one reference slice, an existing mask, and a point or box prompt."""
import sys

import numpy as np


def load_model(source):
    import torch
    sys.path[:0] = list(map(str, (source / "pydeps", source, source / "deps/UniverSeg")))
    from multiverseg.models.network import MultiverSegNet
    model = MultiverSegNet(in_channels=[5, 2], encoder_blocks=[256]*4,
                           block_kws=dict(conv_kws=dict(norm="layer")), cross_relu=True).cuda().eval()
    weights = torch.load(source / "checkpoints/MultiverSeg_v1_nf256_res128.pt", map_location="cpu", weights_only=True)
    model.load_state_dict(weights["model"], strict=True)
    return model


def predict(model, image, base, reference, reference_mask, click=None, *, box=None, window=128, prior=.8):
    import torch
    import torch.nn.functional as F

    # Keep the clicked boundary at acquisition resolution when the support contains it.
    # Common-grid target and reference must use the same window, including at an edge.
    height, width = base.shape
    crop = np.s_[:, :]
    if (click is None) == (box is None):
        raise ValueError("Supply either a click or a box")
    if box is None:
        x, y = click["x"], click["y"]
    else:
        x0,y0,x1,y1 = box
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("Box outside the slice")
        x, y = (x0+x1)//2, (y0+y1)//2
        if window is not None:
            window = max(window, x1-x0+16, y1-y0+16)
    if window is not None:
        h, w = min(height, window), min(width, window)
        top = int(np.clip(y - h // 2, 0, height - h))
        left = int(np.clip(x - w // 2, 0, width - w))
        local = np.s_[top:top+h, left:left+w]
        if reference_mask[local].any():
            crop = local
            x, y = x - left, y - top
    seed = base[crop]

    def shrink(a, binary=False):
        t = torch.as_tensor(a.astype("float32"), device="cuda")[None, None]
        if binary:
            return F.interpolate(t, (128, 128), mode="nearest-exact")
        t = (t-t.min()) / (t.max()-t.min()).clamp(min=1.e-8)
        return F.interpolate(t, (128, 128), mode="bilinear", align_corners=False)

    with torch.inference_mode():
        inputs = torch.zeros((1, 1, 5, 128, 128), device="cuda")
        inputs[:, :, 0] = shrink(image[crop])
        # The hard Bi-JROS draft is a revisable hint, not calibrated model logits.
        inputs[:, :, 4] = torch.logit(shrink(seed, True).clamp(1-prior, prior))
        support = shrink(reference[crop])[:, None]
        support_mask = shrink(reference_mask[crop], True)[:, None]

        def infer():
            logits = model(inputs, support, support_mask)
            return (F.interpolate(logits, seed.shape, mode="bilinear", align_corners=False)[0, 0] > 0).cpu().numpy()

        result = base.copy()
        if box is None:
            x = int((x + .5) * 128 / seed.shape[1])
            y = int((y + .5) * 128 / seed.shape[0])
            inputs[0, 0, 2 if click["add"] else 3, y, x] = 1
            result[crop] = infer()
        else:
            # A correction ROI can cover both target and background. A foreground box
            # alone may pull the entire candidate toward the indicated region.
            context = infer()
            roi = np.zeros_like(base, dtype=bool)
            roi[y0:y1,x0:x1] = True
            inputs[:, :, 1] = shrink(roi[crop], True)
            prompted = infer()
            agree = roi[crop] & (prompted == context)
            np.copyto(result[crop], prompted, where=agree)
        return result


def box_correction(model, image, labels, value, reference, reference_mask, box, operation):
    base = labels == value
    proposal = predict(model, image, base, reference, reference_mask, box=box)
    result = base.copy()
    if operation in ("add", "reshape"):
        result |= proposal & (labels == 0)
    if operation in ("remove", "reshape"):
        result &= proposal
    return result


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from nninteractive_click import local_change
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "inputs", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    with np.load(args.inputs, allow_pickle=False) as data:
        labels = data["labels"]
        model = load_model(args.source)
        if "box" in data:
            result = box_correction(model, data["image"], labels, int(data["value"]), data["reference"],
                                    data["reference_mask"], tuple(map(int, data["box"])), str(data["operation"]))
        else:
            x, y, add, value = map(int, data["prompt"])
            click = dict(x=x, y=y, add=bool(add))
            proposal = predict(model, data["image"], labels == value, data["reference"], data["reference_mask"], click)
            result = local_change(proposal, labels, value, click)
        np.save(args.out, result, allow_pickle=False)
