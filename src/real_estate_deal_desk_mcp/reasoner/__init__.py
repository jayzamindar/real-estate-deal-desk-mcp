"""AI reasoner clients, prompt compilation, and OpenAPI 3.0 schema sanitization."""

from real_estate_deal_desk_mcp.reasoner.client import (
    MAX_OUTPUT_TOKENS_CEILING,
    GeminiReasonerClient,
)
from real_estate_deal_desk_mcp.reasoner.openrouter import (
    OpenRouterFallbackClient,
    strip_think_blocks,
)
from real_estate_deal_desk_mcp.reasoner.prompt_compiler import (
    ALLOWED_GEMINI_FIELDS,
    clean_gemini_schema,
    load_prompt_template,
    wrap_untrusted_data,
)

__all__ = [
    "ALLOWED_GEMINI_FIELDS",
    "MAX_OUTPUT_TOKENS_CEILING",
    "GeminiReasonerClient",
    "OpenRouterFallbackClient",
    "clean_gemini_schema",
    "load_prompt_template",
    "strip_think_blocks",
    "wrap_untrusted_data",
]
