"""Run a single point prompt against an existing 3-D binary seed using nnInteractive v1."""
import argparse
from pathlib import Path

import numpy as np
from scipy import ndimage


def local_change(proposal, labels, value, click, radius=12):
    base = labels == value
    change = (proposal & (labels == 0)) if click["add"] else (~proposal & base)
    y, x = np.ogrid[:labels.shape[0], :labels.shape[1]]
    nearby = (y - click["y"])**2 + (x - click["x"])**2 <= radius**2
    parts, _ = ndimage.label(change & nearby, structure=np.ones((3, 3)))
    component = parts[click["y"], click["x"]]
    return base ^ (parts == component) if component else base.copy()


class NNInteractive:
    def __init__(self, weights):
        import torch
        from nnInteractive.inference.inference_session import nnInteractiveInferenceSession
        self.session = nnInteractiveInferenceSession(device=torch.device("cuda:0"), use_torch_compile=False,
            verbose=False, torch_n_threads=4, do_autozoom=True)
        self.session.initialize_from_trained_model_folder(str(weights))

    def set_case(self, image, binary):
        import torch
        # Match SimpleITK GetArrayFromImage order (z,y,x); display is superior/right first.
        self.seed = np.ascontiguousarray(binary.T, dtype=np.uint8)
        self.buffer = torch.zeros(self.seed.shape, dtype=torch.uint8)
        self.session.set_image(np.ascontiguousarray(image.T)[None])
        self.session.set_target_buffer(self.buffer)

    def predict(self, i, click):
        self.session.add_initial_seg_interaction(self.seed.copy(), run_prediction=False)
        pos = (self.seed.shape[0]-1-click["y"], i, self.seed.shape[2]-1-click["x"])
        self.session.add_point_interaction(pos, include_interaction=click["add"])
        return self.buffer.numpy()[:, i, :][::-1, ::-1] != 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("inputs", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    with np.load(args.inputs, allow_pickle=False) as data:
        x, y, add, index, value = map(int, data["prompt"])
        click = {"x": x, "y": y, "add": bool(add)}
        model = NNInteractive(args.weights)
        model.set_case(data["image"], data["labels"] == value)
        prediction = model.predict(index, click)
        frame = data["labels"][:, index, :].T[::-1, ::-1]
        np.save(args.out, local_change(prediction, frame, value, click), allow_pickle=False)
