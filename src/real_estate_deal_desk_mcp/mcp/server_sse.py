"""FastAPI + Starlette SSE MCP server with timing-safe auth and 10MB body guard."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import signal
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from real_estate_deal_desk_mcp import __version__
from real_estate_deal_desk_mcp.config import Settings, get_settings
from real_estate_deal_desk_mcp.mcp.protocol import (
    MCP_PROTOCOL_VERSION,
    MCPProtocolHandler,
    jsonrpc_error,
)
from real_estate_deal_desk_mcp.observability import configure_logging


class _PayloadTooLargeError(Exception):
    """Internal sentinel raised when streaming request body exceeds max_bytes."""


class MaxBodySizeMiddleware:
    """Pure ASGI dual-layer body-size guard (Content-Length + streaming chunk counter)."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        for header_name, header_value in scope.get("headers", ()):
            if header_name.lower() == b"content-length":
                try:
                    if int(header_value.decode("ascii")) > self._max_bytes:
                        resp = JSONResponse(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            content={"detail": "Payload exceeds 10MB limit."},
                        )
                        await resp(scope, receive, send)
                        return
                except (UnicodeDecodeError, ValueError):
                    resp = JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header."},
                    )
                    await resp(scope, receive, send)
                    return

        received = 0

        async def bounded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                body_chunk = message.get("body", b"")
                if isinstance(body_chunk, (bytes, bytearray)):
                    received += len(body_chunk)
                    if received > self._max_bytes:
                        raise _PayloadTooLargeError()
            return message

        try:
            await self._app(scope, bounded_receive, send)
        except _PayloadTooLargeError:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Streaming payload exceeds 10MB limit."},
            )
            await resp(scope, receive, send)


def verify_api_key(request: Request, settings: Settings) -> None:
    """Validate API key in constant time; fail closed when auth is required."""
    auth_required = settings.environment == "production" or settings.require_auth
    configured_key = settings.mcp_api_key

    if not auth_required and not configured_key:
        return

    if not configured_key or Settings._is_placeholder_secret(configured_key):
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
    handler = MCPProtocolHandler(settings=active_settings)
    max_bytes = active_settings.max_payload_size_bytes

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        drain_event = asyncio.Event()
        app.state.drain_event = drain_event
        app.state.active_sse_streams = 0
        app.state.protocol_handler = handler

        previous_handlers: dict[signal.Signals, object] = {}
        if threading.current_thread() is threading.main_thread():
            loop = asyncio.get_running_loop()

            def _trigger_drain(signum: int, _frame: object) -> None:
                loop.call_soon_threadsafe(drain_event.set)

            for sig in (signal.SIGINT, signal.SIGTERM):
                with contextlib.suppress(ValueError, OSError, RuntimeError):
                    previous_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _trigger_drain)

        try:
            yield
        finally:
            drain_event.set()
            for _ in range(10):
                if app.state.active_sse_streams <= 0:
                    break
                await asyncio.sleep(0.02)
            await asyncio.to_thread(handler.ledger.checkpoint, "TRUNCATE")
            handler.telemetry.shutdown()

            if threading.current_thread() is threading.main_thread():
                for sig, prev in previous_handlers.items():
                    with contextlib.suppress(ValueError, OSError, RuntimeError):
                        signal.signal(sig, prev)  # type: ignore[arg-type]

    app = FastAPI(
        title="Real Estate Deal Desk MCP",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.drain_event = asyncio.Event()
    app.state.active_sse_streams = 0
    app.state.protocol_handler = handler
    app.add_middleware(MaxBodySizeMiddleware, max_bytes=max_bytes)

    @app.get("/health")
    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "environment": active_settings.environment}

    @app.get("/ready")
    @app.get("/v1/ready")
    async def ready(response: Response) -> dict[str, str]:
        if app.state.drain_event.is_set():
            response.status_code = 503
            return {"status": "draining", "environment": active_settings.environment}
        return {"status": "ready", "environment": active_settings.environment}

    @app.get("/sse")
    @app.get("/v1/sse")
    async def sse_endpoint(request: Request) -> StreamingResponse:
        verify_api_key(request, active_settings)
        messages_path = "/v1/messages" if request.url.path.startswith("/v1/") else "/messages"
        drain_event: asyncio.Event = app.state.drain_event

        async def event_stream() -> AsyncIterator[str]:
            app.state.active_sse_streams += 1
            try:
                yield f"event: endpoint\ndata: {messages_path}\n\n"
                ready_payload = json.dumps(
                    {"status": "sse_ready", "protocolVersion": MCP_PROTOCOL_VERSION}
                )
                yield f"event: ready\ndata: {ready_payload}\n\n"

                while not drain_event.is_set():
                    if await request.is_disconnected():
                        break
                    try:
                        await asyncio.wait_for(drain_event.wait(), timeout=0.1)
                    except TimeoutError:
                        continue
            finally:
                app.state.active_sse_streams = max(0, app.state.active_sse_streams - 1)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/messages")
    @app.post("/v1/messages")
    async def messages_endpoint(request: Request) -> Response:
        verify_api_key(request, active_settings)
        raw_body = await request.body()
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content=jsonrpc_error(None, -32700, f"Parse error: {exc}"),
            )

        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content=jsonrpc_error(None, -32600, "Invalid JSON-RPC request object."),
            )

        response = await handler.handle_request_async(payload)
        if response is None:
            return Response(status_code=status.HTTP_202_ACCEPTED)
        return JSONResponse(content=response)

    return app


__all__ = ["MaxBodySizeMiddleware", "create_app", "verify_api_key"]
