"""Unit tests for the Click CLI entrypoint (`real-estate-deal-desk-mcp`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

from click.testing import CliRunner

from real_estate_deal_desk_mcp import __version__
from real_estate_deal_desk_mcp.cli import main
from real_estate_deal_desk_mcp.models.deal_packet import DealPacket


def _write_sample_packet(path: Path) -> Path:
    packet = DealPacket(
        deal_id="deal-cli-001",
        property_address="100 Congress Ave, Austin, TX",
        purchase_price=500_000.0,
        noi=35_000.0,
        annual_pre_tax_cash_flow=12_000.0,
        total_cash_invested=125_000.0,
        monthly_piti=2_100.0,
        monthly_hoa=150.0,
        fema_flood_zone="X",
        deal_type="investment",
    )
    path.write_text(packet.model_dump_json(indent=2), encoding="utf-8")
    return path


def test_cli_version() -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_cli_audit_command_and_dry_run(tmp_path: Path) -> None:
    packet_file = _write_sample_packet(tmp_path / "deal.json")
    runner = CliRunner()

    result = runner.invoke(main, ["audit", str(packet_file), "--dry-run"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["deal_id"] == "deal-cli-001"
    assert payload["dry_run"] is True
    assert payload["plan_signature"]
    assert payload["plan_digest"]
    assert payload["actions"][0]["action_type"] == "APPROVE_DEAL_BRIEF"


def test_cli_serve_stdio_invokes_loop(monkeypatch: object) -> None:
    import pytest

    mp = pytest.MonkeyPatch()
    called = False

    def fake_stdio_loop() -> None:
        nonlocal called
        called = True

    mp.setattr("real_estate_deal_desk_mcp.cli.run_stdio_loop", fake_stdio_loop)
    try:
        runner = CliRunner()
        result = runner.invoke(main, ["serve-stdio"])
        assert result.exit_code == 0
        assert called is True
    finally:
        mp.undo()


def test_cli_serve_sse_invokes_uvicorn() -> None:
    import pytest

    mp = pytest.MonkeyPatch()
    mock_uvicorn_run = MagicMock()
    mp.setattr("real_estate_deal_desk_mcp.cli.uvicorn.run", mock_uvicorn_run)
    mp.setenv("ENVIRONMENT", "development")
    mp.setenv("REQUIRE_AUTH", "false")
    try:
        runner = CliRunner()
        result = runner.invoke(main, ["serve-sse", "--host", "127.0.0.1", "--port", "9090"])
        assert result.exit_code == 0, result.output
        mock_uvicorn_run.assert_called_once()
        _, kwargs = mock_uvicorn_run.call_args
        assert kwargs["host"] == "127.0.0.1"
        assert kwargs["port"] == 9090
    finally:
        mp.undo()
