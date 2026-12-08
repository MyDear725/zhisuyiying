"""Validate model edit instructions and execute bounded, reviewable pixel changes."""
import base64
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from scipy import ndimage as ndi


class EditPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["refine", "expand", "shrink", "delete_component", "apply_regions"]
    bbox: list[int] = Field(min_length=4, max_length=4)
    component_ids: list[str] = Field(default_factory=list, max_length=24)
    region_ids: list[str] = Field(default_factory=list, max_length=12)
    radius_px: int | None = Field(default=None, ge=1, le=3)
    direction: Literal["all", "left", "right", "top", "bottom"] = "all"
    reason: str = Field(min_length=1, max_length=500)


def components(target, box):
    labels, _ = ndi.label(target, np.ones((3, 3), bool))
    x, y, u, v = box
    objects = ndi.find_objects(labels)
    catalog = []
    for value in np.unique(labels[y:v, x:u]):
        if not value:
            continue
        rows, cols = objects[value - 1]
        catalog.append({"component_id": f"C{value}",
                        "bbox": [cols.start, rows.start, cols.stop, rows.stop],
                        "pixels": int(np.count_nonzero(labels[rows, cols] == value)),
                        "contained": cols.start >= x and rows.start >= y and cols.stop <= u and rows.stop <= v})
    return labels, catalog[:24]


def inside(inner, outer):
    x, y, u, v = inner
    a, b, c, d = outer
    return a <= x < u <= c and b <= y < v <= d


def validate_plan(raw, action, box, shape, catalog, regions):
    if action == "none":
        if raw is not None:
            raise ValueError("回复表示无需修改，但同时包含修改指令，请明确操作后再发送。")
        return None
    if box is None:
        raise ValueError("请先框选要修改的位置，再发送给模型定位；本次未生成修改。")
    try:
        plan = EditPlan.model_validate(raw)
    except ValidationError as exc:
        raise ValueError("模型未提供完整、有效的操作范围和执行参数，请明确位置与修改幅度后重试。") from exc
    if not inside(plan.bbox, [0, 0, shape[1], shape[0]]) or not inside(plan.bbox, box):
        raise ValueError("模型指定范围超出本次选框，本次不扩大范围或执行修改。")
    allowed = {"refine": ("add", "remove", "reshape"), "expand": ("widen",),
               "shrink": ("remove",), "delete_component": ("remove_component",),
               "apply_regions": ("add", "remove", "reshape")}
    if action not in allowed[plan.operation]:
        raise ValueError("模型的操作类型与执行指令不一致，本次未生成修改。")
    boundary = plan.operation in ("expand", "shrink")
    if boundary != (plan.radius_px is not None) or (not boundary and plan.direction != "all"):
        raise ValueError("加宽或收窄需要明确 1–3 像素的幅度；其他操作不能附带边界参数。")
    by_component = {c["component_id"]: c for c in catalog}
    if len(set(plan.component_ids)) != len(plan.component_ids) or any(c not in by_component for c in plan.component_ids):
        raise ValueError("模型选择的标注块编号不存在，请重新定位。")
    if plan.operation == "delete_component":
        if not plan.component_ids:
            raise ValueError("整块删除必须明确指定标注块编号，不能自动选择附近区域。")
        if any(not inside(by_component[c]["bbox"], plan.bbox) for c in plan.component_ids):
            raise ValueError("所选标注块延伸到执行范围外，本次保留整块，不改成局部擦除。")
    elif not boundary and plan.component_ids:
        raise ValueError("这项操作不支持标注块参数，请模型明确操作。")
    if plan.operation == "apply_regions":
        by_region = {r["region_id"]: r for r in regions}
        if not plan.region_ids or len(set(plan.region_ids)) != len(plan.region_ids):
            raise ValueError("请明确选择需要应用的候选区域编号。")
        for rid in plan.region_ids:
            if rid not in by_region or not inside(by_region[rid]["bbox"], plan.bbox):
                raise ValueError("模型指定的候选不存在或超出执行范围。")
            if action != "reshape" and by_region[rid]["action"] != action:
                raise ValueError("候选的增删方向与模型指令不一致，本次不替换操作。")
    elif plan.region_ids:
        raise ValueError("只有应用已有候选时才能指定候选区域编号。")
    return plan.model_dump()


def decode_region(region, key, shape):
    x, y, u, v = region["bbox"]
    patch = np.frombuffer(base64.b64decode(region[key], validate=True), np.uint8).reshape(v-y, u-x)
    out = np.zeros(shape, bool)
    out[y:v, x:u] = patch != 0
    return out


def encode(mask):
    return base64.b64encode(mask.astype(np.uint8).tobytes()).decode("ascii")


def execute_plan(plan, action, context, images, regions):
    """No writes and no provider calls. No replacement of an unsupported instruction."""
    old = np.asarray(images["target_mask"], bool)
    image = images["image"]
    x, y, u, v = plan["bbox"]
    scope = np.zeros(old.shape, bool)
    scope[y:v, x:u] = True
    protected = np.asarray(images["protected_mask"], bool)
    permitted = scope & ~protected & np.isfinite(image) & images["label_coverage"]
    added = np.zeros_like(old)
    removed = np.zeros_like(old)
    operation = plan["operation"]
    source = old
    if plan["component_ids"]:
        labels, _ = components(old, context["box"])
        source = np.isin(labels, [int(c[1:]) for c in plan["component_ids"]])
    local_reason = ""
    if operation in ("expand", "shrink"):
        radius = plan["radius_px"]
        direction = plan["direction"]
        if direction == "all":
            modified = (ndi.binary_dilation(source, iterations=radius) if operation == "expand"
                        else ndi.binary_erosion(source, iterations=radius, border_value=1))
        else:
            dx, dy = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}[direction]
            modified = source.copy()
            for step in range(1, radius + 1):
                sign = 1 if operation == "expand" else -1
                shifted = ndi.shift(source, (sign*dy*step, sign*dx*step), order=0,
                                    mode="constant", cval=0 if operation == "expand" else 1)
                modified = modified | shifted if operation == "expand" else modified & shifted
        added = modified & ~old if operation == "expand" else added
        removed = source & ~modified if operation == "shrink" else removed
    elif operation == "delete_component":
        if np.any(source & ~permitted):
            raise ValueError("指定标注块包含受保护、未覆盖或范围外像素，无法完整删除；本次保留原样。")
        removed = source
    elif operation == "apply_regions":
        for region in regions:
            if region["region_id"] in plan["region_ids"]:
                added |= decode_region(region, "add_mask", old.shape)
                removed |= decode_region(region, "remove_mask", old.shape)
    else:
        from . import propose
        proposal = propose({**context, "box": plan["bbox"], "mode": "local", "intent": action}, images)
        local_reason = proposal["reason"]
        for region in proposal["regions"]:
            added |= decode_region(region, "add_mask", old.shape)
            removed |= decode_region(region, "remove_mask", old.shape)
    added &= ~old & scope
    removed &= old & scope
    # Assert the execution direction; never turn a removal request into a reshape.
    if action in ("remove", "remove_component") and added.any() or action in ("add", "widen") and removed.any():
        raise ValueError("本地结果违反指定的增删方向，已拒绝生成此预览。")
    blocked = (added | removed) & ~permitted
    added &= permitted
    removed &= permitted
    packets = []
    labels, _ = ndi.label(added | removed, np.ones((3, 3), bool))
    for index, patch in enumerate(ndi.find_objects(labels), 1):
        if patch is None:
            continue
        member = labels[patch] == index
        a, r = added[patch] & member, removed[patch] & member
        rows, cols = patch
        packets.append(dict(region_id=f"plan-{index}", bbox=[cols.start, rows.start, cols.stop, rows.stop],
                            action="reshape" if a.any() and r.any() else "add" if a.any() else "remove",
                            status="needs_review", add_mask=encode(a), remove_mask=encode(r),
                            conflict_mask=encode(np.zeros_like(a)), added_pixels=int(a.sum()), removed_pixels=int(r.sum()),
                            conflict_pixels=0, reason=plan["reason"]))
    count_add, count_remove = int(added.sum()), int(removed.sum())
    status = "preview_ready" if packets else "no_change"
    reason = (f"按模型指定范围生成预览：新增 {count_add}、移除 {count_remove} 像素，尚未保存。" if packets else
              "指定范围内没有产生可执行修改；没有替换操作或扩大范围。" + local_reason)
    if blocked.any():
        reason += f"另有 {int(blocked.sum())} 个像素受保护或未覆盖，已保留。"
    receipt = dict(tool="model_edit_plan", operation=operation, action=action, status=status,
                   bbox=plan["bbox"], direction=plan["direction"], radius_px=plan["radius_px"],
                   component_ids=plan["component_ids"], region_ids=plan["region_ids"],
                   added_pixels=count_add, removed_pixels=count_remove, blocked_pixels=int(blocked.sum()))
    return dict(status="needs_review" if packets else "abstained", reason=reason,
                run_mode="model_plan", mode="local", requested_mode="local", regions=packets,
                slice_context={**context["slice_context"], "roi":{"box_xyxy":plan["bbox"],
                    "covered_pixels":int(permitted.sum()), "draft_label_counts":{}, "scope":"selected_channel",
                    "edit_goal":action if action in ("widen", "remove_component") else None}},
                evidence=[], citations=[], views_used=["current_image", "saved_label"],
                tool_receipts=[receipt], execution=receipt, model_plan=plan, unchanged_available=True)
