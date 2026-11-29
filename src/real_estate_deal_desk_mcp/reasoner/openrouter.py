"""Secondary OpenRouter fallback client with <think> block and code-fence stripping."""

from __future__ import annotations

import re

from real_estate_deal_desk_mcp.config import Settings

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", flags=re.IGNORECASE)


def strip_think_blocks(raw_response: str) -> str:
    """Remove <think>...</think> reasoning blocks and surrounding markdown code fences."""
    without_think = _THINK_BLOCK_RE.sub("", raw_response).strip()
    return _CODE_FENCE_RE.sub("", without_think).strip()


class OpenRouterFallbackClient:
    """Secondary OpenAI-compatible OpenRouter client."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def model_name(self) -> str:
        """Configured OpenRouter fallback model ID."""
        return self._settings.openrouter_model_name
