"""Primary Gemini 3.8 Flash High reasoner client with dynamic thinkingBudget."""

from __future__ import annotations

from typing import Any

from real_estate_deal_desk_mcp.config import Settings
from real_estate_deal_desk_mcp.models.remediation import DealBriefPlan
from real_estate_deal_desk_mcp.reasoner.prompt_compiler import clean_gemini_schema

MAX_OUTPUT_TOKENS_CEILING = 8192


class GeminiReasonerClient:
    """Async Gemini client enforcing dynamic model ID, thinkingBudget, and 8192 output cap."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._session_tokens_used = 0
        self._daily_cost_usd = 0.0

    @property
    def model_name(self) -> str:
        """Dynamically configured Gemini model ID."""
        return self._settings.gemini_model_name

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

    def check_cost_circuit_breaker(self) -> bool:
        """Return True when token budget or daily USD limit has been breached."""
        return (
            self._session_tokens_used >= self._settings.max_session_token_budget
            or self._daily_cost_usd >= self._settings.daily_api_cost_limit_usd
        )
