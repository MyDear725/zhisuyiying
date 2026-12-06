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
    views = [("roi_image",raw),("region_overlay",overlay),("roi_zoom",marked)]
    views.extend((f"neighbor_{n['offset']:+d}",_gray(n["image"][area])) for n in neighbors)
    return [(name,_png(view)) for name,view in views]


def _config():
    # Use the same operator-configured chat endpoint. VISION_* can select a
    # separate image-capable endpoint/model without changing the text assistant.
    return tuple(os.environ.get("ZSYY_VISION_"+suffix) or os.environ.get("ZSYY_AGENT_"+suffix,"")
                 for suffix in ("BASE_URL","MODEL","API_KEY"))


def capabilities():
    url,model,_ = _config()
    return {"vision_configured":bool(url and model),"vision_model":model}


def _remote(payload, config):
    url,model,key = config
    headers = {"Authorization":"Bearer "+key} if key else {}
    response = httpx.post(url.rstrip("/")+"/chat/completions",headers=headers,
                          json={"model":model,"messages":payload["messages"],"temperature":0},
                          timeout=httpx.Timeout(30.0,connect=8.0))
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    if content.strip().startswith("```"):
        content = "\n".join(content.strip().splitlines()[1:-1])
    return json.loads(content)


def review_vision(out, context, image, old, neighbors, provider):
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
    config = _config()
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
        "Review only the supplied case-free ROI images and numbered segmentation candidates. "
        "This is annotation review, not diagnosis. A white outline is the draft; green = add, "
        "red = remove, amber = protected. Inspect each region. Return one JSON object, with "
        "view_check equal to the four-digit text string printed in the header of roi_zoom, "
        "and reviews containing exactly one object for each "
        "candidate. Each object has region_id, verdict (supports, uncertain, or disagrees), "
        "source_ids (one or more IDs drawn only from that region's sources), evidence_id (one of its evidence_ids), "
        "and visual_cue (supports: visible_edge_aligned; disagrees: visible_edge_misaligned or protected_overlap; "
        "uncertain: boundary_unclear or neighbor_inconclusive). Return "
        "no additional fields or text. When observations disagree, use uncertain or disagrees.")
    content = [{"type":"text","text":json.dumps({"regions":facts,"sources":knowledge},ensure_ascii=False)}]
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
