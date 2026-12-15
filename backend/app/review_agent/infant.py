"""Candidate-first correction for the private, exclusive infant T1 label scheme.

The image, immutable draft and adjacent predictions are the only pixel inputs.
Topological hints describe a 2-D draft, not verified anatomy.
"""
from copy import deepcopy
import json
import secrets

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi

from . import vision
from .edit_plan import decode_region, encode
from ..services import ServiceError

MAX_REGIONS = 12
CONNECT = np.ones((3, 3), bool)
TITLES = {"hole": "封闭缺口", "island": "独立小块", "cut": "局部图割", "adjacent": "双邻片边界",
          "component": "完整位于框内的独立标注", "agreed": "图割与双邻片一致"}


def _parts(mask, allowed):
    # Label before cropping: an object crossing the frame is not an island.
    labels, _ = ndi.label(mask, CONNECT)
    for number, patch in enumerate(ndi.find_objects(labels), 1):
        if patch is None:
            continue
        member = labels[patch] == number
        if not np.all(allowed[patch][member]):
            continue
        yield patch, member


def refine(out, ctx, images, age_group):
    old, image = images["target_mask"], images["image"]
    protected = images["protected_mask"]
    x, y, u, v = ctx["box"]
    roi = np.zeros_like(old)
    roi[y:v, x:u] = True
    valid = roi & images["label_coverage"] & ~protected & np.isfinite(image)
    if "valid_mask" in images:
        valid &= images["valid_mask"]
    if "locked_mask" in images:
        valid &= ~images["locked_mask"]
    intent = ctx["intent"]
    cuts = {True: np.zeros_like(old), False: np.zeros_like(old)}
    for reg in out["regions"]:
        for add, key in ((True, "add_mask"), (False, "remove_mask")):
            if reg.get(key):
                cuts[add] |= decode_region(reg, key, old.shape)
    votes = np.zeros_like(old, np.uint8)
    measured = np.zeros_like(votes)
    for neighbor in images["neighbors"]:
        known = neighbor["valid_mask"] & np.isfinite(neighbor["image"])
        measured += known
        votes += known & neighbor["target_mask"]
    options = []
    seen = np.zeros_like(old)
    spacing = images["spacing"]
    px_area = float(np.prod(spacing))
    target_size = int(old.sum())
    restricted = bool(ctx.get("source_edit_id") or ctx.get("edit_goal"))
    for add in (True, False):
        if intent != "reshape" and (intent == "add") != add:
            continue
        allowed = valid & (~old if add else old)
        if not allowed.any():
            continue
        support = votes if add else measured - votes
        cut = cuts[add] & allowed
        layers = []
        if not restricted and target_size:
            if add:
                # A hole must be surrounded by this label on the full slice.
                layers.append(("hole", ndi.binary_fill_holes(old, structure=CONNECT) & ~old))
            else:
                layers.append(("island", old))
        # A weakly supported rim must not be inseparable from the supported core.
        component = ctx.get("edit_goal") == "remove_component"
        if component:
            layers.append(("component", cut))
        else:
            layers.extend([("agreed", cut & (support == 2)), ("cut", cut & (support != 2))])
        if not restricted and target_size and len(images["neighbors"]) == 2:
            distance = ndi.distance_transform_edt(~old if add else old, sampling=spacing)
            edge = (distance <= max(2., min(spacing))) & (support == 2) & allowed
            layers.append(("adjacent", edge))
        for kind, layer in layers:
            if kind not in ("hole", "island"):
                layer = layer & ~seen
            for patch, member in _parts(layer, allowed):
                count = int(member.sum())
                if kind == "island" and (count * px_area > 48 or count >= target_size):
                    continue
                if kind == "hole" and count * px_area > 300:
                    continue
                seen[patch] |= member
                sy, sx = patch
                bounds = [sx.start, sy.start, sx.stop, sy.stop]
                agree = int(support[patch][member].sum())
                total = int(measured[patch][member].sum())
                cut_pixels = 0 if component else int(cut[patch][member].sum())
                strength = agree / total if total else 0.
                # Candidates are reversible. Only preselect corroborated, bounded changes.
                suggested = ((kind == "hole" and (cut_pixels >= count*.75 or strength >= .8))
                             or (kind == "island" and strength >= .9 and total == 2*count)
                             or (kind == "agreed" and count >= 4 and count*px_area <= 100))
                if not add and count >= target_size:
                    suggested = False
                note = (f"邻片同位置有 {agree}/{total} 次观测支持" if total else "没有可比较的邻片标注")
                reason = f"{TITLES[kind]}，{note}。"
                if not component:
                    reason += f"图割支持 {cut_pixels}/{count} 像素。"
                if total and strength < .5:
                    reason += "邻片与修改方向不一致，请重点核对。"
                empty = encode(np.zeros_like(member))
                bits = encode(member)
                options.append(dict(bbox=bounds, action="add" if add else "remove",
                                    add_mask=bits if add else empty, remove_mask=empty if add else bits,
                                    conflict_mask=empty, added_pixels=count if add else 0,
                                    removed_pixels=0 if add else count, conflict_pixels=0,
                                    status="suggested" if suggested else "needs_review",
                                    kind=kind, reason=reason, neighbor_support_pixels=agree,
                                    neighbor_measured_pixels=total, graph_pixels=cut_pixels))
    # When a user encloses a gap/isolated speck, do not silently include another edge.
    focused = any(o["kind"] in ("hole", "island") for o in options)
    if focused:
        for item in options:
            if item["kind"] in ("cut", "adjacent", "agreed"):
                item["status"] = "needs_review"
    options.sort(key=lambda o: (o["status"] != "suggested", o["kind"] not in ("hole","island"),
                                -o["graph_pixels"], -o["added_pixels"]-o["removed_pixels"]))
    choices = options[:MAX_REGIONS]
    for number, obj in enumerate(choices, 1):
        obj["region_id"] = f"R{number}"
    selected = [o["region_id"] for o in choices if o["status"] == "suggested"]
    blocked = int((roi & protected).sum())
    note = (f"找到 {len(choices)} 处候选，本地建议修改 {len(selected)} 处。"
            if choices else "没有找到可靠的可改区域，请调整选框或使用画笔。")
    if blocked:
        note += f"框内其他类别的 {blocked} 个像素保持不变。"
    if len(options)>len(choices):
        note += "仅展示前 12 处，缩小选框可查看其余位置。"
    out["tool_receipts"].append(dict(tool="infant_candidates", count=len(choices),
                                     protected_pixels=blocked, group=age_group))
    out.update(regions=choices, run_mode="infant_local", recommended_ids=selected,
               status="suggested" if selected else "needs_review" if choices else "abstained",
               reason=note, age_group=age_group, protected_pixels=blocked,
               evidence=[{k:r[k] for k in ("region_id","neighbor_support_pixels",
                         "neighbor_measured_pixels","graph_pixels")} for r in choices])
    return out

def _sheet(image, target, box, regions):
    """Show each candidate separately, including one-pixel edits, with a legible ID."""
    x,y,u,v = box
    size = 168
    cols = min(4, len(regions))
    sheet = Image.new("RGB", (cols*size, ((len(regions)+cols-1)//cols)*190), "#142733")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=16)
    gray = vision._gray(image)
    gray.paste("white", mask=Image.fromarray(target & ~ndi.binary_erosion(target)))
    for i,region in enumerate(regions):
        a,b,c,d = region["bbox"]
        # Keep a common crop for small boxes, zoom large boxes to the actual candidate.
        if max(u-x,v-y) <= 48:
            a,b,c,d = x,y,u,v
        left,top = max(0,a-5),max(0,b-5)
        area = np.s_[top:d+5,left:c+5]
        tile = gray.crop((left,top,min(c+5,gray.width),min(d+5,gray.height)))
        add = region["action"]=="add"
        marker = decode_region(region,"add_mask" if add else "remove_mask",target.shape)
        tile.paste("#00ff70" if add else "#ff4466",mask=Image.fromarray(marker[area]))
        factor = (size-4)/max(tile.size)
        tile = tile.resize(tuple(max(1,round(w*factor)) for w in tile.size),Image.Resampling.NEAREST)
        ox,oy = i%cols*size,i//cols*190
        sheet.paste(tile,(ox+(size-tile.width)//2,oy+23))
        draw.text((ox+5,oy+2),region["region_id"]+("  +" if add else "  -"),font=font,fill="white")
    return vision._png(sheet)


def rank(out, message, ctx, image, target, neighbors, config):
    """Use only existing masks. A provider cannot supply coordinates or change intent."""
    if not config[0] or not config[1]:
        raise ServiceError(503,"视觉模型未配置。仍可检查本地候选。")
    regions = out["regions"]
    if not regions:
        raise ServiceError(422,"没有可复核的候选，请重新框选。")
    nonce = str(1000+secrets.randbelow(9000))
    views = vision._views(image,target,regions,ctx["box"],neighbors,nonce)
    views.append(("candidate_tiles",_sheet(image,target,ctx["box"],regions)))
    facts = {k:out["slice_context"].get(k) for k in ("plane","slice_number","slice_count","label_value","target_name")}
    facts.update(protocol="infant T1 MRI",age_group=out["age_group"],intent=ctx["intent"],box=ctx["box"],
                 candidates=[{k:r[k] for k in ("region_id","action","bbox","kind","added_pixels",
                    "removed_pixels","graph_pixels","neighbor_support_pixels","neighbor_measured_pixels")} for r in regions])
    prompt = (
        "你是婴幼儿脑 T1 MRI 标注复核助手。仅评估所选结构和给出的候选，参考当前影像和前后片、月龄组及用户意图。"
        "白线是现有预测，黄框是关注区域，绿色为候选补画，红色为候选去除。candidate_tiles 按编号分别显示，可能局部放大。"
        "邻片票数是已有预测的同位置观测，图割表示灰度支持，均非真值。注意左右标签、细小结构与真实间隙，不能把所有空洞都填满。"
        "只选择符合意图且有影像依据的编号；意图冲突、仅提问或证据不足时不选。不可给坐标、臆断诊断或声称已保存。"
        "仅返回 JSON 对象，字段 view_check 为 roi_zoom 顶部四位数字字符串，reply 是简短中文总结，"
        "reviews 是数组，每个候选恰好一项，每项只有 region_id、verdict（select、skip 或 uncertain）、reason（简短中文依据）。")
    content = [{"type":"text","text":json.dumps(facts,ensure_ascii=False)}, {"type":"text","text":message}]
    for name,data in views:
        content.extend([{"type":"text","text":name},{"type":"image_url","image_url":{"url":data}}])
    try:
        answer,rid = vision._completion({"messages":[{"role":"system","content":prompt},
                                                     {"role":"user","content":content}]},config)
        if (not isinstance(answer,dict) or set(answer)!={"view_check","reply","reviews"}
            or answer["view_check"]!=nonce or not isinstance(answer["reply"],str)
            or not 1<=len(answer["reply"].strip())<=1200 or not isinstance(answer["reviews"],list)
            or len(answer["reviews"])!=len(regions)):
            raise ValueError
        reviews = {}
        for r in answer["reviews"]:
            if (not isinstance(r,dict) or set(r)!={"region_id","verdict","reason"}
                or r["verdict"] not in ("select","skip","uncertain")
                or not isinstance(r["reason"],str) or not 1<=len(r["reason"].strip())<=400):
                raise ValueError
            reviews[r["region_id"]] = r
        if set(reviews)!={r["region_id"] for r in regions}:
            raise ValueError
    except httpx.HTTPError as exc:
        raise ServiceError(502,"视觉服务未能完成复核，保留当前候选。") from exc
    except (ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
        raise ServiceError(502,"视觉回执或候选编号未通过校验，保留当前候选。") from exc
    updated = deepcopy(out)
    ids = []
    for r in updated["regions"]:
        review = reviews[r["region_id"]]
        r["vision_review"] = review
        if review["verdict"]=="select":
            ids.append(r["region_id"])
        r["status"] = "suggested" if review["verdict"]=="select" else "needs_review"
    summary = f"视觉模型选中 {len(ids)}/{len(regions)} 处，勾选后仍需确认保存。"
    if out.get("protected_pixels"):
        summary += f"框内其他类别的 {out['protected_pixels']} 个像素保持不变。"
    receipt = dict(tool="infant_vision_selection",model=config[1],region_ids=ids,
                   request_id=rid,views=[name for name,_ in views])
    updated["tool_receipts"].append(receipt)
    updated.update(run_mode="infant_vision", recommended_ids=ids, reason=summary,
                   status="suggested" if ids else "needs_review")
    return dict(reply=answer["reply"].strip(), model=config[1],request_id=rid,
                views=receipt["views"],action=ctx["intent"] if ids else "none",
                execution=receipt,preview=updated)
