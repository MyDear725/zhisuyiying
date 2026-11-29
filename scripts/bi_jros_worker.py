"""Bi-JROS segmentation branch, using external upstream code and strict weights.

Input is an image-only .npy. Target labels never cross the inference boundary.
The original infer.py's target logits equal Seg_Decoder(fea_extractor(target));
registration and the source branch do not feed these logits.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.ndimage import zoom
import torch

RAW_LABELS = [0, 1, 11, 22, 33, 44, 46, 47, 48, 49, 50, 51, 52, 55]


def load_model(source, checkpoint, device="cuda"):
    source = Path(source).resolve()
    sys.path.insert(0, str(source))
    from models import Architecture
    model = Architecture(inshape=(128, 128, 128), n_channels=1, n_classes=14)
    weights = torch.load(checkpoint, map_location="cpu", weights_only=True)
    model.load_state_dict(weights, strict=True)
    model.to(device).eval()
    provenance = {
        "method": "bi_jros_seg_decoder_v1", "checkpoint_sha256": hashlib.sha256(Path(checkpoint).read_bytes()).hexdigest(),
        "source_sha256": {name: hashlib.sha256((source / name).read_bytes()).hexdigest() for name in ("models.py", "layers.py")},
        "device": device, "precision": "float32", "label_values": RAW_LABELS,
        "branch": "Seg_Decoder(fea_extractor(target)); registration not executed",
        "preprocessing": "upstream_minmax_scipy_zoom_order1_128cube; native_labels_zoom_order0",
        "checkpoint_release": "author Step1 release; downstream training provenance not verified",
    }
    return model, provenance


def predict_volume(model, image, device="cuda"):
    if image.shape != (160, 192, 224) or not np.isfinite(image).all():
        raise ValueError("This validated adapter requires a finite 160x192x224 OASIS volume")
    low, high = float(image.min()), float(image.max())
    if high <= low:
        raise ValueError("Constant intensity volume cannot be normalized")
    normalized = (image.astype(np.float32) - low) / (high - low)
    cube = zoom(normalized, tuple(128 / n for n in image.shape), order=1)
    tensor = torch.from_numpy(np.ascontiguousarray(cube))[None, None].to(device)
    start = time.perf_counter()
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    with torch.inference_mode():
        logits = model.Seg_Decoder(model.fea_extractor(tensor))
        if not torch.isfinite(logits).all():
            raise ValueError("Model returned nonfinite logits")
        labels128 = logits.argmax(dim=1)[0].cpu().numpy().astype(np.uint8)
    labels = zoom(labels128, tuple(n / 128 for n in image.shape), order=0)
    raw = np.asarray(RAW_LABELS, dtype=np.uint8)[labels]
    return raw, labels128, {"elapsed_s": round(time.perf_counter() - start, 3),
                           "peak_cuda_mb": round(torch.cuda.max_memory_allocated() / 1024**2, 1) if device == "cuda" else None,
                           "predicted_label_values": np.unique(raw).tolist()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "checkpoint", "input", "output"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, metadata = load_model(args.source, args.checkpoint, device)
    raw, _, timing = predict_volume(model, np.load(args.input, allow_pickle=False), device)
    np.save(args.output, raw, allow_pickle=False)
    print(json.dumps(metadata | timing))


if __name__ == "__main__":
    main()
