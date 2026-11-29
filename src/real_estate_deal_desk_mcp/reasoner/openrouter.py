"""Secondary OpenRouter fallback client with <think> block and code-fence stripping."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from pydantic import ValidationError

from real_estate_deal_desk_mcp.config import Settings
from real_estate_deal_desk_mcp.heuristics.engine import DeterministicHeuristicsEngine
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket
from real_estate_deal_desk_mcp.models.remediation import DealBriefPlan
from real_estate_deal_desk_mcp.reasoner.prompt_compiler import wrap_untrusted_data

logger = logging.getLogger(__name__)

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_OUTPUT_TOKENS_CEILING = 8192

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", flags=re.IGNORECASE)


def strip_think_blocks(raw_response: str) -> str:
    """Remove <think>...</think> reasoning blocks and surrounding markdown code fences."""
    without_think = _THINK_BLOCK_RE.sub("", raw_response).strip()
    return _CODE_FENCE_RE.sub("", without_think).strip()


class OpenRouterFallbackClient:
    """Secondary OpenAI-compatible OpenRouter client with Tertiary heuristics cascade."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        heuristics_engine: DeterministicHeuristicsEngine | None = None,
        endpoint_url: str = OPENROUTER_CHAT_COMPLETIONS_URL,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._heuristics = heuristics_engine or DeterministicHeuristicsEngine()
        self._endpoint_url = endpoint_url

    @property
    def model_name(self) -> str:
        """Configured OpenRouter fallback model ID."""
        return self._settings.openrouter_model_name

    def build_messages(
        self,
        packet: DealPacket,
        *,
        rag_context: str = "",
        system_prompt: str = "",
    ) -> list[dict[str, str]]:
        """Build OpenAI-compatible chat messages with untrusted data wrapped in XML delimiters."""
        compact_packet = json.dumps(
            packet.model_dump(mode="json"),
            separators=(",", ":"),
            ensure_ascii=False,
        )
        untrusted_payload = f"DEAL_PACKET_JSON:\n{compact_packet}"
        if rag_context.strip():
            untrusted_payload = f"{untrusted_payload}\n\nRAG_CONTEXT:\n{rag_context.strip()}"

        messages: list[dict[str, str]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Evaluate the following real estate deal packet and return valid JSON "
                    "matching the DealBriefPlan schema.\n"
                    f"{wrap_untrusted_data(untrusted_payload)}"
                ),
            }
        )
        return messages

    async def _post_completion(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._settings.openrouter_api_key}",
            "Content-Type": "application/json",
        }
        if self._http_client is not None:
            response = await self._http_client.post(
                self._endpoint_url,
                headers=headers,
                json=payload,
                timeout=30.0,
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                self._endpoint_url,
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return data

    async def evaluate(
        self,
        packet: DealPacket,
        *,
        rag_context: str = "",
        system_prompt: str = "",
        plan_id: str | None = None,
    ) -> DealBriefPlan:
        """Evaluate a DealPacket via OpenRouter, cascading to Tertiary heuristics on any error."""
        if not self._settings.openrouter_api_key.strip():
            logger.info("OpenRouter API key unconfigured; routing to deterministic heuristics.")
            return self._heuristics.evaluate(packet, plan_id=plan_id)

        payload: dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": min(self._settings.max_output_tokens, MAX_OUTPUT_TOKENS_CEILING),
            "messages": self.build_messages(
                packet,
                rag_context=rag_context,
                system_prompt=system_prompt,
            ),
            "response_format": {"type": "json_object"},
        }

        try:
            response_json = await self._post_completion(payload)
            choices = response_json.get("choices")
            if not isinstance(choices, list) or not choices:
                raise ValueError("OpenRouter response missing 'choices'.")
            message = choices[0].get("message", {})
            raw_content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(raw_content, str) or not raw_content.strip():
                raise ValueError("OpenRouter response returned empty message content.")

            cleaned = strip_think_blocks(raw_content)
            parsed = json.loads(cleaned)
            if not isinstance(parsed, dict):
                raise ValueError("OpenRouter decoded payload is not a JSON object.")
            if plan_id and not parsed.get("plan_id"):
                parsed["plan_id"] = plan_id
            parsed["engine_tier"] = "openrouter"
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
        ) as exc:
            logger.warning(
                "OpenRouter fallback failed (%s: %s); cascading to deterministic heuristics.",
                type(exc).__name__,
                exc,
            )
            return self._heuristics.evaluate(packet, plan_id=plan_id)
