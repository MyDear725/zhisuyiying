"""Single-slice MedSAM worker. Input is image pixels + user box, NEVER target labels.

Run in an isolated PyTorch environment. Reference: bowang-lab/MedSAM (Apache-2.0).
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True)
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    args = p.parse_args()
    sys.path.insert(0, args.source)
    from segment_anything import sam_model_registry
    start = time.perf_counter()
    data = np.load(args.input, allow_pickle=False)
    image = data["image"].astype(np.float32)
    box = data["box"].astype(np.float32)
    h, w = image.shape
    device = "cuda" if torch.cuda.is_available() else "cpu"
    # Official builder performs strict state_dict loading (PyTorch >=2.6 uses weights_only by default).
    model = sam_model_registry["vit_b"](checkpoint=args.checkpoint)
    model.to(device).eval()
    # Local worker uses bilinear resizing; this preprocessing is recorded in provenance.
    lo, hi = np.percentile(image, [0.5, 99.5])
    image = np.clip((image - lo) / max(hi - lo, 1e-8), 0, 1)
    tensor = torch.from_numpy(image).to(device)[None, None].repeat(1, 3, 1, 1)
    tensor = F.interpolate(tensor, size=(1024, 1024), mode="bilinear", align_corners=False)
    box_tensor = torch.as_tensor(box / np.array([w, h, w, h]) * 1024, dtype=torch.float32, device=device)[None, None]
    with torch.inference_mode():
        embeddings = model.image_encoder(tensor)
        sparse, dense = model.prompt_encoder(points=None, boxes=box_tensor, masks=None)
        logits, _ = model.mask_decoder(image_embeddings=embeddings, image_pe=model.prompt_encoder.get_dense_pe(),
                                       sparse_prompt_embeddings=sparse, dense_prompt_embeddings=dense, multimask_output=False)
        pred = F.interpolate(logits.sigmoid(), size=(h, w), mode="bilinear", align_corners=False)[0, 0]
        mask = (pred > 0.5).cpu().numpy().astype(np.uint8)
    np.save(args.output, mask, allow_pickle=False)
    print(json.dumps({"device": device, "elapsed_s": round(time.perf_counter() - start, 2),
                      "foreground_pixels": int(mask.sum()), "preprocessing": "percentile_0.5_99.5_bilinear_1024_v1"}))


if __name__ == "__main__":
    main()
