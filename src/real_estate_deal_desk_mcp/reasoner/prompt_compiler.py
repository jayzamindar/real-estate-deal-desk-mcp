"""Prompt compilation, anti-injection delimiters, path-traversal guard, and schema sanitizer."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

ALLOWED_GEMINI_FIELDS: frozenset[str] = frozenset(
    {"type", "description", "nullable", "enum", "properties", "items", "required", "title"}
)
_CLOSING_UNTRUSTED_TAG_RE = re.compile(r"</\s*untrusted_telemetry_data\s*>", re.IGNORECASE)


def wrap_untrusted_data(raw_text: str) -> str:
    """Wrap untrusted telemetry/deal text in XML delimiters and neutralize tag escapes."""
    sanitized = _CLOSING_UNTRUSTED_TAG_RE.sub("&lt;/untrusted_telemetry_data&gt;", raw_text)
    return f"<untrusted_telemetry_data>\n{sanitized}\n</untrusted_telemetry_data>"


def load_prompt_template(prompts_dir: Path, filename: str) -> str:
    """Load a prompt template safely, preventing path traversal outside prompts_dir."""
    resolved_root = prompts_dir.resolve()
    target = (resolved_root / filename).resolve()
    if not target.is_relative_to(resolved_root):
        raise ValueError(f"Path traversal blocked: {filename} escapes {prompts_dir}")
    return target.read_text(encoding="utf-8")


def _inline_refs(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    if not isinstance(node, dict):
        return node

    if "$ref" in node:
        ref_path = str(node["$ref"])
        ref_name = ref_path.rsplit("/", maxsplit=1)[-1]
        if ref_name in defs:
            resolved = copy.deepcopy(defs[ref_name])
            return _inline_refs(resolved, defs)

    return {k: _inline_refs(v, defs) for k, v in node.items() if k != "$defs"}


def _sanitize_node(node: Any) -> Any:
    if isinstance(node, list):
        return [_sanitize_node(item) for item in node]
    if not isinstance(node, dict):
        return node

    # Collapse Pydantic v2 anyOf nullable pattern: [{"type": "..."}, {"type": "null"}]
    if "anyOf" in node and isinstance(node["anyOf"], list):
        non_null = [
            opt for opt in node["anyOf"] if isinstance(opt, dict) and opt.get("type") != "null"
        ]
        has_null = any(isinstance(opt, dict) and opt.get("type") == "null" for opt in node["anyOf"])
        if len(non_null) == 1:
            merged = dict(non_null[0])
            if has_null:
                merged["nullable"] = True
            if "description" in node:
                merged["description"] = node["description"]
            node = merged

    cleaned: dict[str, Any] = {}
    for key, value in node.items():
        if key not in ALLOWED_GEMINI_FIELDS:
            continue
        if key == "properties" and isinstance(value, dict):
            cleaned[key] = {
                prop_name: _sanitize_node(prop_val)
                for prop_name, prop_val in value.items()
                if prop_name != "execution_payload"
            }
        elif key == "required" and isinstance(value, list):
            cleaned[key] = [r for r in value if r != "execution_payload"]
        elif key == "items":
            cleaned[key] = _sanitize_node(value)
        else:
            cleaned[key] = value

    if not cleaned and node.get("type") == "object":
        cleaned["type"] = "object"
    return cleaned


def clean_gemini_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Convert a Pydantic v2 model into an OpenAPI 3.0 Gemini-compatible responseSchema."""
    raw_schema = model_cls.model_json_schema()
    defs = raw_schema.get("$defs", {})
    inlined = _inline_refs(raw_schema, defs if isinstance(defs, dict) else {})
    sanitized = _sanitize_node(inlined)
    if isinstance(sanitized, dict):
        return sanitized
    return {"type": "object"}
