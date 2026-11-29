"""Deployment manifest, production compose, and readiness probe verification tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

from real_estate_deal_desk_mcp.config import Settings
from real_estate_deal_desk_mcp.mcp.server_sse import create_app

ROOT_DIR = Path(__file__).resolve().parent.parent
REQUIRED_SECRETS = {
    "PLAN_SIGNING_SECRET",
    "MCP_API_KEY",
    "REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET",
    "GEMINI_API_KEY",
    "DATABASE_URL",
}


def _assert_no_hardcoded_secret_value(value: str) -> None:
    stripped = value.strip()
    assert stripped.startswith("${") and stripped.endswith("}"), (
        f"Expected environment/parameter reference, got literal value: {stripped!r}"
    )


def test_docker_compose_prod_security_and_limits() -> None:
    compose_path = ROOT_DIR / "docker-compose.prod.yml"
    assert compose_path.is_file()
    data: dict[str, Any] = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    services = data["services"]
    assert "pgvector" in services
    assert services["pgvector"]["image"] == "pgvector/pgvector:pg16"

    mcp = services["mcp-server"]
    assert mcp["image"] == "real-estate-deal-desk-mcp:latest"
    assert mcp["user"] == "10001:10001"
    assert mcp["mem_limit"] == "2048m"
    assert "./data:/app/data" in mcp["volumes"]
    assert "./audit_logs:/app/audit_logs" in mcp["volumes"]

    env = mcp["environment"]
    assert env["ENVIRONMENT"] == "production"
    assert str(env["REQUIRE_AUTH"]).lower() == "true"
    for secret_key in REQUIRED_SECRETS:
        assert secret_key in env
        _assert_no_hardcoded_secret_value(str(env[secret_key]))


def test_aws_ecs_task_def_manifest() -> None:
    manifest_path = ROOT_DIR / "deploy" / "aws-ecs-task-def.json"
    assert manifest_path.is_file()
    data: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["memory"] == "2048"
    assert "FARGATE" in data["requiresCompatibilities"]

    container = data["containerDefinitions"][0]
    assert container["user"] == "10001:10001"
    assert container["memory"] == 2048

    env_map = {item["name"]: item["value"] for item in container["environment"]}
    assert env_map["ENVIRONMENT"] == "production"
    assert env_map["REQUIRE_AUTH"] == "true"

    secret_map = {item["name"]: item["valueFrom"] for item in container["secrets"]}
    assert REQUIRED_SECRETS.issubset(secret_map.keys())
    for val in secret_map.values():
        _assert_no_hardcoded_secret_value(val)

    health_cmd = " ".join(container["healthCheck"]["command"])
    assert "/health" in health_cmd
    assert "/ready" in health_cmd


def test_azure_container_app_manifest() -> None:
    manifest_path = ROOT_DIR / "deploy" / "azure-container-app.yaml"
    assert manifest_path.is_file()
    data: dict[str, Any] = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))

    container = data["properties"]["template"]["containers"][0]
    assert container["resources"]["memory"] == "2048Mi"
    assert container["securityContext"]["runAsUser"] == 10001
    assert container["securityContext"]["runAsNonRoot"] is True

    probe_paths = {probe["httpGet"]["path"] for probe in container["probes"]}
    assert {"/health", "/ready"}.issubset(probe_paths)

    env_map = {item["name"]: item for item in container["env"]}
    assert env_map["ENVIRONMENT"]["value"] == "production"
    assert env_map["REQUIRE_AUTH"]["value"] == "true"
    for secret_key in REQUIRED_SECRETS:
        assert "secretRef" in env_map[secret_key]
        assert "value" not in env_map[secret_key]


def test_gcp_cloud_run_manifest() -> None:
    manifest_path = ROOT_DIR / "deploy" / "gcp-cloud-run.yaml"
    assert manifest_path.is_file()
    data: dict[str, Any] = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))

    container = data["spec"]["template"]["spec"]["containers"][0]
    assert container["resources"]["limits"]["memory"] == "2048Mi"
    assert container["securityContext"]["runAsUser"] == 10001
    assert container["securityContext"]["runAsNonRoot"] is True
    assert container["livenessProbe"]["httpGet"]["path"] == "/health"
    assert container["startupProbe"]["httpGet"]["path"] == "/ready"

    env_map = {item["name"]: item for item in container["env"]}
    assert env_map["ENVIRONMENT"]["value"] == "production"
    assert env_map["REQUIRE_AUTH"]["value"] == "true"
    for secret_key in REQUIRED_SECRETS:
        assert "secretKeyRef" in env_map[secret_key]["valueFrom"]
        assert "value" not in env_map[secret_key]


def test_deploy_script_and_ephemeral_guide_exist() -> None:
    script_path = ROOT_DIR / "deploy" / "real-estate-deal-desk-mcp-deploy.sh"
    assert script_path.is_file()
    script_text = script_path.read_text(encoding="utf-8")
    assert "set -euo pipefail" in script_text
    assert "--target" in script_text
    assert "--dry-run" in script_text
    assert "aws-ecs-task-def.json" in script_text
    assert "azure-container-app.yaml" in script_text
    assert "gcp-cloud-run.yaml" in script_text

    guide_path = ROOT_DIR / "docs" / "EPHEMERAL_LEDGER_AND_PGVECTOR_GUIDE.md"
    assert guide_path.is_file()
    guide_text = guide_path.read_text(encoding="utf-8")
    assert "EFS" in guide_text
    assert "Azure Files" in guide_text
    assert "GCS FUSE" in guide_text
    assert "pgvector" in guide_text


def test_ready_probe_endpoint_returns_200_and_503_when_draining(tmp_path: Path) -> None:
    settings = Settings(
        environment="development",
        require_auth=False,
        db_path=tmp_path / "ready_test.db",
        audit_log_dir=tmp_path / "audit_logs",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        resp = client.get("/ready")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready"

        resp_v1 = client.get("/v1/ready")
        assert resp_v1.status_code == 200
        assert resp_v1.json()["status"] == "ready"

        app.state.drain_event.set()
        draining_resp = client.get("/ready")
        assert draining_resp.status_code == 503
        assert draining_resp.json()["status"] == "draining"
