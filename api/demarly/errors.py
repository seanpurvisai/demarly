"""One JSON error shape for every route.

    {"error": {"code": "not_found", "message": "Link not found", "details": {...}, "request_id": "req_..."}}

`details` and `request_id` are present only when there is something to say. Raise `ApiError` (or one
of the helpers) from routers and services; anything else becomes a 500 with code `internal_error`
(produced by `RequestContextMiddleware` in `demarly.main`, so it also carries CORS headers).
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic_core import to_jsonable_python
from starlette.exceptions import HTTPException as StarletteHTTPException

_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    501: "not_implemented",
    502: "bad_gateway",
    503: "unavailable",
}


class ApiError(Exception):
    """An error with an HTTP status, a stable machine code and a message safe to show the user."""

    status_code: int = 400
    code: str = "bad_request"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.code = code or (_STATUS_CODES.get(self.status_code, "error") if status_code else self.code)
        self.details = details
        self.headers = headers

    def to_body(self, request_id: str | None = None) -> dict[str, Any]:
        return error_body(self.code, self.message, details=self.details, request_id=request_id)


class BadRequest(ApiError):
    status_code = 400
    code = "bad_request"


class Unauthorized(ApiError):
    status_code = 401
    code = "unauthorized"


class Forbidden(ApiError):
    status_code = 403
    code = "forbidden"


class NotFound(ApiError):
    status_code = 404
    code = "not_found"


class Conflict(ApiError):
    status_code = 409
    code = "conflict"


class Unavailable(ApiError):
    status_code = 503
    code = "unavailable"


def error_body(code: str, message: str, *, details: Any = None, request_id: str | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = to_jsonable_python(details, fallback=str)
    if request_id:
        error["request_id"] = request_id
    return {"error": error}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


async def _handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(exc.to_body(_request_id(request)), status_code=exc.status_code, headers=exc.headers)


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _STATUS_CODES.get(exc.status_code, "error")
    message = exc.detail if isinstance(exc.detail, str) else code.replace("_", " ").capitalize()
    details = None if isinstance(exc.detail, str) else exc.detail
    return JSONResponse(
        error_body(code, message, details=details, request_id=_request_id(request)),
        status_code=exc.status_code,
        headers=getattr(exc, "headers", None),
    )


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    issues = [
        {"loc": [str(part) for part in err.get("loc", ())], "message": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    first = issues[0] if issues else None
    message = "Request validation failed"
    if first:
        where = ".".join(p for p in first["loc"] if p not in ("body", "query", "path"))
        message = f"{where}: {first['message']}" if where else first["message"]
    return JSONResponse(
        error_body("validation_error", message, details={"issues": issues}, request_id=_request_id(request)),
        status_code=422,
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _handle_api_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _handle_validation_error)  # type: ignore[arg-type]
