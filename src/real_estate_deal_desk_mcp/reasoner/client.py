"""Primary Gemini 3.8 Flash High reasoner client with resilience, watchdogs, and cascade."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import random
import sys
from collections.abc import Awaitable, Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from real_estate_deal_desk_mcp.config import Settings
from real_estate_deal_desk_mcp.heuristics.engine import DeterministicHeuristicsEngine
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.remediation import DealBriefPlan
from real_estate_deal_desk_mcp.reasoner.openrouter import OpenRouterFallbackClient
from real_estate_deal_desk_mcp.reasoner.prompt_compiler import (
    clean_gemini_schema,
    wrap_untrusted_data,
)

logger = logging.getLogger(__name__)

MAX_OUTPUT_TOKENS_CEILING = 8192
RETRY_ATTEMPTS = 3
RETRY_BASE_DELAY_SEC = 1.0
RETRY_MAX_DELAY_SEC = 8.0
TRANSIENT_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 503})
GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Conservative blended cost per 1M tokens in USD for circuit-breaker accounting
_ESTIMATED_USD_PER_TOKEN = 0.000001


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def get_process_rss_mb() -> float:
    """Return current process resident set size (RSS) in megabytes across platforms."""
    if sys.platform.startswith("linux"):
        status_path = Path("/proc/self/status")
        if status_path.exists():
            for line in status_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) / 1024.0
    elif sys.platform == "win32":
        try:
            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
            kernel32 = ctypes.windll.kernel32
            process_handle = kernel32.GetCurrentProcess()
            if kernel32.K32GetProcessMemoryInfo(
                process_handle, ctypes.byref(counters), counters.cb
            ):
                return float(counters.WorkingSetSize) / (1024.0 * 1024.0)
        except OSError:
            return 0.0
    return 0.0


class GeminiReasonerClient:
    """Async Gemini client enforcing dynamic model ID, thinkingBudget, and 8192 output cap."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        openrouter_client: OpenRouterFallbackClient | None = None,
        heuristics_engine: DeterministicHeuristicsEngine | None = None,
        memory_mb_provider: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._heuristics = heuristics_engine or DeterministicHeuristicsEngine()
        self._openrouter = openrouter_client or OpenRouterFallbackClient(
            settings,
            http_client=http_client,
            heuristics_engine=self._heuristics,
        )
        self._memory_mb_provider = memory_mb_provider or get_process_rss_mb
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._jitter_fn = jitter_fn or random.uniform
        self._session_tokens_used = 0
        self._daily_cost_usd = 0.0

    @property
    def model_name(self) -> str:
        """Dynamically configured Gemini model ID."""
        return self._settings.gemini_model_name

    @property
    def session_tokens_used(self) -> int:
        """Total tokens consumed in the current session."""
        return self._session_tokens_used

    @property
    def daily_cost_usd(self) -> float:
        """Estimated daily API spend in USD."""
        return self._daily_cost_usd

    def build_generation_config(self) -> dict[str, Any]:
        """Build Gemini generationConfig with thinkingBudget, maxOutputTokens, and schema."""
        capped_tokens = min(self._settings.max_output_tokens, MAX_OUTPUT_TOKENS_CEILING)
        return {
            "maxOutputTokens": capped_tokens,
            "thinkingConfig": {
                "thinkingBudget": self._settings.gemini_thinking_budget,
            },
            "responseMimeType": "application/json",
            "responseSchema": clean_gemini_schema(DealBriefPlan),
        }

    def build_request_payload(
        self,
        packet: DealPacket,
        *,
        rag_context: str = "",
        system_prompt: str = "",
    ) -> dict[str, Any]:
        """Build the Gemini generateContent payload with XML-wrapped untrusted telemetry."""
        compact_packet = json.dumps(
            packet.model_dump(mode="json"),
            separators=(",", ":"),
            ensure_ascii=False,
        )
        untrusted_payload = f"DEAL_PACKET_JSON:\n{compact_packet}"
        if rag_context.strip():
            untrusted_payload = f"{untrusted_payload}\n\nRAG_CONTEXT:\n{rag_context.strip()}"

        prompt_text = (
            "Evaluate the following real estate deal packet and return valid JSON "
            "matching the DealBriefPlan responseSchema.\n"
            f"{wrap_untrusted_data(untrusted_payload)}"
        )
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "generationConfig": self.build_generation_config(),
        }
        if system_prompt.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}
        return payload

    def check_cost_circuit_breaker(self) -> bool:
        """Return True when token budget or daily USD limit has been breached."""
        return (
            self._session_tokens_used >= self._settings.max_session_token_budget
            or self._daily_cost_usd >= self._settings.daily_api_cost_limit_usd
        )

    def check_ram_watchdog(self) -> bool:
        """Return True when process RSS meets or exceeds the RAM watchdog threshold."""
        return self._memory_mb_provider() >= float(self._settings.ram_watchdog_mb)

    def _compute_backoff_delay(self, attempt_index: int) -> float:
        """Compute full-jitter exponential backoff delay capped at RETRY_MAX_DELAY_SEC."""
        exponential_cap = min(RETRY_MAX_DELAY_SEC, RETRY_BASE_DELAY_SEC * (2**attempt_index))
        return float(self._jitter_fn(0.0, exponential_cap))

    def _record_usage(self, response_json: dict[str, Any]) -> None:
        usage = response_json.get("usageMetadata")
        if not isinstance(usage, dict):
            return
        total_tokens = usage.get("totalTokenCount")
        if not isinstance(total_tokens, int) or total_tokens < 0:
            prompt_tokens = int(usage.get("promptTokenCount", 0) or 0)
            candidate_tokens = int(usage.get("candidatesTokenCount", 0) or 0)
            thought_tokens = int(usage.get("thoughtsTokenCount", 0) or 0)
            total_tokens = max(0, prompt_tokens + candidate_tokens + thought_tokens)
        self._session_tokens_used += total_tokens
        self._daily_cost_usd += total_tokens * _ESTIMATED_USD_PER_TOKEN

    async def _post_once(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> httpx.Response:
        return await client.post(url, headers=headers, json=payload, timeout=30.0)

    async def _post_with_retry(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{GEMINI_API_BASE_URL}/{self.model_name}:generateContent"
        headers = {
            "x-goog-api-key": self._settings.gemini_api_key,
            "Content-Type": "application/json",
        }

        last_response: httpx.Response | None = None
        for attempt in range(RETRY_ATTEMPTS):
            if self._http_client is not None:
                response = await self._post_once(self._http_client, url, headers, payload)
            else:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await self._post_once(client, url, headers, payload)

            if response.status_code in TRANSIENT_HTTP_STATUS_CODES:
                last_response = response
                if attempt < RETRY_ATTEMPTS - 1:
                    delay = self._compute_backoff_delay(attempt)
                    logger.warning(
                        "Gemini transient HTTP %d on attempt %d/%d; retrying in %.2fs.",
                        response.status_code,
                        attempt + 1,
                        RETRY_ATTEMPTS,
                        delay,
                    )
                    await self._sleep_fn(delay)
                    continue
                response.raise_for_status()

            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data

        if last_response is not None:
            last_response.raise_for_status()
        raise RuntimeError("Gemini retry loop exited without response.")

    @staticmethod
    def _extract_response_text(response_json: dict[str, Any]) -> str:
        candidates = response_json.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ValueError("Gemini response missing 'candidates'.")
        content = candidates[0].get("content", {})
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list) or not parts:
            raise ValueError("Gemini response missing content 'parts'.")
        text = parts[0].get("text") if isinstance(parts[0], dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Gemini response returned empty text.")
        return text

    async def evaluate(
        self,
        packet: DealPacket,
        *,
        rag_context: str = "",
        system_prompt: str = "",
        plan_id: str | None = None,
    ) -> DealBriefPlan:
        """Evaluate a DealPacket via Primary Gemini -> OpenRouter -> Tertiary Heuristics."""
        if self.check_cost_circuit_breaker():
            logger.warning(
                "LLM cost/token circuit breaker triggered (tokens=%d, cost=$%.4f); "
                "routing directly to deterministic heuristics.",
                self._session_tokens_used,
                self._daily_cost_usd,
            )
            return self._heuristics.evaluate(packet, plan_id=plan_id)

        if self.check_ram_watchdog():
            logger.warning(
                "RAM watchdog threshold (%dMB) reached; dropping Gemini round and cascading.",
                self._settings.ram_watchdog_mb,
            )
            return await self._openrouter.evaluate(
                packet,
                rag_context=rag_context,
                system_prompt=system_prompt,
                plan_id=plan_id,
            )

        if not self._settings.gemini_api_key.strip():
            logger.info("Gemini API key unconfigured; cascading to OpenRouter fallback.")
            return await self._openrouter.evaluate(
                packet,
                rag_context=rag_context,
                system_prompt=system_prompt,
                plan_id=plan_id,
            )

        payload = self.build_request_payload(
            packet,
            rag_context=rag_context,
            system_prompt=system_prompt,
        )

        try:
            response_json = await self._post_with_retry(payload)
            self._record_usage(response_json)
            raw_text = self._extract_response_text(response_json)
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict):
                raise ValueError("Gemini decoded payload is not a JSON object.")
            if plan_id and not parsed.get("plan_id"):
                parsed["plan_id"] = plan_id
            parsed["engine_tier"] = "gemini"
            return DealBriefPlan.model_validate(parsed)
        except (
            httpx.TimeoutException,
            httpx.HTTPStatusError,
            httpx.RequestError,
            json.JSONDecodeError,
            ValidationError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
        ) as exc:
            logger.warning(
                "Gemini primary evaluation failed (%s: %s); cascading to OpenRouter fallback.",
                type(exc).__name__,
                exc,
            )
            return await self._openrouter.evaluate(
                packet,
                rag_context=rag_context,
                system_prompt=system_prompt,
                plan_id=plan_id,
            )
