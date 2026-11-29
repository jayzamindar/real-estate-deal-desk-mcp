"""Click CLI entrypoint for Real Estate Deal Desk MCP."""

from __future__ import annotations

import json
from pathlib import Path

import click
import uvicorn

from real_estate_deal_desk_mcp import __version__
from real_estate_deal_desk_mcp.config import get_settings
from real_estate_deal_desk_mcp.guardrails import GuardrailEngine
from real_estate_deal_desk_mcp.heuristics import DeterministicHeuristicsEngine
from real_estate_deal_desk_mcp.mcp.server_sse import create_app
from real_estate_deal_desk_mcp.mcp.server_stdio import run_stdio_loop
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket


@click.group()
@click.version_option(version=__version__, prog_name="real-estate-deal-desk-mcp")
def main() -> None:
    """Real Estate Deal Desk MCP CLI."""


@main.command("audit")
@click.argument("packet_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--dry-run", is_flag=True, default=False, help="Simulate without ledger writes.")
def audit_command(packet_path: Path, dry_run: bool) -> None:
    """Run deterministic deal audit on a DealPacket JSON file."""
    settings = get_settings()
    raw = packet_path.read_text(encoding="utf-8")
    packet = DealPacket.model_validate(json.loads(raw))
    engine = DeterministicHeuristicsEngine(catalog_path=settings.underwriting_thresholds_path)
    plan = engine.evaluate(packet)
    guardrails = GuardrailEngine(
        settings.plan_signing_secret or "dev-signing-secret",
        environment=settings.environment,
    )
    signed = guardrails.apply(plan, dry_run=dry_run)
    output = signed.model_dump(mode="json")
    output["dry_run"] = dry_run
    output["used_fallback_thresholds"] = engine.used_fallback_thresholds
    click.echo(json.dumps(output, indent=2, ensure_ascii=False))


@main.command("serve-stdio")
def serve_stdio_command() -> None:
    """Start the line-delimited JSON-RPC 2.0 stdio MCP server."""
    run_stdio_loop()


@main.command("serve-sse")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=None, type=int)
def serve_sse_command(host: str, port: int | None) -> None:
    """Start the FastAPI + Starlette SSE MCP server."""
    settings = get_settings()
    settings.validate_production_secrets()
    settings.validate_auth_config()
    app = create_app(settings)
    uvicorn.run(app, host=host, port=port or settings.port)


if __name__ == "__main__":
    main()
