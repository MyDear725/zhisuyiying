"""Run inside the separate Ours Python environment. No optimizer state or raw images are persisted."""
import json
import time

import numpy as np
import torch
from torch.nn import functional as F

from infer import preprocess


def adapt(model, original, work, group, device):
    started = time.perf_counter()
    x, labels, _ = preprocess(original, str(work / "approved.nii.gz"))
    _, initial, _ = preprocess(original, str(work / "initial.nii.gz"))
    labels = labels.flatten().long()
    if not labels.any() or labels.min() < 0 or labels.max() > 26:
        raise ValueError("invalid training labels")
    # Preserve a representative background sample, rare classes and edited voxels.
    rng = np.random.default_rng(41)
    y = labels.numpy()

    def sample(indices, limit):
        return rng.choice(indices, min(len(indices), limit), replace=False)

    changed = np.flatnonzero(y != initial.flatten().numpy())
    selected = np.unique(np.concatenate([
        rng.choice(len(y), min(len(y), 49152), replace=False),
        sample(changed, 16384),
        *(sample(np.flatnonzero(y == k), 512) for k in range(1, 27)),
    ]))
    with torch.no_grad():
        features = model.Seg_Decoder.decoder(*model.fea_extractor(x[None].to(device)))
        vectors = features[0].flatten(1).T.index_select(0, torch.as_tensor(selected, device=device)).float()
        target = labels[selected].to(device)
        del features
    replay = None
    if (work / "replay.npz").is_file():
        with np.load(work / "replay.npz", allow_pickle=False) as data:
            replay = (torch.tensor(data["x"], device=device, dtype=torch.float32),
                      torch.tensor(data["y"], device=device, dtype=torch.long))
    head = model.Seg_Decoder.outc.conv.requires_grad_(True)
    before = [p.detach().clone() for p in head.parameters()]

    def loss(v, t):
        return F.cross_entropy(F.linear(v, head.weight.flatten(1), head.bias), t)

    def metrics():
        return loss(vectors, target).item(), loss(*replay).item() if replay else None

    start, prev = metrics()
    optimizer = torch.optim.Adam(head.parameters(), lr=0.0003)
    for _ in range(8):
        optimizer.zero_grad(set_to_none=True)
        value = loss(vectors, target)
        if replay:
            value = value + 0.5 * loss(*replay)
        value.backward()
        optimizer.step()
    # A numerical sanity check on training data, not an independent accuracy estimate.
    with torch.no_grad():
        for i in range(6):
            end, after = metrics()
            delta = max((p - old).abs().max().item() for p, old in zip(head.parameters(), before))
            if (np.isfinite([start, end, delta]).all() and end < start and delta > 0
                    and (prev is None or (np.isfinite([prev, after]).all() and after <= prev * 1.02 + 0.005))):
                break
            for p, old in zip(head.parameters(), before):
                p.lerp_(old, 0.5)
        else:
            raise FloatingPointError("no acceptable head update")
        np.savez(work / "candidate.npz", group=group, weight=head.weight.cpu().numpy(), bias=head.bias.cpu().numpy())
        keep = sample(np.arange(len(selected)), 2048)
        np.savez_compressed(work / "memory.npz", x=vectors[keep].cpu().numpy(), y=target[keep].cpu().numpy())
    receipt = dict(layer="Seg_Decoder.outc.conv", parameters=sum(p.numel() for p in head.parameters()),
                   device_name=torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU",
                   torch_threads=torch.get_num_threads(),
                   peak_alloc_mib=round(torch.cuda.max_memory_allocated(device) / 2**20) if device.type == "cuda" else None,
                   device=str(device), steps=8, learning_rate=0.0003, step_scale=0.5 ** i,
                   sampled_voxels=len(selected), changed_voxels_128=len(changed),
                   replay_voxels=len(replay[1]) if replay else 0,
                   loss_before=start, loss_after=end, replay_before=prev, replay_after=after,
                   max_weight_delta=delta, seconds=round(time.perf_counter() - started, 3))
    (work / "update.json").write_text(json.dumps(receipt, allow_nan=False), encoding="utf-8")
