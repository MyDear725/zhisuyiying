"""Serve the team's shared contract for the mounted operations in collaboration mode."""
import json

from ..config import PROJECT_ROOT


def round_one(routes):
    spec = json.loads((PROJECT_ROOT / "contracts/collab/v1/openapi.json").read_text(encoding="utf-8"))
    implemented = {(r.path, m.lower(), r.operation_id) for r in routes for m in r.methods}
    paths = {}
    for path, verbs in spec["paths"].items():
        for verb, op in verbs.items():
            if (path, verb, op["operationId"]) in implemented:
                op.pop("x-mock", None)
                paths.setdefault(path, {})[verb] = op
    spec["paths"] = paths
    spec["servers"] = [{"url": "/"}]
    spec["info"]["description"] = "首轮协作后端。登录后将 access_token 填入 Authorize。"
    # Keep schemas reachable from the mounted routes and their shared error responses.
    schemas = spec["components"]["schemas"]
    used = {}

    def include(value):
        if isinstance(value, dict):
            ref = value.get("$ref", "")
            if ref.startswith("#/components/schemas/"):
                key = ref.split("/")[-1]
                if key not in used:
                    used[key] = schemas[key]
                    include(used[key])
            for nested in value.values():
                include(nested)
        elif isinstance(value, list):
            for item in value:
                include(item)

    include(paths)
    include(spec["components"]["responses"])
    spec["components"]["schemas"] = used
    return spec
