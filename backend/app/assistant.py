"""One assistant, explicitly separated from segmentation engines."""
import json
import os
import threading
import re
import time

import httpx
import numpy as np

from . import db, services as svc, workflow, bi_jros
from . import datasets as dsm
from .imaging import n_slices
from .model_runtime import status as model_status
from .store import load_case


def _model_post(url, **kwargs):
    """Retry connection establishment once when the provider drops TLS."""
    try:
        return httpx.post(url, **kwargs)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        time.sleep(0.5)
        return httpx.post(url, **kwargs)


def capabilities():
    llm = bool(os.environ.get("ZSYY_AGENT_BASE_URL") and os.environ.get("ZSYY_AGENT_MODEL"))
    return {"assistants": [
        {"id": "local", "name": "本地标注助手", "available": True, "description": "自动打开标注工具、保存进度并引导复核；无需联网。"},
        {"id": "llm", "name": "大模型助手", "available": llm, "description": "兼容工具调用接口；根据任务选择工具、接收执行回执，分割仍在本机完成。"}],
        "engines": [model_status(), {"id": "retrieval_label_transfer_v1", "name": "参考轮廓迁移", "configured": True,
                                    "note": "传统检索基线，不是深度学习模型。"},
                    bi_jros.status()],
        "llm_model": os.environ.get("ZSYY_AGENT_MODEL", ""),
        "recommendation": "先使用一个主助手，让它调用分割工具并在复核时交还控制；暂不引入多个互相对话的Agent。"}


def cases(conn, settings):
    output = []
    configs = {}
    for row in conn.execute("SELECT * FROM cases WHERE split!='reference' ORDER BY dataset_id,case_id"):
        ds_id = row["dataset_id"]
        if ds_id not in configs:
            configs[ds_id] = dsm.load_spec(settings, ds_id, conn)
        cfg = configs[ds_id]
        shape = json.loads(row["shape_json"])
        plane = cfg["plane"]
        total = n_slices(shape, plane)
        output.append({"id": row["case_id"], "dataset_id": row["dataset_id"], "dataset_name": cfg["dataset"]["name"],
                       "display_name": row["image_file"] if ds_id == "uploaded_brain" else row["case_id"],
                       "target": cfg["training_target"]["name"], "plane": plane, "n_slices": total,
                       "initial_slice": total // 2, "shape": shape,
                       "reference_note": cfg["dataset"].get("gt_note", "数据集参考标签"),
                       "subject_id": row["subject_id"]})
    return output


def command_action(message):
    """Explicit local commands only; questions/negations must never trigger edits."""
    text = re.sub(r"[\s，。！？、,.!?]", "", message)
    if any(word in text for word in ("不要", "别", "不想", "不用", "怎么", "如何", "为什么", "能不能", "吗")):
        return None
    text = re.sub(r"^(请|麻烦)(你)?", "", text)
    text = re.sub(r"[吧呗呀啊啦]+$", "", text)
    commands = {
        "select_box": ("帮我画", "帮我勾画", "帮我分割", "开始分割", "开始框选", "框选", "框提示", "用框提示", "用框选", "框选纠错", "框选修正", "框选建议", "AI框选修正", "重新框选", "AI框选", "自动分割"),
        "select_brush": ("我要修正", "修正轮廓", "帮我修正", "切换画笔", "用画笔", "画笔"),
        "select_eraser": ("切换橡皮", "用橡皮", "橡皮", "擦掉多余部分"),
        "save_draft": ("保存", "保存草稿", "帮我保存", "保存一下", "暂存"),
        "review_finish": ("完成", "完成标注", "确认完成", "画好了", "完成这次标注"),
    }
    return next((name for name, phrases in commands.items() if text in phrases), None)


CORRECTION_TOOLS = {
    "correct_add": "按医生指示对选中标签补漏标，由用户提供图上位置",
    "correct_remove": "只减少当前标签。用户说多包了、画多了、向外凸出、去掉多余部分时选择此工具，即使提到边界或轮廓。由医生指出区域。",
    "correct_boundary": "框内替换边界，可同时新增与移除。仅用于医生明确要求重画、移动或同时增删。单纯去掉多出来的部分选 correct_remove，单纯补上选 correct_add。",
}
PREVIEW_TOOLS = {
    "check_anatomy": "按项目皮层灰度和邻片规则复核当前未保存的标签22增删，标出可能需要人工复查的位置，不自动保存",
    "explain_knowledge": "解释当前选中的复核区域的实际局部灰度、邻片支持和需要检查的像素",
    "review_cortex": "用原框和一个配准参考、当前皮层边界、MRI 灰度和邻片复核 OASIS 标签 22。展示建议和分歧。",
    "explain_region": "读取当前高亮区域的灰度、邻片和配准参考三项依据，解释待确认原因",
    "include_region": "仅在用户明确要求补入当前高亮区域时，加入待保存预览",
    "keep_region": "仅在用户明确要求保持当前高亮区原轮廓时，跳过这一区",
    "neighbor_forward": "把最近接受的修正带到后一片生成预览",
    "neighbor_back": "把最近接受的修正带到前一片生成预览",
    "describe_edit": "查看当前预览实际增加、移除的像素与修改依据，供医生判断是否正确",
    "less_add": "将本次建议新增的部分向内收窄一像素",
    "less_remove": "将本次建议移除的部分向内收窄一像素",
}
ATLAS_REVIEW_TOOLS = {
    "review_reason": "解释为何优先检查当前或首个待查切片，引用实际轮廓形态",
    "preview_islands": "对当前单样例迁移标签预览去掉两侧邻片不支持的孤立小块，交给用户确认",
    "defer_review": "医生明确要求暂缓当前复核项时，将其标为待再确认并定位下一项",
    "check_review": "医生明确确认当前复核项后，将它标为已检查并定位下一项",
}
TOOLS = {
    **CORRECTION_TOOLS, **PREVIEW_TOOLS, **ATLAS_REVIEW_TOOLS,
    "open_review": "打开优先复核队列并定位下一项，根据实际面积变化和孤立区域说明推荐原因",
    "select_box": "打开所选工作流的框选工具，等待用户圈定区域",
    "select_brush": "打开画笔修正当前类别", "select_eraser": "打开橡皮修正当前类别",
    "save_draft": "保存当前草稿", "review_finish": "引导用户检查并点击确认，不能代替人工确认",
    "select_class": "选择数字标签类别进行修正", "next_slice": "保存修改并查看下一片",
    "previous_slice": "保存修改并查看上一片", "download": "下载已确认的结果",
    "start_bijros": "对已选OASIS病例运行Bi-JROS整例分割并打开工作台",
    "start_medsam": "打开已选病例，等待用户框选后运行MedSAM",
    "start_reference": "对已选病例运行传统参考迁移并打开工作台",
    "start_atlas_transfer": "使用已选择的一例参考影像和标签，在本地配准到目标脑 MRI 并打开候选",
}


def multiclass(context):
    return context.get("method") in ("bi_jros", "bi_jros_atlas")


def available_classes(context):
    if context.get("method") == "bi_jros_atlas":
        values = context.get("label_values", [])
        return [v for v in values if type(v) is int and 0 < v < 256] if isinstance(values, list) else []
    return bi_jros.LABELS[1:]


def allowed_tools(context):
    if context.get("stage") == "atlas":
        return ["start_atlas_transfer"] if context.get("inputs_ready") else []
    if context.get("stage") == "choose":
        return ["start_bijros", "start_medsam", "start_reference"]
    if context.get("finished"):
        return ["download"]
    if context.get("stage") == "correction":
        choices = [*CORRECTION_TOOLS, *PREVIEW_TOOLS, "select_box", "select_brush", "select_eraser"]
        if context.get("pending_regions") and context.get("cortex_review") and context.get("selected_class") == 22 and context.get("method") == "bi_jros" and context.get("dataset_id") == "oasis_local":
            return ["review_cortex", "describe_edit", "explain_region", "include_region", "keep_region"]
        choices = [name for name in choices if name not in ("explain_region", "include_region", "keep_region")]
        if not (context.get("dataset_id") == "oasis_local" and context.get("method") == "bi_jros"
                and context.get("selected_class") == 22):
            choices.remove("check_anatomy")
            choices.remove("explain_knowledge")
        elif not context.get("knowledge_result"):
            choices.remove("explain_knowledge")
        if not (context.get("dataset_id") == "oasis_local" and context.get("method") == "bi_jros"
                and context.get("selected_class") == 22 and context.get("cortex_review") is True):
            choices.remove("review_cortex")
        return choices
    choices = [k for k in TOOLS if k not in PREVIEW_TOOLS and k not in ATLAS_REVIEW_TOOLS and (k not in CORRECTION_TOOLS or multiclass(context)) and not k.startswith("start_") and k != "download"
            and not (multiclass(context) and k == "select_box" and not context.get("atlas_box"))
            and not (not multiclass(context) and k in ("select_class", "open_review"))]
    if context.get("stage") == "edit" and context.get("method") == "bi_jros_atlas":
        choices.extend(["review_reason", "preview_islands"])
        if context.get("review_pending") and not context.get("dirty"):
            choices.extend(["check_review", "defer_review"])
    return choices


def advise(message, assistant_id, context=None):
    context = context or {}
    action = command_action(message)
    if context.get("stage") == "atlas":
        if not context.get("inputs_ready"):
            return {"reply":"请先选择一份参考 MRI 和它的标签，再选择或上传另一例目标 MRI。文件备齐且模型可用后，就能开始分割。", "uses_llm":False}
        if action == "select_box" or message.strip() in ("按样例分割", "按参考标签分割"):
            action = "start_atlas_transfer"
        elif assistant_id == "local":
            return {"reply":"输入已备齐。说“按样例分割”即可开始配准，完成后可以逐类检查。", "uses_llm":False}
    arguments = {}
    if not any(w in message for w in ("不要", "别", "不想", "不用", "怎么", "如何", "为什么", "吗")):
        if re.fullmatch(r"\s*(?:请)?帮我(?:画|分割|勾画)(?:这例|这个|当前)?(?:脑影像|影像|病例)?[吧呗。！]?\s*", message):
            action = "select_box"
        match = re.fullmatch(r"\s*(?:选择|切换到?|修正)(?:标签|类别)\s*(\d+)\s*[。！]?", message)
        if match:
            action, arguments = "select_class", {"label_value": int(match[1])}
        action = {"开始复核": "open_review", "下一片": "next_slice", "上一片": "previous_slice", "下载结果": "download"}.get(message.strip(), action)
    if multiclass(context):
        phrases = {"补漏标":"correct_add", "去多标":"correct_remove", "重画边界":"correct_boundary"}
        if context.get("stage") == "edit" and context.get("method") == "bi_jros_atlas":
            phrases.update({"先看哪里":"open_review", "带我去看":"open_review",
                            "为什么先看这片":"review_reason", "为什么看这里":"review_reason",
                            "预览孤立小块":"preview_islands", "帮我检查小碎块":"preview_islands",
                            "先放一放":"defer_review", "这里不确定":"defer_review",
                            "这处没问题":"check_review", "已检查，继续":"check_review"})
        if context.get("stage") == "correction":
            phrases.update({"为什么要我确认":"explain_region", "这块为什么要确认":"explain_region",
                            "补入此区":"include_region", "这块补上":"include_region", "此区保持原状":"keep_region"})
            phrases.update(dict.fromkeys(("自动复核", "用上次的框复核", "复核这次补标", "把多补的地方收回来"), "review_cortex"))
            phrases.update({"预览后一片":"neighbor_forward", "预览前一片":"neighbor_back", "改了哪里":"describe_edit", "这样改对吗":"describe_edit",
                            "知识复核":"check_anatomy", "检查修改依据":"check_anatomy",
                            "解释当前区域":"explain_knowledge",
                            "新增少一点":"less_add", "少擦一点":"less_remove"})
        action = phrases.get(message.strip(), action)
        # Explicit scope overrides an ambiguous reference to "the boundary".
        # Longer or mixed requests still go through the language model.
        if context.get("stage") in ("edit", "correction") and re.fullmatch(
                r"(?:这里(?:的)?轮廓向外多包了一小块[，,]?)?(?:请)?(?:帮我)?(?:只)?把多出来的部分去掉[。！!]?", message.strip()):
            action = "correct_remove"

    if context.get("stage") == "atlas" and action == "select_box":
        action = "start_atlas_transfer"
    if context.get("stage") == "choose" and action == "select_box":
        # Real readiness, not the client's claim, determines the recommendation.
        if context.get("dataset_id") == "oasis_local" and bi_jros.status()["configured"]:
            action = "start_bijros"
        elif model_status()["configured"]:
            action = "start_medsam"
        else:
            return {"reply": "真实分割模型尚未配置。可以选择参考迁移基线，或先在助手与模型中配置权重。", "uses_llm": False}
    if context.get("stage") == "edit" and multiclass(context) and action == "select_box":
        if not (context.get("atlas_box") and "框" in message):
            action = "correct_add"
    if action:
        if context and action not in allowed_tools(context):
            raise svc.ServiceError(409, "当前步骤不能执行此操作，请先打开影像或完成复核")
        return {"reply": "请在标注工作台执行此操作；工作台会显示实际执行结果。", "action": action,
                "arguments": arguments, "assistant": "local", "uses_llm": False}
    if assistant_id == "local":
        if context.get("stage") == "correction":
            return {"reply":"请选择补漏标、去多标或重画边界，在图上圈定范围。可说“改了哪里”“新增少一点”或“少擦一点”。请检查预览后决定是否接受。","assistant":"local","uses_llm":False}
        if context.get("stage") == "edit":
            reply = "先选择修正类别。说“框选修正”后拖框查看候选，检查后点“接受并保存本片修改”。" if multiclass(context) else "说‘帮我画’打开框选工具，拖框后自动分割；用画笔修正，再保存草稿并人工确认。"
            return {"reply": "这次标注已确认，可以下载结果。" if context.get("finished") else reply, "assistant": "local", "uses_llm": False}
        return {"reply": "我会先打开你选的影像。用框选工具圈出目标，MedSAM会生成这一片的轮廓；你可以用画笔修正，满意后完成标注。", "assistant": "local", "uses_llm": False}
    if not capabilities()["assistants"][1]["available"]:
        raise svc.ServiceError(409, "尚未配置大模型服务，请先使用本地助手")
    # Only workflow state leaves the device; image pixels, paths and reference labels stay local.
    base = os.environ["ZSYY_AGENT_BASE_URL"].rstrip("/")
    headers = {}
    if os.environ.get("ZSYY_AGENT_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["ZSYY_AGENT_API_KEY"]
    try:
        names = allowed_tools(context) if context else []
        schemas = [{"type": "function", "function": {"name": name, "description": TOOLS[name],
                    "parameters": {"type": "object", "properties": {"label_value": {"type": "integer", "enum": available_classes(context)}} if name == "select_class" else {},
                                   "required": ["label_value"] if name == "select_class" else [], "additionalProperties": False}}} for name in names]
        safe_context = {k: context[k] for k in ("stage", "dataset_id", "method", "finished", "selected_class", "slice_index", "dirty", "inputs_ready") if k in context}
        response = _model_post(base + "/chat/completions", headers=headers, timeout=30,
                              json={"model": os.environ["ZSYY_AGENT_MODEL"], "temperature": 0,
                                    **({"tools": schemas, "tool_choice": "auto", "parallel_tool_calls": False} if schemas else {}),
                                    "messages": [{"role": "system", "content": "你是单一医学影像标注助手。用户要求操作时调用一个合适工具；询问、否定或含糊请求先解释。不得诊断，不得假称已执行，不得代替人工确认。仅本地 oasis_local 的 bi_jros 标签 22 有项目字典支持，可称大脑皮层。其他组合以编号指代。当前状态：" + json.dumps(safe_context, ensure_ascii=False)},
                                                 {"role": "user", "content": message}]})
        response.raise_for_status()
        output = response.json()["choices"][0]["message"]
        calls = output.get("tool_calls", [])
        if calls:
            if len(calls) != 1:
                raise ValueError("one tool per step")
            call = calls[0]
            name = call["function"]["name"]
            args = json.loads(call["function"]["arguments"])
            if name not in names or not isinstance(args, dict) or (name != "select_class" and args) or (name == "select_class" and (set(args) != {"label_value"} or args["label_value"] not in available_classes(context))):
                raise ValueError("invalid tool")
            return {"reply": "正在调用工具", "action": name, "arguments": args, "tool_call": call, "assistant": "llm", "uses_llm": True}
        reply = output.get("content")
        if not isinstance(reply, str):
            raise ValueError("invalid response")
        return {"reply": reply[:2000], "assistant": "llm", "uses_llm": True}
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise svc.ServiceError(503, "连接大模型服务失败，请检查网络后重试。已有标注草稿仍保留。") from exc
    except httpx.ReadTimeout as exc:
        raise svc.ServiceError(503, "大模型响应超时，请稍后重试。已有标注草稿仍保留。") from exc
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        message = "大模型密钥认证失败，请检查配置。" if status in (401, 403) else f"大模型服务返回错误（HTTP {status}），请稍后重试或检查服务状态。"
        raise svc.ServiceError(503, message) from exc
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
        raise svc.ServiceError(503, "大模型响应异常，请稍后重试。已有标注草稿仍保留。") from exc


def observe(call, result):
    """Send actual browser tool outcome back to the model; never execute a follow-up implicitly."""
    name = call.get("function", {}).get("name")
    if name not in TOOLS or not isinstance(call.get("id"), str):
        raise svc.ServiceError(422, "不支持的工具回执")
    headers = {"Authorization": "Bearer " + os.environ.get("ZSYY_AGENT_API_KEY", "")}
    try:
        response = _model_post(os.environ["ZSYY_AGENT_BASE_URL"].rstrip("/") + "/chat/completions", headers=headers, timeout=30,
            json={"model": os.environ["ZSYY_AGENT_MODEL"], "temperature": 0, "messages": [
                {"role": "system", "content": "根据工具的实际回执，用两句话说明结果和下一步。等待框选不等于分割完成；失败不等于成功。不要诊断或代替人工确认。"},
                {"role": "assistant", "content": None, "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call["id"], "content": result[:1000]}]})
        response.raise_for_status()
        reply = response.json()["choices"][0]["message"]["content"]
        if not isinstance(reply, str):
            raise ValueError("invalid receipt")
        return {"reply": reply[:2000]}
    except (httpx.HTTPError, KeyError, ValueError, IndexError):
        return {"reply": result + "（大模型总结暂不可用，以上是工具实际回执。）"}


_START_LOCK = threading.Lock()


def start(conn, settings, case_id, engine, request_id):
    # Local demo runs one server worker; serialize retries across request threads.
    with _START_LOCK:
        return _start(conn, settings, case_id, engine, request_id)


def _start(conn, settings, case_id, engine, request_id):
    # Stable client-generated id prevents double submission / retry from creating duplicate tasks.
    previous = conn.execute("SELECT run_id FROM annotation_requests WHERE id=?", (request_id,)).fetchone()
    if previous:
        old = workflow.get_run(conn, previous[0])
        if old["case_id"] != case_id or old["method"] != engine:
            raise svc.ServiceError(409, "此请求编号已用于另一项任务")
        return old
    if engine == "medsam" and not model_status()["configured"]:
        raise svc.ServiceError(409, "MedSAM尚未配置；请选择参考迁移或完成模型设置")
    if engine == "bi_jros" and not bi_jros.status()["configured"]:
        raise svc.ServiceError(409, "Bi-JROS尚未配置")
    run = workflow.plan(conn, settings, case_id, "辅助标注与人工复核", engine)
    with db.transaction(conn):
        conn.execute("INSERT INTO annotation_requests(id,run_id) VALUES (?,?)", (request_id, run["id"]))
    if engine == "bi_jros":
        return bi_jros.execute(conn, settings, run)
    if engine == "retrieval_label_transfer_v1":
        return workflow.execute(conn, settings, run["id"])
    case = load_case(case_id)
    cfg = svc._cfg_case(settings, case_id, conn)
    plane = cfg["plane"]
    masks = {i: np.zeros(case.slice_hw(plane), np.uint8) for i in range(n_slices(case.image.shape, plane))}
    lv = svc._store_label(conn, case_id, plane, "auto_candidate", "pending", "medsam_interactive_v1", masks,
                          "teacher", "逐片辅助标注；未处理切片为空，不代表阴性。只有框选后才运行模型。", None, "generate")
    steps = run["steps"]
    steps[1] = {"skill": "interactive_segmentation", "status": "waiting", "detail": "影像已打开，等待框选；尚未运行分割"}
    with db.transaction(conn):
        conn.execute("UPDATE annotation_runs SET status='awaiting_review',label_version_id=?,steps_json=? WHERE id=?",
                     (lv, json.dumps(steps, ensure_ascii=False), run["id"]))
    return workflow.get_run(conn, run["id"])
