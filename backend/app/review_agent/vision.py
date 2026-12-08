"""Consent-gated multimodal review of rendered ROI views and verified region IDs."""
import base64
import hashlib
from io import BytesIO
import json
import os
import secrets

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont


CUES = {"visible_edge_aligned": ("supports", "候选轮廓与局部可见边缘一致。"),
        "visible_edge_misaligned": ("disagrees", "候选轮廓与局部可见边缘有偏差。"),
        "boundary_unclear": ("uncertain", "局部边缘不清晰，建议人工复核。"),
        "neighbor_inconclusive": ("uncertain", "相邻影像不足以确认本片修改。"),
        "protected_overlap": ("disagrees", "区域包含已被其他类别保护的位置。")}


def _gray(image):
    finite = image[np.isfinite(image)]
    if not finite.size:
        return Image.new("RGB",(image.shape[1],image.shape[0]))
    low,high = np.percentile(finite,[1,99])
    pixels = np.clip((np.nan_to_num(image,nan=float(low))-low) / max(high-low,1e-6),0,1)
    return Image.fromarray(np.rint(pixels*255).astype("uint8")).convert("RGB")


def _png(image):
    if max(image.size) < 256:
        factor = min(8, 256/max(image.size))
        image = image.resize(tuple(max(1, round(v*factor)) for v in image.size), Image.Resampling.NEAREST)
    image.thumbnail((768,768))
    if min(image.size) < 32:
        canvas = Image.new("RGB",tuple(max(32,v) for v in image.size))
        canvas.paste(image)
        image = canvas
    data = BytesIO()
    image.save(data,format="PNG")
    return "data:image/png;base64,"+base64.b64encode(data.getvalue()).decode("ascii")


def _views(image, old, regions, box, neighbors, marker):
    x,y,u,v = box
    left,top = max(0,x-10), max(0,y-10)
    area = np.s_[top:min(image.shape[0],v+10),left:min(image.shape[1],u+10)]
    raw = _gray(image[area])
    overlay = raw.copy()
    # Only pixels are rendered. NIfTI headers, case identifiers, paths and
    # patient metadata are never part of this request.
    from scipy.ndimage import binary_erosion
    current = old[area]
    overlay.paste("#f5ead5", mask=Image.fromarray(current & ~binary_erosion(current)))
    for reg in regions:
        a,b,c,d = reg["bbox"]
        for field,color in (("add_mask","#00ff70"),("remove_mask","#ff4444"),("conflict_mask","#ffb000")):
            p = np.frombuffer(base64.b64decode(reg[field]),np.uint8).reshape(d-b,c-a)
            overlay.paste(color,(a-left,b-top,c-left,d-top),Image.fromarray(p*255))
    overlay = overlay.resize((overlay.width*2,overlay.height*2),Image.Resampling.NEAREST) if max(overlay.size) < 384 else overlay
    draw = ImageDraw.Draw(overlay)
    for reg in regions:
        a,b,_,_ = reg["bbox"]
        draw.text(((a-left)*overlay.width/raw.width,(b-top)*overlay.height/raw.height),
                  reg["region_id"],fill="white",stroke_width=1,stroke_fill="black")
    zoom = _gray(image[y:v,x:u])
    zoom.thumbnail((440,440))
    if max(zoom.size)<160:
        s = min(4,max(2,160//max(zoom.size)))
        zoom = zoom.resize((zoom.width*s,zoom.height*s))
    # The nonce is absent from the text. A text-only provider cannot reliably
    # claim to have inspected the views by repeating the local review facts.
    marked = Image.new("RGB",(max(zoom.width,128),zoom.height+52),"#202020")
    marked.paste(zoom,(0,52))
    ImageDraw.Draw(marked).text((5,3),marker,fill="white",font=ImageFont.load_default(size=38))
    whole = _gray(image)
    whole.paste("#f5ead5", mask=Image.fromarray(old & ~binary_erosion(old)))
    ImageDraw.Draw(whole).rectangle((x,y,u-1,v-1),outline="#ffd54a")
    views = [("current_slice",whole),("roi_image",raw),("region_overlay",overlay),("roi_zoom",marked)]
    views.extend((f"neighbor_{n['offset']:+d}",_gray(n["image"][area])) for n in neighbors)
    return [(name,_png(view)) for name,view in views]


def _config():
    # Use the same operator-configured chat endpoint. VISION_* can select a
    # separate image-capable endpoint/model without changing the text assistant.
    return tuple(os.environ.get("ZSYY_VISION_"+suffix) or os.environ.get("ZSYY_AGENT_"+suffix,"")
                 for suffix in ("BASE_URL","MODEL","API_KEY"))


def resolve_config(conn=None):
    if conn is not None:
        from .. import assistant_profiles as profiles
        selected = profiles.state(conn)
        if selected["mode"] == "llm" and selected["active_id"] is not None:
            config = profiles.get_profile(conn, selected["active_id"])
            return config["base_url"], config["model"], config["api_key"]
    return _config()


def capabilities(conn=None):
    url,model,_ = resolve_config(conn)
    return {"vision_configured":bool(url and model),"vision_model":model}


def _completion(payload, config):
    url,model,key = config
    headers = {"Authorization":"Bearer "+key} if key else {}
    response = httpx.post(url.rstrip("/")+"/chat/completions",headers=headers,
                          json={"model":model,"messages":payload["messages"],"temperature":0},
                          timeout=httpx.Timeout(30.0,connect=8.0), follow_redirects=False)
    response.raise_for_status()
    body = response.json()
    content = body["choices"][0]["message"]["content"]
    if content.strip().startswith("```"):
        content = "\n".join(content.strip().splitlines()[1:-1])
    return json.loads(content), response.headers.get("x-request-id") or body.get("id")


def _remote(payload, config):
    return _completion(payload, config)[0]


def _localization_view(image, target, box, catalog):
    """Explicit native pixel coordinates and server-generated component IDs."""
    scale = min(4, 600 / max(image.shape))
    margin = 28
    gray = _gray(image)
    from scipy.ndimage import binary_erosion
    gray.paste("white", mask=Image.fromarray(target & ~binary_erosion(target)))
    gray = gray.resize((max(1, round(gray.width*scale)), max(1, round(gray.height*scale))))
    canvas = Image.new("RGB", (gray.width+margin, gray.height+margin), "#202020")
    canvas.paste(gray, (margin, margin))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=14)
    for x in sorted(set([0, image.shape[1]-1] + list(range(0, image.shape[1], max(1, image.shape[1]//4))))):
        draw.text((margin+x*scale, 4), str(x), fill="white", font=font, anchor="mt")
    for y in sorted(set([0, image.shape[0]-1] + list(range(0, image.shape[0], max(1, image.shape[0]//4))))):
        draw.text((2, margin+y*scale), str(y), fill="white", font=font)
    if box:
        x,y,u,v = box
        draw.rectangle((margin+x*scale,margin+y*scale,margin+(u-1)*scale,margin+(v-1)*scale),outline="#ffd54a",width=2)
    for item in catalog:
        x,y,u,v = item["bbox"]
        draw.text((margin+(x+u-1)*scale/2,margin+(y+v-1)*scale/2),item["component_id"],
                  fill="#00ffaf",stroke_width=2,stroke_fill="black",font=font,anchor="mm")
    return _png(canvas)


def ask_about_slice(message, context, image, target, box, neighbors, regions, config=None, previous_advice=None):
    """One multimodal turn. Only a validated preview action can be suggested."""
    from ..services import ServiceError

    config = config if config is not None else _config()
    if not (config[0] and config[1]):
        raise ServiceError(503, "尚未配置视觉模型 API。")
    marker = str(1000 + secrets.randbelow(9000))
    field = box or [0, 0, image.shape[1], image.shape[0]]
    views = _views(image, target, regions, field, neighbors, marker)
    from .edit_plan import components, validate_plan
    _, catalog = components(target, field)
    views.append(("localization_map", _localization_view(image, target, box, catalog)))
    instructions = (
        "你是医学影像标注工作台的复核助手。直接用中文简短回答用户原话，结合切片位置、选定类别和图像说明依据。"
        "白线为已保存的目标轮廓，黄框为关注范围。box_xyxy 为空时没有选框。区域叠加的绿色、红色和琥珀色分别为"
        "候选增加、删除和受保护像素。不同视图可使用不同灰度窗。区分看到的现象和不确定的推测。"
        "只讨论标注，不做诊断。未提供测量的宽度或像素数不可报成实测值。不能宣称解剖正确、"
        "给出未测量的 Dice 或声称已修改；你只可建议下一步预览。"
        "只有用户明确要求修改时才给出 action：add 补漏，remove 去多标，reshape 修边，widen 加宽一层。"
        "明确要求把框内一整块已有标注去掉时，返回 remove_component 让本地工具从已保存轮廓生成待确认版本。"
        "已有图割候选为空也可以请求这个工具。仅要求缩小或局部擦除时用 remove。"
        "提问、否定、含糊或依据不足用 none，并回答问题或指出需要确认的位置。"
        "只返回 JSON 对象，字段 view_check 是从 roi_zoom 图像顶部读到的四位数字字符串，"
        "reply 是给标注者的中文回复，action 是 add/remove/remove_component/reshape/widen/none 之一。"
        "还必须返回 edit_plan：不修改时为 null，修改时为一个结构化对象，不能仅用自然语言描述修改。"
        "edit_plan 字段：operation、bbox、component_ids、region_ids、radius_px、direction、reason、add_polygons、remove_polygons。"
        "bbox 是原始切片像素坐标 [x,y,x_end,y_end]，右下端不包含；必须完全在用户 box_xyxy 内。"
        "localization_map 的数字是原始像素坐标，x 向右、y 向下；不能使用放大后图片的坐标。无用户选框时返回 none，请用户框选。"
        "operation 只能是 paint/expand/shrink/delete_component/apply_regions。没有 refine，也没有本地图割或边缘检测兜底。"
        "你必须根据专家的当前指令和所见影像决定修改哪里。reply 与 edit_plan 必须表达同一项修改。"
        "paint 直接使用你指定的多边形，action 为 add/remove/reshape。add_polygons 是要新增区域的多边形列表，"
        "remove_polygons 是要删除区域的多边形列表。每个多边形为3到64个按边界顺序排列的原图整数像素坐标 [x,y]，"
        "不重复首点、不能自交，坐标必须在 bbox 内（x<bbox[2]、y<bbox[3]），两种多边形不可重叠。"
        "多边形表示要改变的区域，不是含糊的位置提示；删除只作用于其中已有标注，补画只作用于其中未标注像素。"
        "paint 的 component_ids 通常为 []；仅擦除时可以指定 C 编号，进一步限制只删除这些块中与多边形相交的部分。"
        "修边时分别画出实际应新增和删除的部分，不交给本地算法重新拟合。坐标会直接栅格化，不会再吸附灰度边缘。"
        "expand 确定性向外加宽，action 必须为 widen；shrink 确定性收窄，action 必须为 remove。"
        "这两项必须给出 radius_px 整数1到3（用户未指定时以一层试预览），direction 为 all/left/right/top/bottom；"
        "方向指图上的边界，例如只收窄右边用 right。component_ids 可限定为图上已给出的 C 编号，空列表表示框内当前类别。"
        "delete_component 整块删除，action 为 remove_component，必须明确指定 component_ids，且整块必须包含在 bbox 内。"
        "apply_regions 精确使用已有候选，必须选择 region_ids，action 必须匹配候选的增删方向。"
        "非边界操作的 radius_px 为 null、direction 为 all；未使用的编号列表为 []。"
        "非 paint 操作的 add_polygons 和 remove_polygons 都为 []。reason 简述执行目的。"
        "previous_advice 是同一工作流的上一次文字建议，结合新选框继续理解；仍应以当前专家指令和当前切片为准，不能把旧位置照搬。"
        "不要混合相矛盾的操作，不自动把局部擦除转换成整块删除。"
        "多步骤、位置不明确、超过三像素或无法由这些工具准确表达时，返回 none 并要求澄清或分步操作。"
        "示例：只将框内右侧边缘收窄一像素，action=remove，edit_plan={operation:shrink,bbox:用户框,"
        "component_ids:[],region_ids:[],radius_px:1,direction:right,reason:只收窄右侧边缘一层}。实际回复必须是合法JSON。")
    facts = {"slice_context": context, "box_xyxy": box, "mask_source": "saved_draft",
             "previous_advice":previous_advice,
             "native_image_size":{"width":image.shape[1],"height":image.shape[0]},
             "components":catalog,
             "candidate_regions": [{k:r[k] for k in ("region_id","action","bbox","reason")} for r in regions]}
    content = [{"type":"text","text":message}, {"type":"text","text":json.dumps(facts, ensure_ascii=False)}]
    for name, data in views:
        content.extend([{"type":"text","text":name},{"type":"image_url","image_url":{"url":data}}])
    try:
        answer, request_id = _completion({"messages":[{"role":"system","content":instructions},
                                                       {"role":"user","content":content}]}, config)
        if (not isinstance(answer, dict) or answer.get("view_check") != marker
                or answer.get("action") not in ("add","remove","remove_component","reshape","widen","none")
                or not isinstance(answer.get("reply"), str) or not answer["reply"].strip()):
            raise ValueError("invalid visual answer")
    except httpx.TimeoutException as exc:
        raise ServiceError(504, "视觉模型 API 超时，尚未执行纠错。") from exc
    except httpx.HTTPStatusError as exc:
        raise ServiceError(502, f"视觉模型 API 返回 HTTP {exc.response.status_code}，尚未执行纠错。") from exc
    except httpx.RequestError as exc:
        raise ServiceError(502, "未能连接视觉模型 API，尚未执行纠错。") from exc
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ServiceError(502, "模型回复或图像回执未通过校验，尚未执行纠错。") from exc
    result = {"reply":answer["reply"].strip(), "action":answer["action"], "model":config[1],
              "request_id":request_id, "views":[name for name,_ in views]}
    try:
        result["edit_plan"] = validate_plan(answer.get("edit_plan"), answer["action"], box, image.shape, catalog, regions)
    except ValueError as exc:
        result.update(edit_plan=None, execution={"status":"needs_clarification","reason":str(exc)})
    return result


def review_vision(out, context, image, old, neighbors, provider, config=None):
    receipt = {"tool":"vision_review","status":"not_requested","views":[]}
    out["tool_receipts"].append(receipt)
    out["vision_views_used"] = []
    out["degraded_reason"] = None
    if context.get("mode","local") != "vision":
        return
    def fail(code):
        receipt.update(status=code)
        out["degraded_reason"] = code
    if context.get("consent") is not True:
        fail("vision_consent_denied")
        return
    if not out["regions"]:
        fail("no_local_candidates")
        return
    config = config if config is not None else _config()
    if provider is None and not (config[0] and config[1]):
        fail("vision_unconfigured")
        return
    selected = out["regions"][:12]
    marker = str(1000+secrets.randbelow(9000))
    views = _views(image,old,selected,context["box"],neighbors,marker)
    facts = [{key:reg[key] for key in ("region_id","bbox","action","source_ids","evidence_ids","energy_delta","reason")}
             for reg in selected]
    knowledge = [{k:entry[k] for k in ("source_id","section","rule")} for entry in out["citations"]]
    instruction = (
        "Use the selected target, modality, plane and slice number in slice_context to review the numbered candidates. "
        "current_slice shows the whole slice, the selected draft outline and a yellow ROI. "
        "The ROI label counts describe the covered draft, not verified anatomy. "
        "The target is one selected structure on a potentially multi-organ slice. "
        "When roi.edit_goal is widen, assess whether the proposed local outward step is supported at the indicated connection. "
        "If target_name is null, refer to the label by number only. A local_training_dictionary name applies only to this protocol. "
        "This is annotation review, not diagnosis. A white outline is the draft; green = add, "
        "red = remove, amber = protected. Inspect each region. Return one JSON object, with "
        "view_check equal to the four-digit text string printed in the header of roi_zoom, "
        "and reviews containing exactly one object for each "
        "candidate. Each object has region_id, verdict (supports, uncertain, or disagrees), "
        "source_ids (one or more IDs drawn only from that region's sources), evidence_id (one of its evidence_ids), "
        "and visual_cue (supports: visible_edge_aligned; disagrees: visible_edge_misaligned or protected_overlap; "
        "uncertain: boundary_unclear or neighbor_inconclusive). Return "
        "no additional fields or text. When observations disagree, use uncertain or disagrees.")
    content = [{"type":"text","text":json.dumps({"slice_context":out["slice_context"],
                                                "regions":facts,"sources":knowledge},ensure_ascii=False)}]
    for name,data in views:
        content.extend([{"type":"text","text":name},{"type":"image_url","image_url":{"url":data}}])
    payload = {"messages":[{"role":"system","content":instruction},{"role":"user","content":content}]}
    try:
        receipt["views_submitted"] = [name for name,_ in views]
        answer = provider(payload) if provider is not None else _remote(payload,config)
        if set(answer) != {"view_check","reviews"} or answer["view_check"] != marker:
            raise ValueError("invalid visual receipt")
        by_id = {r["region_id"]:r for r in selected}
        seen = {}
        if not isinstance(answer["reviews"],list):
            raise ValueError("invalid reviews")
        for claim in answer["reviews"]:
            if set(claim) != {"region_id","verdict","source_ids","evidence_id","visual_cue"}:
                raise ValueError("unexpected fields")
            rid,verdict,sources = claim["region_id"],claim["verdict"],claim["source_ids"]
            if rid not in by_id or rid in seen or verdict not in ("supports","uncertain","disagrees"):
                raise ValueError("unknown ID or verdict")
            if not isinstance(sources,list) or not sources or not set(sources) <= set(by_id[rid]["source_ids"]):
                raise ValueError("unverified citations")
            cue = claim["visual_cue"]
            if (claim["evidence_id"] not in by_id[rid]["evidence_ids"] or cue not in CUES or CUES[cue][0]!=verdict
                    or (cue=="protected_overlap" and not by_id[rid]["conflict_pixels"])
                    or (cue=="neighbor_inconclusive" and not neighbors)):
                raise ValueError("model claim contradicts available evidence")
            seen[rid] = {"verdict":verdict,"source_ids":sources,"evidence_id":claim["evidence_id"],
                         "visual_cue":cue,"reason":CUES[cue][1]}
        if set(seen) != set(by_id):
            raise ValueError("incomplete receipt")
    except (TimeoutError,httpx.TimeoutException):
        fail("vision_timeout")
        return
    except httpx.HTTPStatusError as exc:
        receipt["http_status"] = exc.response.status_code
        fail("vision_provider_error")
        return
    except httpx.HTTPError:
        fail("vision_connection_error")
        return
    except Exception:
        # Providers may use their own exception types. Do not surface tokens,
        # endpoints, arbitrary model prose or invalid partial observations.
        fail("vision_invalid_or_failed_response")
        return
    for rid,claim in seen.items():
        by_id[rid]["vision_review"] = claim
        if claim["verdict"] != "supports":
            by_id[rid]["status"] = "needs_review"
    out["run_mode"] = out["mode"] = "vision"
    out["vision_views_used"] = [name for name,_ in views]
    receipt.update(status="succeeded",views=list(out["vision_views_used"]),region_ids=list(seen),
                   provider_type="injected" if provider else "configured_http",
                   model="injected" if provider else config[1], image_only_nonce_verified=True,
                   view_sha256={name:hashlib.sha256(base64.b64decode(uri.split(",",1)[1])).hexdigest() for name,uri in views})
