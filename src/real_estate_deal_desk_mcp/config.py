"""Centralized configuration and fail-closed production validation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class CatalogNotFoundError(RuntimeError):
    """Raised when the underwriting thresholds catalog is missing or invalid."""


class Settings(BaseSettings):
    """Application settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Primary & Secondary LLM Engines
    gemini_api_key: str = ""
    gemini_model_name: str = "gemini-3.8-flash-high"
    gemini_thinking_budget: int = Field(default=2048, ge=0, le=32768)
    max_output_tokens: int = Field(default=8192, ge=1, le=8192)
    max_payload_size_bytes: int = Field(default=10_485_760, ge=1024, le=10_485_760)
    max_session_token_budget: int = Field(default=500_000, ge=1)
    daily_api_cost_limit_usd: float = Field(default=10.00, ge=0.0)
    ram_ceiling_mb: int = Field(default=2048, ge=256)
    ram_watchdog_mb: int = Field(default=1750, ge=256)

    openrouter_api_key: str = ""
    openrouter_model_name: str = "qwen/qwen-2.5-coder-32b-instruct"

    # Security, Authentication & Cryptographic Signing
    mcp_api_key: str = ""
    plan_signing_secret: str = ""
    real_estate_deal_desk_mcp_webhook_secret: str = ""
    environment: Literal["development", "staging", "production"] = "development"
    require_auth: bool = False

    # Hybrid RAG Vector Store & Audit Ledger Persistence
    database_url: str = "postgresql://postgres:postgres@localhost:5432/real_estate_deal_desk"
    db_path: Path = Path("data/real_ledger.db")
    audit_log_dir: Path = Path("audit_logs")
    audit_log_max_retention_days: int = Field(default=30, ge=1)
    audit_log_max_size_mb: int = Field(default=500, ge=1)
    audit_log_max_file_mb: int = Field(default=50, ge=1)
    wal_checkpoint_threshold_mb: int = Field(default=50, ge=1)
    filelock_timeout_sec: float = Field(default=10.0, gt=0.0)
    underwriting_thresholds_path: Path = Path("config/underwriting_thresholds.json")

    # HTTP / SSE Server
    port: int = Field(default=8080, ge=1, le=65535)

    @staticmethod
    def _is_placeholder_secret(value: str) -> bool:
        normalized = value.strip()
        return not normalized or normalized.startswith("replace-with-") or normalized == "default"

    def validate_production_secrets(self) -> None:
        """Fail closed if required signing/webhook secrets are missing in production."""
        if self.environment != "production":
            return
        if self._is_placeholder_secret(self.plan_signing_secret):
            raise RuntimeError(
                "PLAN_SIGNING_SECRET must be configured with a non-default secret in production."
            )
        if self._is_placeholder_secret(self.real_estate_deal_desk_mcp_webhook_secret):
            raise RuntimeError(
                "REAL_ESTATE_DEAL_DESK_MCP_WEBHOOK_SECRET must be configured in production."
            )

    def validate_auth_config(self) -> None:
        """Fail closed if authentication is required but MCP_API_KEY is unconfigured."""
        if (self.environment == "production" or self.require_auth) and self._is_placeholder_secret(
            self.mcp_api_key
        ):
            raise RuntimeError(
                "MCP_API_KEY must be configured when ENVIRONMENT=production or REQUIRE_AUTH=true."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
