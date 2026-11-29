"""OpenTelemetry observability, structured logging, and API key redaction filter."""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TextIO

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Status, StatusCode
from opentelemetry.util.types import AttributeValue

_API_KEY_RE = re.compile(r"(apiKey=)[^&\s\"']+", flags=re.IGNORECASE)


class SensitiveQueryParamFilter(logging.Filter):
    """Redact ?apiKey=... query parameters from access and application logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _API_KEY_RE.sub(r"\1***", record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    _API_KEY_RE.sub(r"\1***", arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: _API_KEY_RE.sub(r"\1***", v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(stream: TextIO | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure stderr logging with SensitiveQueryParamFilter."""
    target_stream = stream or sys.stderr
    logger = logging.getLogger("real_estate_deal_desk_mcp")
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler(target_stream)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(SensitiveQueryParamFilter())
        logger.addHandler(handler)

    uvicorn_access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, SensitiveQueryParamFilter) for f in uvicorn_access.filters):
        uvicorn_access.addFilter(SensitiveQueryParamFilter())

    return logger


class TelemetryManager:
    """Manages OpenTelemetry TracerProvider, MeterProvider, spans, and metric counters."""

    def __init__(self, *, register_global: bool = False) -> None:
        self._tracer_provider = TracerProvider()
        self._meter_provider = MeterProvider()
        self._is_shutdown = False
        self._lock = threading.Lock()
        if register_global:
            trace.set_tracer_provider(self._tracer_provider)
            metrics.set_meter_provider(self._meter_provider)

        self._tracer = self._tracer_provider.get_tracer("real_estate_deal_desk_mcp")
        self._meter = self._meter_provider.get_meter("real_estate_deal_desk_mcp")

        self.operation_calls_total = self._meter.create_counter(
            name="dealdesk.operation.calls",
            unit="1",
            description="Total critical operations executed.",
        )
        self.operation_errors_total = self._meter.create_counter(
            name="dealdesk.operation.errors",
            unit="1",
            description="Total critical operation errors.",
        )
        self.operation_latency_ms = self._meter.create_histogram(
            name="dealdesk.operation.latency_ms",
            unit="ms",
            description="Critical operation latency in milliseconds.",
        )
        self.rag_searches_total = self._meter.create_counter(
            name="dealdesk.rag.searches",
            unit="1",
            description="Total Hybrid RAG searches executed.",
        )
        self.heuristics_evaluations_total = self._meter.create_counter(
            name="dealdesk.heuristics.evaluations",
            unit="1",
            description="Total deterministic heuristics evaluations.",
        )
        self.guardrail_quarantines_total = self._meter.create_counter(
            name="dealdesk.guardrails.quarantines",
            unit="1",
            description="Total deal actions quarantined by GuardrailEngine.",
        )
        self.guardrail_plans_signed_total = self._meter.create_counter(
            name="dealdesk.guardrails.plans_signed",
            unit="1",
            description="Total deal brief plans signed by GuardrailEngine.",
        )
        self.ledger_writes_total = self._meter.create_counter(
            name="dealdesk.ledger.writes",
            unit="1",
            description="Total audit ledger write mutations.",
        )
        self.mcp_requests_total = self._meter.create_counter(
            name="dealdesk.mcp.requests",
            unit="1",
            description="Total MCP JSON-RPC requests handled.",
        )

    @property
    def tracer(self) -> trace.Tracer:
        """Return application OpenTelemetry tracer."""
        return self._tracer

    @property
    def meter(self) -> metrics.Meter:
        """Return application OpenTelemetry meter."""
        return self._meter

    @property
    def is_shutdown(self) -> bool:
        """Return True if providers have been shut down."""
        return self._is_shutdown

    @contextmanager
    def trace_span(
        self,
        name: str,
        attributes: Mapping[str, AttributeValue] | None = None,
    ) -> Iterator[trace.Span]:
        """Trace an operation span, record latency in ms, and increment call/error counters."""
        start = time.perf_counter()
        with self._tracer.start_as_current_span(name) as span:
            if attributes:
                for key, value in attributes.items():
                    span.set_attribute(key, value)
            try:
                yield span
                span.set_status(Status(StatusCode.OK))
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                self.operation_errors_total.add(1, {"operation": name})
                raise
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                self.operation_calls_total.add(1, {"operation": name})
                self.operation_latency_ms.record(elapsed_ms, {"operation": name})

    def shutdown(self) -> None:
        """Deterministically shut down OpenTelemetry providers to avoid resource leaks."""
        with self._lock:
            if self._is_shutdown:
                return
            self._is_shutdown = True
            self._tracer_provider.shutdown()
            self._meter_provider.shutdown()


_DEFAULT_TELEMETRY_LOCK = threading.Lock()
_default_telemetry: TelemetryManager | None = None


def get_default_telemetry() -> TelemetryManager:
    """Return a shared active TelemetryManager, recreating it if previously shut down."""
    global _default_telemetry
    with _DEFAULT_TELEMETRY_LOCK:
        if _default_telemetry is None or _default_telemetry.is_shutdown:
            _default_telemetry = TelemetryManager()
        return _default_telemetry


def shutdown_default_telemetry() -> None:
    """Shut down the shared TelemetryManager if active."""
    global _default_telemetry
    with _DEFAULT_TELEMETRY_LOCK:
        if _default_telemetry is not None:
            _default_telemetry.shutdown()
            _default_telemetry = None


@contextmanager
def trace_span(
    name: str,
    attributes: Mapping[str, AttributeValue] | None = None,
    telemetry: TelemetryManager | None = None,
) -> Iterator[trace.Span]:
    """Context manager helper for OpenTelemetry span and latency instrumentation."""
    manager = telemetry or get_default_telemetry()
    with manager.trace_span(name, attributes=attributes) as span:
        yield span


__all__ = [
    "SensitiveQueryParamFilter",
    "TelemetryManager",
    "configure_logging",
    "get_default_telemetry",
    "shutdown_default_telemetry",
    "trace_span",
]
