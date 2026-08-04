from __future__ import annotations

import logging
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from typing import Iterable

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from web_api import ApiHandler, DB, WEB_SETTINGS


LOGGER = logging.getLogger("gst_api")
MAX_REQUEST_BYTES = 2_000_000
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "server",
    "date",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if WEB_SETTINGS.production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


app = FastAPI(
    title="GST Billing SaaS API",
    description="Tenant-isolated GST billing, licensing, ledger, reports and agent API.",
    version="1.0.0",
    docs_url=None if WEB_SETTINGS.production else "/docs",
    redoc_url=None,
    openapi_url=None if WEB_SETTINGS.production else "/openapi.json",
)
app.add_middleware(SecurityHeadersMiddleware)


def _message_headers(headers: Iterable[tuple[str, str]], body_length: int) -> Message:
    message = Message()
    for name, value in headers:
        if name.lower() not in HOP_BY_HOP_HEADERS and name.lower() != "content-length":
            message[name] = value
    message["Content-Length"] = str(body_length)
    return message


def _parse_legacy_response(raw: bytes) -> tuple[int, dict[str, str], bytes]:
    header_block, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise RuntimeError("The API compatibility handler returned an invalid response.")
    lines = header_block.decode("latin-1").split("\r\n")
    status_parts = lines[0].split(" ", 2)
    if len(status_parts) < 2 or not status_parts[1].isdigit():
        raise RuntimeError("The API compatibility handler returned an invalid status.")
    response_headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        name, value = line.split(":", 1)
        if name.lower() not in HOP_BY_HOP_HEADERS and name.lower() != "content-length":
            response_headers[name.strip()] = value.strip()
    return int(status_parts[1]), response_headers, body


def _dispatch_legacy_request(
    method: str,
    target: str,
    headers: list[tuple[str, str]],
    body: bytes,
    client_host: str,
) -> tuple[int, dict[str, str], bytes]:
    """Run the established synchronous API surface behind the FastAPI server."""

    handler = object.__new__(ApiHandler)
    handler.rfile = BytesIO(body)
    handler.wfile = BytesIO()
    handler.headers = _message_headers(headers, len(body))
    handler.path = target
    handler.command = method
    handler.request_version = "HTTP/1.1"
    handler.requestline = f"{method} {target} HTTP/1.1"
    handler.client_address = (client_host[:64], 0)
    handler.server = SimpleNamespace(server_name="fastapi", server_port=8000)
    handler.close_connection = True
    handler._headers_buffer = []

    if method == "OPTIONS":
        handler.do_OPTIONS()
    else:
        handler._dispatch(method)
    return _parse_legacy_response(handler.wfile.getvalue())


async def _bounded_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_REQUEST_BYTES:
                raise ValueError("Request is too large.")
        except ValueError as exc:
            if str(exc) == "Request is too large.":
                raise
            raise ValueError("Content-Length must be a valid integer.") from exc

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_REQUEST_BYTES:
            raise ValueError("Request is too large.")
    return bytes(body)


def _database_ready() -> bool:
    if DB.engine is None:
        return False
    with DB.engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return True


@app.get("/", include_in_schema=False)
async def root() -> dict[str, str]:
    return {"service": "GST Billing SaaS API", "status": "running"}


@app.get("/api/live", include_in_schema=False)
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/health", include_in_schema=False)
async def health() -> Response:
    try:
        ready = await run_in_threadpool(_database_ready)
    except Exception as exc:
        LOGGER.error("Database readiness check failed: %s", type(exc).__name__)
        ready = False
    if not ready:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})


@app.api_route(
    "/api/{api_path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def established_api(api_path: str, request: Request) -> Response:
    try:
        body = await _bounded_body(request)
    except ValueError as exc:
        status = 413 if str(exc) == "Request is too large." else 400
        return JSONResponse({"error": str(exc)}, status_code=status)

    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    client_host = request.client.host if request.client else "unknown"

    try:
        status, headers, payload = await run_in_threadpool(
            _dispatch_legacy_request,
            request.method,
            target,
            list(request.headers.items()),
            body,
            client_host,
        )
    except Exception as exc:
        LOGGER.exception("Unhandled compatibility dispatch error: %s", type(exc).__name__)
        return JSONResponse(
            {"error": "The operation could not be completed."}, status_code=500
        )
    return Response(content=payload, status_code=status, headers=headers)
