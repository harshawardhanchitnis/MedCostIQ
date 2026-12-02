"""RFC 7807 problem+json error model and handlers."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

PROBLEM_JSON = "application/problem+json"
log = structlog.get_logger("medcostiq.errors")

_TITLES = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


class AppError(Exception):
    """Domain error rendered as RFC 7807 problem details."""

    def __init__(self, status: int, detail: str, *, title: str | None = None, code: str | None = None,
                 errors: list[dict[str, Any]] | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.title = title or _TITLES.get(status, "Error")
        self.code = code or self.title.lower().replace(" ", "-")
        self.errors = errors
        self.headers = headers


def not_found(what: str) -> AppError:
    return AppError(404, f"{what} not found", code="not-found")


def market_mismatch(detail: str) -> AppError:
    return AppError(422, detail, title="Market mismatch", code="market-mismatch")


def problem_response(request: Request, status: int, title: str, detail: str, code: str,
                     errors: list[dict[str, Any]] | None = None, headers: dict[str, str] | None = None) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"https://medcostiq.dev/problems/{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "instance": str(request.url.path),
    }
    rid = getattr(request.state, "request_id", None)
    if rid:
        body["request_id"] = rid
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


def _clean_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    out = []
    for e in exc.errors():
        out.append({"loc": [str(x) for x in e.get("loc", ())], "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))})
    return out


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return problem_response(request, exc.status, exc.title, exc.detail, exc.code, exc.errors, exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        title = _TITLES.get(exc.status_code, "Error")
        return problem_response(request, exc.status_code, title, str(exc.detail), title.lower().replace(" ", "-"),
                                headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return problem_response(request, 422, "Validation failed", "Request body or parameters failed validation",
                                "validation-error", _clean_validation_errors(exc))

    @app.exception_handler(PoolTimeoutError)
    async def _pool_timeout(request: Request, exc: PoolTimeoutError) -> JSONResponse:
        # every pooled connection is busy for longer than pool_timeout: fail fast instead of hanging the request
        log.warning("database_pool_timeout", path=str(request.url.path))
        return problem_response(request, 503, "Service Unavailable", "The database is busy; please retry shortly",
                                "database-busy", headers={"Retry-After": "2"})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover - safety net
        log.exception("unhandled_error", path=str(request.url.path))
        return internal_error_response(request)


def internal_error_response(request: Request) -> JSONResponse:
    return problem_response(request, 500, "Internal Server Error", "An unexpected error occurred", "internal-error")


class UnhandledErrorMiddleware:
    """Turn unexpected exceptions into the RFC 7807 500 response *inside* the middleware stack.

    Starlette sends responses for unhandled exceptions from its outermost ``ServerErrorMiddleware``, which bypasses
    every user middleware, so 500s would lack the request id, security headers and CORS headers. Installed as the
    innermost middleware, the 500 produced here flows back out through CORS, security headers and request context.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception:
            if started:  # headers already sent: nothing sensible left to do but let the server log it
                raise
            request = StarletteRequest(scope, receive)
            log.exception("unhandled_error", path=str(request.url.path))
            await internal_error_response(request)(scope, receive, send)
