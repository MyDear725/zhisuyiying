"""One assistant, explicitly separated from segmentation engines."""
import json
import os
import threading
import re

import httpx
import numpy as np

from . import db, services as svc, workflow, bi_jros
from . import datasets as dsm
from .imaging import n_slices
from .model_runtime import status as model_status
from .store import load_case


def capabilities():
    llm = bool(os.environ.get("ZSYY_AGENT_BASE_URL") and os.environ.get("ZSYY_AGENT_MODEL"))
    return {"assistants": [
        {"id": "local", "name": "本地标注助手", "available": True, "description": "自动打开标注工具、保存进度并引导复核；无需联网。"},
        {"id": "llm", "name": "大模型助手", "available": llm, "description": "可配置兼容接口；提供文字操作建议；分割仍由下方工具执行。"}],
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
        "select_box": ("帮我画", "帮我勾画", "帮我分割", "开始分割", "开始框选", "重新框选", "AI框选", "自动分割"),
        "select_brush": ("我要修正", "修正轮廓", "帮我修正", "切换画笔", "用画笔", "画笔"),
        "select_eraser": ("切换橡皮", "用橡皮", "橡皮", "擦掉多余部分"),
        "save_draft": ("保存", "保存草稿", "帮我保存", "保存一下", "暂存"),
        "review_finish": ("完成", "完成标注", "确认完成", "画好了", "完成这次标注"),
    }
    return next((name for name, phrases in commands.items() if text in phrases), None)


def advise(message, assistant_id):
    action = command_action(message)
    if action:
        return {"reply": "请在标注工作台执行此操作；工作台会显示实际执行结果。", "action": action,
                "assistant": "local", "uses_llm": False}
    if assistant_id == "local":
        return {"reply": "我会先打开你选的影像。用框选工具圈出目标，MedSAM会生成这一片的轮廓；你可以用画笔修正，满意后完成标注。", "assistant": "local", "uses_llm": False}
    if not capabilities()["assistants"][1]["available"]:
        raise svc.ServiceError(409, "尚未配置大模型服务，请先使用本地助手")
    # Text only: no image pixels, target segmentation, file paths or credentials in prompts.
    base = os.environ["ZSYY_AGENT_BASE_URL"].rstrip("/")
    headers = {}
    if os.environ.get("ZSYY_AGENT_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["ZSYY_AGENT_API_KEY"]
    try:
        response = httpx.post(base + "/chat/completions", headers=headers, timeout=30,
                              json={"model": os.environ["ZSYY_AGENT_MODEL"], "temperature": 0,
                                    "messages": [{"role": "system", "content": "你是医学影像标注流程助手。只解释如何框选、画笔修正、保存和复核，不给诊断、不声称已处理影像。回复不超过150字。"},
                                                 {"role": "user", "content": message}]})
        response.raise_for_status()
        reply = response.json()["choices"][0]["message"]["content"]
        if not isinstance(reply, str):
            raise ValueError("invalid response")
        return {"reply": reply[:2000], "assistant": "llm", "uses_llm": True}
    except (httpx.HTTPError, KeyError, ValueError, IndexError) as exc:
        raise svc.ServiceError(503, "大模型暂时不可用；可切换本地助手继续标注，不会假装已调用成功。") from exc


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
