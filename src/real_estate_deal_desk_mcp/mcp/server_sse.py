"""FastAPI + Starlette SSE MCP server with timing-safe auth and 10MB body guard."""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from real_estate_deal_desk_mcp.config import Settings, get_settings
from real_estate_deal_desk_mcp.observability import configure_logging


class _PayloadTooLargeError(Exception):
    """Internal sentinel raised when streaming request body exceeds max_bytes."""


def verify_api_key(request: Request, settings: Settings) -> None:
    """Validate API key in constant time; fail closed when auth is required."""
    auth_required = settings.environment == "production" or settings.require_auth
    configured_key = settings.mcp_api_key

    if not auth_required and not configured_key:
        return

    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MCP_API_KEY is not configured.",
        )

    candidate = ""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
    elif "x-api-key" in request.headers:
        candidate = request.headers["x-api-key"].strip()
    elif "apiKey" in request.query_params:
        candidate = request.query_params["apiKey"].strip()

    if not candidate or not hmac.compare_digest(candidate, configured_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key.",
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI SSE MCP application."""
    active_settings = settings or get_settings()
    configure_logging()
    app = FastAPI(title="Real Estate Deal Desk MCP", version="0.1.0")
    max_bytes = active_settings.max_payload_size_bytes

    @app.middleware("http")
    async def enforce_max_body_size(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Payload exceeds 10MB limit."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )

        received = 0
        original_receive = request._receive

        async def bounded_receive() -> dict[str, object]:
            nonlocal received
            message = await original_receive()
            if message.get("type") == "http.request":
                body_chunk = message.get("body", b"")
                if isinstance(body_chunk, (bytes, bytearray)):
                    received += len(body_chunk)
                    if received > max_bytes:
                        raise _PayloadTooLargeError()
            return message  # type: ignore[return-value]

        request._receive = bounded_receive
        try:
            return await call_next(request)
        except _PayloadTooLargeError:
            return JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Streaming payload exceeds 10MB limit."},
            )

    @app.get("/health")
    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "environment": active_settings.environment}

    @app.get("/sse")
    @app.get("/v1/sse")
    async def sse_endpoint(request: Request) -> dict[str, str]:
        verify_api_key(request, active_settings)
        return {"status": "sse_ready", "protocolVersion": "2024-11-05"}

    @app.post("/messages")
    @app.post("/v1/messages")
    async def messages_endpoint(request: Request) -> dict[str, str]:
        verify_api_key(request, active_settings)
        return {"status": "accepted"}

    return app
