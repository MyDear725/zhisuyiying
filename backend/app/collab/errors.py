"""Errors in the v1 envelope. Never include request contents in validation errors."""
from typing import NoReturn
from uuid import uuid4

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from ..services import ServiceError


class CollabError(Exception):
    def __init__(self, status, code, detail, **info):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.info = info


def fail(status, code, detail, **info) -> NoReturn:
    raise CollabError(status, code, detail, **info)


def require_access(allowed):
    if not allowed:
        fail(403, "FORBIDDEN", "当前身份或处理阶段不允许此操作")


def not_found() -> NoReturn:
    fail(404, "NOT_FOUND", "记录不存在或不可见")


class CollabRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            def error(status, code, detail, **info):
                rid = getattr(request.state, "collab_request_id", None) or uuid4().hex
                return JSONResponse(dict(code=code, detail=detail, request_id=rid, **info),
                                    status_code=status)

            try:
                response = await handler(request)
            except CollabError as exc:
                response = error(exc.status, exc.code, exc.detail, **exc.info)
            except RequestValidationError as exc:
                fields = {str(x) for item in exc.errors() for x in item["loc"]}
                if fields.intersection({"location", "bbox", "box", "plane", "slice_index", "label_value",
                                        "manual_add", "manual_remove"}):
                    response = error(422, "INVALID_REGION", "请检查切面、片号、类别和选区")
                else:
                    response = error(422, "INVALID_REQUEST", "请求字段不符合协作协议")
            except ServiceError as exc:
                code = {404: "NOT_FOUND", 409: "INVALID_STATE", 503: "MODEL_UNAVAILABLE"}
                response = error(exc.status, code.get(exc.status, "INVALID_REQUEST"), exc.message)
            except FileNotFoundError:
                response = error(404, "NOT_FOUND", "病例影像暂不可用")
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return handle
