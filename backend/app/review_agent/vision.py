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


def ask_about_slice(message, context, image, target, box, neighbors, regions, config=None):
    """One multimodal turn. Only a validated preview action can be suggested."""
    from ..services import ServiceError

    config = config if config is not None else _config()
    if not (config[0] and config[1]):
        raise ServiceError(503, "尚未配置视觉模型 API。")
    marker = str(1000 + secrets.randbelow(9000))
    field = box or [0, 0, image.shape[1], image.shape[0]]
    views = _views(image, target, regions, field, neighbors, marker)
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
        "reply 是给标注者的中文回复，action 是 add/remove/remove_component/reshape/widen/none 之一。")
    facts = {"slice_context": context, "box_xyxy": box, "mask_source": "saved_draft",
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
    return {"reply":answer["reply"].strip(), "action":answer["action"], "model":config[1],
            "request_id":request_id, "views":[name for name,_ in views]}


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
