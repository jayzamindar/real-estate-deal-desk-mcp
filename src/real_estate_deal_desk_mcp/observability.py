"""OpenTelemetry observability, structured logging, and API key redaction filter."""

from __future__ import annotations

import logging
import re
import sys
from typing import TextIO

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider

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
    """Manages OpenTelemetry TracerProvider and MeterProvider with explicit shutdown."""

    def __init__(self) -> None:
        self._tracer_provider = TracerProvider()
        self._meter_provider = MeterProvider()
        trace.set_tracer_provider(self._tracer_provider)
        metrics.set_meter_provider(self._meter_provider)

    @property
    def tracer(self) -> trace.Tracer:
        """Return application OpenTelemetry tracer."""
        return self._tracer_provider.get_tracer("real_estate_deal_desk_mcp")

    @property
    def meter(self) -> metrics.Meter:
        """Return application OpenTelemetry meter."""
        return self._meter_provider.get_meter("real_estate_deal_desk_mcp")

    def shutdown(self) -> None:
        """Deterministically shut down OpenTelemetry providers to avoid resource leaks."""
        self._tracer_provider.shutdown()
        self._meter_provider.shutdown()
