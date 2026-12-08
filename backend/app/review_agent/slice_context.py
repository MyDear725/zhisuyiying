"""Describe the selected structure using the registered task and image geometry."""


def describe_slice(task, value, plane, index, total=None, *, dataset_id=None, method_id=None):
    name = task.get("labels", {}).get(str(value))
    source = "task_catalog"
    if not name or name == f"原始标签 {value}":
        name, source = None, "unmapped"
    # The local training dictionary is documented in docs/13_逐类修正与单助手演示说明.txt.
    # Its names are scoped to this derived OASIS protocol and the matching decoder.
    if (task.get("label_schema_id") == "oasis_local_v1" and dataset_id == "oasis_local"
            and method_id in {"bi_jros_direct", "bi_jros_native_scores"} and value in {11, 22, 33}):
        name = {11: "大脑白质", 22: "大脑皮层", 33: "侧脑室"}[value]
        source = "local_training_dictionary"
    return {
        "task_name": task.get("name"), "modality": task.get("modality"),
        "plane": plane, "slice_number": index + 1 if index is not None else None, "slice_count": total,
        "label_value": value, "target_name": name, "name_source": source,
    }
