"""Canonical JSON serialization and HMAC-SHA256 signing/verification."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime

from real_estate_deal_desk_mcp.models.remediation import DealBriefPlan


def validate_signing_secret(secret: str, environment: str = "development") -> None:
    """Fail closed if signing secret is missing or placeholder in production."""
    if environment != "production":
        return
    normalized = secret.strip()
    if not normalized or normalized == "default" or normalized.startswith("replace-with-"):
        raise RuntimeError(
            "PLAN_SIGNING_SECRET must be configured with a non-default secret in production."
        )


def canonicalize_plan(plan: DealBriefPlan) -> str:
    """Serialize DealBriefPlan deterministically excluding digest and signature."""
    payload = plan.model_dump(mode="json", exclude={"plan_digest", "plan_signature"})
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sign_plan(
    plan: DealBriefPlan,
    secret: str,
    environment: str = "development",
) -> DealBriefPlan:
    """Compute SHA-256 plan_digest and HMAC-SHA256 plan_signature over canonical JSON."""
    validate_signing_secret(secret, environment)
    canonical = canonicalize_plan(plan)
    encoded = canonical.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    signature = hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).hexdigest()
    return plan.model_copy(update={"plan_digest": digest, "plan_signature": signature})


def verify_plan_signature(
    plan: DealBriefPlan,
    secret: str,
    now: datetime | None = None,
    seen_plan_ids: AbstractSet[str] | None = None,
) -> bool:
    """Verify HMAC signature in constant time and enforce anti-replay TTL & nonce checks."""
    current_time = now or datetime.now(UTC)
    if current_time >= plan.expires_at:
        return False

    if seen_plan_ids is not None and plan.plan_id in seen_plan_ids:
        return False

    canonical = canonicalize_plan(plan)
    encoded = canonical.encode("utf-8")
    expected_digest = hashlib.sha256(encoded).hexdigest()
    expected_sig = hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).hexdigest()

    digest_ok = hmac.compare_digest(plan.plan_digest, expected_digest)
    sig_ok = hmac.compare_digest(plan.plan_signature, expected_sig)
    return digest_ok and sig_ok
