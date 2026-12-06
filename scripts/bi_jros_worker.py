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
        "preprocessing": "upstream_minmax_scipy_zoom_order1_128cube",
        "checkpoint_release": "author Step1 release; downstream training provenance not verified",
    }
    return model, provenance


def image_tensor(image, device):
    if image.shape != (160, 192, 224) or not np.isfinite(image).all():
        raise ValueError("This validated adapter requires a finite 160x192x224 OASIS volume")
    low, high = float(image.min()), float(image.max())
    if high <= low:
        raise ValueError("Constant intensity volume cannot be normalized")
    normalized = (image.astype(np.float32) - low) / (high - low)
    cube = zoom(normalized, tuple(128 / n for n in image.shape), order=1)
    return torch.from_numpy(np.ascontiguousarray(cube))[None, None].to(device)


def classify_native_grid(logits, shape):
    # scipy.zoom's default grid convention aligns the first and last voxel centers.
    native_logits = torch.nn.functional.interpolate(
        logits, size=tuple(shape), mode="trilinear", align_corners=True
    )
    return native_logits.argmax(dim=1)[0].to(torch.uint8).cpu().numpy()


def predict_volume(model, image, device="cuda", *, native_scores=False):
    tensor = image_tensor(image, device)
    start = time.perf_counter()
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    with torch.inference_mode():
        logits = model.Seg_Decoder(model.fea_extractor(tensor))
        if not torch.isfinite(logits).all():
            raise ValueError("Model returned nonfinite logits")
        labels128 = logits.argmax(dim=1)[0].cpu().numpy().astype(np.uint8)
        if native_scores:
            labels = classify_native_grid(logits, image.shape)
        else:
            labels = zoom(labels128, tuple(n / 128 for n in image.shape), order=0)
    raw = np.asarray(RAW_LABELS, dtype=np.uint8)[labels]
    return raw, labels128, {"elapsed_s": round(time.perf_counter() - start, 3),
                           "decoding": "trilinear_logits_then_argmax" if native_scores else "argmax_then_nearest_labels",
                           "peak_cuda_mb": round(torch.cuda.max_memory_allocated() / 1024**2, 1) if device == "cuda" else None,
                           "predicted_label_values": np.unique(raw).tolist()}


def transfer_atlas(model, reference, labels, target, device):
    """Follow upstream infer.py: estimate source-to-target registration and warp source labels."""
    if device != "cuda":
        raise ValueError("Bi-JROS 官方配准算子需要 CUDA")
    from layers import SpatialTransformer
    start = time.perf_counter()
    source_tensor = image_tensor(reference, device)
    target_tensor = image_tensor(target, device)
    small_labels = zoom(labels, tuple(128 / n for n in labels.shape), order=0)
    with torch.inference_mode():
        _, flow = model.Reg_Decoder(source_tensor, model.fea_extractor(source_tensor), model.fea_extractor(target_tensor))
        if not torch.isfinite(flow).all():
            raise ValueError("配准产生了非有限位移")
        tensor = torch.from_numpy(small_labels.astype(np.float32))[None, None].to(device)
        warped = SpatialTransformer("nearest")(tensor, flow)[0, 0].cpu().numpy()
    raw = zoom(warped, tuple(n / 128 for n in target.shape), order=0).astype(np.uint8)
    return raw, {"method": "bi_jros_atlas_warp_v1", "branch": "Reg_Decoder(support, target); nearest warp of support labels",
                 "label_values": np.unique(labels).tolist(), "predicted_label_values": np.unique(raw).tolist(),
                 "elapsed_s": round(time.perf_counter() - start, 3), "support_count": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "checkpoint", "input", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--reference")
    parser.add_argument("--reference-labels")
    parser.add_argument("--native-scores", action="store_true")
    args = parser.parse_args()
    if args.native_scores and (args.reference or args.reference_labels):
        parser.error("--native-scores applies to the direct segmentation branch only")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, metadata = load_model(args.source, args.checkpoint, device)
    image = np.load(args.input, allow_pickle=False)
    if args.reference and args.reference_labels:
        raw, timing = transfer_atlas(model, np.load(args.reference, allow_pickle=False),
                                     np.load(args.reference_labels, allow_pickle=False), image, device)
    else:
        raw, _, timing = predict_volume(model, image, device, native_scores=args.native_scores)
    np.save(args.output, raw, allow_pickle=False)
    print(json.dumps(metadata | timing))


if __name__ == "__main__":
    main()
