"""Replay a saved correction box and score the model and attainable ROI Dice on one slice."""
import argparse
import base64
import html
import io
import json
from pathlib import Path

import numpy as np

from benchmark_correction_assistants import LABEL, MULTI, ROOT, array, frame, measure
from multiverseg_click import box_correction, load_model, predict


def write_visual(path, image, base, corrected, gt, roi, report):
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = report["integer_box_xyxy_exclusive"]
    lo, hi = np.percentile(image[image > image.min()], [1, 99])
    gray = (np.clip((image - lo) / max(float(hi-lo), 1e-6), 0, 1) * 255).astype("uint8")
    def picture(mask, zoom):
        rgb = np.repeat(gray[:, :, None], 3, axis=2)
        if mask is not None:
            rgb[roi & gt & ~mask] = [255, 173, 51]
            rgb[roi & ~gt & mask] = [32, 193, 229]
        im = Image.fromarray(rgb)
        if zoom:
            im = im.crop((x0, y0, x1, y1))
        else:
            ImageDraw.Draw(im).rectangle((x0-1, y0-1, x1, y1), outline="#ffec85")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    actual = report["results"]["reshape"]["model"]
    best = report["results"]["reshape"]["best_with_same_permissions"]
    local = report["box_only_model_dice"]
    rows = "".join(f'<tr><td>{title}</td><td>{data["dice_after"]:.6f}</td><td>{data["delta"]:+.6f}</td></tr>'
                   for title, data in [("模型重画边界", actual), ("框内按 GT 改对所有可编辑像素", best),
                                       ("框内按 GT 同时改其他标签", report["box_oracle_allow_relabel"])])
    broader = ""
    if "full_slice_comparison" in report:
        summary = report["full_slice_comparison"]
        wide = summary["case"]
        broader = f"""<h2>把提示框扩大到整片</h2><p>从同一初稿重新开始，允许模型在整张切片修改标签 {report['label']}。本例 Dice 升至 <b>{wide['dice_after']:.6f}（{wide['delta']:+.6f}）</b>，纠正 {wide['corrected_pixels']:,} 个像素，同时改错 {wide['spoiled_pixels']:,} 个。</p>
<p>在同一 OASIS 档案的 {summary['subjects']} 位受试者上各取同一片序，整片预览的平均 Dice 变化为 {summary['mean_delta']:+.6f}，其中 {summary['improved_subjects']} 例上升。每种框独立使用原始初稿。</p>"""
    path.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>第 {report['slice']} 片粗框纠错对照</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f7f7f4;color:#182b31;font:17px/1.65 system-ui,sans-serif}}main{{max-width:1000px;margin:auto;padding:28px 20px}}
h1,h2{{line-height:1.25}}.figures{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px}}figure{{margin:0}}img{{width:100%;height:230px;object-fit:contain;background:#101619;image-rendering:pixelated}}figcaption{{font-weight:650}}table{{width:100%;border-collapse:collapse}}th,td{{padding:8px;text-align:left;border-bottom:1px solid #cbd5d6}}td+td{{font-variant-numeric:tabular-nums}}@media(max-width:650px){{.figures{{grid-template-columns:1fr}}}}</style>
<main><h1>一次粗框能改好多少？</h1><p>{html.escape(report['case'])} · 冠状面第 {report['slice']} 片 · 标签 {report['label']} · 单参考病例 Bi-JROS 初稿</p>
<div class="figures"><figure><img src="{picture(None,False)}" alt="切片和粗框位置"><figcaption>粗框在整片的位置</figcaption></figure>
<figure><img src="{picture(base,True)}" alt="初稿与参考标签的分歧"><figcaption>框内放大 · 修改前</figcaption></figure>
<figure><img src="{picture(corrected,True)}" alt="模型纠错后的剩余分歧"><figcaption>同一范围 · 修改后</figcaption></figure></div>
<p>橙色是相对 Testseg 漏标的像素，青色是多标的像素。两张放大图范围相同，彩色越少表示与该参考越接近。</p>
<h2>同一个框，两种尺度</h2><p>只看框内，Dice 从 <b>{local['dice_before']:.4f}</b> 到 <b>{local['dice_after']:.4f}</b>。看整张切片，Dice 从 <b>{actual['dice_before']:.6f}</b> 到 <b>{actual['dice_after']:.6f}</b>。这次实际改对 {actual['corrected_pixels']} 个像素，另有 {actual['spoiled_pixels']} 个原本正确的像素被改错。</p>
<h2>如果知道框内每个像素的答案</h2><table><thead><tr><th>同一初稿、同一粗框</th><th>整片 Dice</th><th>变化</th></tr></thead><tbody>{rows}</tbody></table>
<p>整片有 {report['fp_slice']+report['fn_slice']:,} 个分歧像素。框内有 {report['fn_in_box']} 个漏标、{report['fp_in_box']} 个多标，其中 {report['fn_in_box_locked_by_another_label']} 个漏标像素已被其他类别占用。</p>
{broader}<p>模型接收参考病例 MRI 及其标签、当前 MRI、当前初稿和矩形坐标。对同一模型分别运行有框和无框推理，只采纳两次一致且在可编辑范围内的建议。目标病例的 Testseg 在输出生成后用于计分和计算上限。复测范围限于 OASIS 的这一类别和片序。</p></main></html>""", encoding="utf-8")


def compare_box_sizes(model, work, protocol, support, support_mask, index, saved_box):
    records = []
    for row in protocol["cases"]:
        case = row["id"]
        labels = frame(np.load(work / (case + ".npy"), mmap_mode="r"), index)
        image = frame(array(case, "image"), index)
        height, width = labels.shape
        boxes = {"same_local_box": saved_box, "full_slice_box": (0, 0, width, height)}
        predictions = {name: box_correction(model, image, labels, LABEL, support, support_mask, bbox, "reshape")
                       for name, bbox in boxes.items()}
        gt = frame(array(case, "label"), index) == LABEL
        records.append({"case": case, "subject": row["subject"], "slice": index+1,
                        **{k: measure(mask, labels == LABEL, gt) for k, mask in predictions.items()}})
    return {"reference": protocol["reference"], "label": LABEL, "development_subject": "0067",
            "protocol": "One fixed local rectangle versus one full-image rectangle per subject, same slice index. "
                        "Both runs start from the same original draft and use the same class locks. "
                        "No target labels or GT-selected boxes at inference.", "results": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved-boxes", type=Path, required=True)
    parser.add_argument("--case", default="oasis_0067_MR2_1")
    parser.add_argument("--slice", type=int, default=97)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    parser.add_argument("--compare-box-sizes", type=Path)
    args = parser.parse_args()
    work = ROOT / ".run/paired-assistant-oasis"
    protocol = json.loads((work / "prompts.json").read_bytes())
    reference_id = protocol["reference"]
    coords = json.loads(args.saved_boxes.read_bytes())["boxes"][0]
    box = tuple(map(int, np.ceil(coords)))
    x0, y0, x1, y1 = box
    i = args.slice - 1
    labels = frame(np.load(work / (args.case + ".npy"), mmap_mode="r"), i)
    base = labels == LABEL
    roi = np.zeros_like(base)
    roi[y0:y1, x0:x1] = True
    allowed = base | (labels == 0)
    image = frame(array(args.case, "image"), i)
    model = load_model(MULTI)
    support, support_mask = frame(array(reference_id, "image"), i), frame(array(reference_id, "label"), i) == LABEL
    proposal = predict(model, image, base, support, support_mask, box=box)
    assert np.array_equal(base[~roi], proposal[~roi])
    def project(candidate, operation):
        if operation == "add":
            return base | (candidate & allowed & roi)
        if operation == "remove":
            return base & (candidate | ~roi)
        return np.where(roi & allowed, candidate, base)

    modes = ("add", "remove", "reshape")
    predictions = {m: project(proposal, m) for m in modes}
    gt = frame(array(args.case, "label"), i) == LABEL
    report = {"case": args.case, "slice": args.slice, "label": LABEL, "reference_case": reference_id,
              "box_xyxy": coords, "integer_box_xyxy_exclusive": box,
              "pixels_in_box": int(roi.sum()), "target_gt_pixels": int(gt.sum()),
              "fp_slice": int((base & ~gt).sum()), "fn_slice": int((~base & gt).sum()),
              "fp_in_box": int((roi & base & ~gt).sum()), "fn_in_box": int((roi & ~base & gt).sum()),
              "fn_in_box_locked_by_another_label": int((roi & gt & ~allowed).sum()),
              "box_only_model_dice": measure(predictions["reshape"][roi], base[roi], gt[roi]),
              "results": {m: {"model": measure(predictions[m], base, gt),
                              "best_with_same_permissions": measure(project(gt, m), base, gt)} for m in modes},
              "box_oracle_allow_relabel": measure(np.where(roi, gt, base), base, gt),
              "entire_slice_oracle_allow_relabel": measure(gt, base, gt)}
    if args.compare_box_sizes:
        comparison = compare_box_sizes(model, work, protocol, support, support_mask, i, box)
        args.compare_box_sizes.write_text(json.dumps(comparison, indent=2, allow_nan=False), "utf-8")
        records = comparison["results"]
        full = next((r["full_slice_box"] for r in records if r["case"] == args.case), None)
        if full:
            deltas = [r["full_slice_box"]["delta"] for r in records]
            report["full_slice_comparison"] = {"case": full, "subjects": len(records), "improved_subjects": sum(d>0 for d in deltas),
                                              "mean_delta": float(np.mean(deltas))}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), "utf-8")
    if args.html:
        write_visual(args.html, image, base, predictions["reshape"], gt, roi, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
