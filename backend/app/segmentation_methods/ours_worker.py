"""Isolated Ours runtime. Only the adapt command reads an approved annotation."""
import hashlib
import json
import sys
from pathlib import Path


def main():
    command, package, *args = sys.argv[1:]
    root = Path(package)
    sys.path.insert(0, str(root))
    import nibabel as nib
    import numpy as np
    import torch
    from infer import PairModel, infer_one

    if command == "probe":
        # The inference package imports these configured Hydra targets lazily.
        from sam2.modeling.backbones.hieradet import Hiera
        from sam2.modeling.backbones.image_encoder import FpnNeck, ImageEncoder
        from sam2.modeling.position_encoding import PositionEmbeddingSine
        return
    if command not in ("predict", "adapt", "export"):
        raise ValueError("unknown worker command")
    group, original, work_name = args
    work = Path(work_name)
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    checkpoint = root / "weights" / group / "epoch_0200.pt"
    # These checkpoints include NumPy's uint32 RNG state alongside the model.
    from numpy.core.multiarray import _reconstruct
    with torch.serialization.safe_globals([(_reconstruct, "numpy.core.multiarray._reconstruct"), np.ndarray,
                                           np.dtype, type(np.dtype(np.uint32))]):
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    cfg = state["config"]
    if state["epoch"] != 200 or cfg["age_group"] != group:
        raise ValueError("checkpoint metadata mismatch")
    model = PairModel("medsam2_frozen", seed=cfg["seed"], chunk=cfg["chunk"])
    model.load_state_dict(state["model"], strict=True)
    del state
    head = model.Seg_Decoder.outc.conv
    adapter = work / "head.npz"
    if adapter.exists():
        with np.load(adapter, allow_pickle=False) as data:
            if data["group"].item() != group:
                raise ValueError("wrong age group")
            head.load_state_dict({k: torch.from_numpy(data[k]) for k in ("weight", "bias")}, strict=True)
        if not all(torch.isfinite(v).all() for v in head.parameters()):
            raise ValueError("invalid adapter")
    if command == "export":
        if not adapter.exists():
            raise ValueError("missing adapter")
        torch.save({"model": model.state_dict(), "config": {k: cfg[k] for k in ("seed", "chunk", "age_group")},
                    "adapted_from_epoch": 200, "head_sha256": hashlib.sha256(adapter.read_bytes()).hexdigest()},
                   work / "model.pt")
        return
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device).eval().requires_grad_(False)
    if command == "adapt":
        from ours_head import adapt
        adapt(model, original, work, group, device)
        return
    output = work / "prediction.nii.gz"
    record = infer_one(model, Path(original), output, device)
    result, source = nib.load(output), nib.load(original)
    for getter in ("get_qform", "get_sform"):
        left, lcode = getattr(result, getter)(coded=True)
        right, rcode = getattr(source, getter)(coded=True)
        if lcode != rcode or (rcode and not np.allclose(left, right, atol=1e-5, rtol=0)):
            raise ValueError("native header mismatch")
    receipt = {k: record[k] for k in ("native_shape", "orientation", "present_labels",
                                      "missing_foreground_labels", "foreground_voxels", "seconds")}
    if adapter.exists():
        receipt["head_sha256"] = hashlib.sha256(adapter.read_bytes()).hexdigest()
    receipt["native_prediction_sha256"] = hashlib.sha256(np.asarray(result.dataobj).tobytes()).hexdigest()
    receipt["device_name"] = torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU"
    receipt.update(checkpoint_epoch=200, device=str(device), framework="PyTorch " + str(torch.__version__),
                   model="MedSAM2 Hiera-Tiny + 3D adapter + BI-JROS segmentation decoder",
                   network_shape=[128, 128, 128], network_axis_order="RAS xyz", chunk=cfg["chunk"],
                   input_interpolation="linear", normalization="per-case min/max after full-field resampling",
                   inverse_mapping="nearest-neighbor to original native NIfTI grid; qform and sform verified",
                   postprocessing="raw argmax", native_geometry_verified=True,
                   precision="BF16 encoder/projections + FP32 adapter/decoder" if device.type == "cuda" else "FP32")
    (work / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        print(f"{type(exc).__name__} ({code})" if code else type(exc).__name__, flush=True)
        raise
