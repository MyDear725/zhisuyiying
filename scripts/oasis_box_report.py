"""Render the frozen OASIS experiment as a standalone local HTML report."""
import argparse
import base64
import csv
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage


NAMES = {
    "draft": "Bi-JROS 原始初稿",
    "current_default": "现有图割 · 默认选中",
    "current_all": "现有图割 · 接受全部候选",
    "second_only": "BRBS · 框内换类",
    "stable_background": "BRBS · 邻片同位一致，仅允许背景转换",
    "stable_all_pairs": "BRBS · 邻片同位一致，允许换类",
    "nearby_pairs": "BRBS · 邻片容许 2 mm 错位",
    "nearby_and_mri": "BRBS · 邻片容许错位并核对 MRI 灰度",
}
DEMO = "oasis_0067_MR2_1"


def png(array):
    stream = io.BytesIO()
    Image.fromarray(array).save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def illustrations(snapshot):
    image = snapshot["image"]
    low, high = np.percentile(image[image > 0], [1, 99])
    gray = np.clip((image - low) * 255 / (high - low), 0, 255).astype(np.uint8)
    rgb = np.repeat(gray[:, :, None], 3, axis=2)
    x, y, u, v = map(int, snapshot["box"])
    roi = np.zeros_like(gray, bool)
    roi[y:v, x:u] = True
    extent = np.s_[max(y-8, 0):v+8, max(x-8, 0):u+8]
    def draw_box(frame):
        result = Image.fromarray(frame.copy())
        ImageDraw.Draw(result).rectangle((x-1, y-1, u, v), outline=(255, 223, 131))
        return np.asarray(result)
    def overlay(layers):
        result = rgb.copy()
        for mask, color in layers:
            selected = roi & mask
            result[selected] = (0.22 * rgb[selected] + 0.78 * np.array(color)).astype(np.uint8)
        return png(draw_box(result)[extent])
    truth = snapshot["ref"] == 22
    old = snapshot["draft"]
    green, orange, blue, purple = (50, 201, 139), (250, 112, 85), (54, 178, 245), (201, 149, 231)
    panels = {}
    for key in NAMES:
        result = snapshot[key]
        positive = result == 22
        changed = result != old
        panels[key] = dict(
            error=overlay([(positive & truth, green), (positive & ~truth, orange), (~positive & truth, blue)]),
            change=overlay([(changed & (result == snapshot["ref"]), green),
                            (changed & (old == snapshot["ref"]), orange),
                            (changed & (old != snapshot["ref"]) & (result != snapshot["ref"]), purple)]),
            outline=overlay([(positive & ~ndimage.binary_erosion(positive), blue)]))
    return dict(location=png(draw_box(rgb)), raw=overlay([]), panels=panels)


def render(folder, output):
    with (folder / "per-box.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    with np.load(folder / "demo-overlays.npz", allow_pickle=False) as snapshot:
        pictures = illustrations(snapshot)
    data = dict(rows=rows, names=NAMES, images=pictures, demo=DEMO)
    template = Path(__file__).with_name("oasis_box_report_template.html").read_text(encoding="utf-8")
    output.write_text(template.replace("/*EXPERIMENT*/null", json.dumps(data, ensure_ascii=False)), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.folder, args.output)
