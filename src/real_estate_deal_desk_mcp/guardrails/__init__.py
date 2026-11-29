"""GuardrailEngine coordinating risk scoring, quarantine, overwriting, and signing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from real_estate_deal_desk_mcp.guardrails.crm_payload import (
    build_broker_escalation_notice,
    build_crm_sync_payload,
)
from real_estate_deal_desk_mcp.guardrails.quarantine import validate_and_quarantine
from real_estate_deal_desk_mcp.guardrails.risk_scorer import score_action_risk
from real_estate_deal_desk_mcp.guardrails.rollback import (
    build_rollback_payload,
    synthesize_rollback_steps,
)
from real_estate_deal_desk_mcp.guardrails.signing import (
    canonicalize_plan,
    sign_plan,
    validate_signing_secret,
    verify_plan_signature,
)
from real_estate_deal_desk_mcp.models.enums import (
    ACTION_TYPE_ALLOWLIST,
    ActionType,
    normalize_identifier,
)
from real_estate_deal_desk_mcp.models.remediation import DealAction, DealBriefPlan


class GuardrailEngine:
    """Enforces safety scoring, quarantine, deterministic payload overwrite, and signing."""

    def __init__(self, signing_secret: str, environment: str = "development") -> None:
        validate_signing_secret(signing_secret, environment)
        self._signing_secret = signing_secret
        self._environment = environment
        self._idempotency_cache: dict[str, DealBriefPlan] = {}

    def apply(
        self,
        plan: DealBriefPlan,
        idempotency_key: str | None = None,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> DealBriefPlan:
        """Validate actions, overwrite execution_payload deterministically, and sign plan."""
        current_time = now or datetime.now(UTC)
        cache_key = normalize_identifier(idempotency_key or plan.plan_id)

        if not dry_run and cache_key and cache_key in self._idempotency_cache:
            cached = self._idempotency_cache[cache_key]
            if current_time < cached.expires_at:
                return cached

        enforced_actions: list[DealAction] = []
        for action in plan.actions:
            calibrated_score = score_action_risk(action.action_type)
            updated = action.model_copy(update={"risk_score": calibrated_score})
            enforced_actions.append(validate_and_quarantine(updated))

        primary_action = (
            enforced_actions[0]
            if enforced_actions
            else DealAction(
                action_type="QUARANTINE_FOR_BROKER_REVIEW",
                risk_score=5,
                rationale="No actions proposed; quarantined for broker review.",
                mitigations=["Require manual broker review"],
                rollback_steps=synthesize_rollback_steps("QUARANTINE_FOR_BROKER_REVIEW"),
                quarantined=True,
                quarantine_reason="EMPTY_ACTIONS_LIST",
            )
        )
        if not enforced_actions:
            enforced_actions.append(primary_action)

        any_quarantined = any(a.quarantined for a in enforced_actions)
        max_risk = max(a.risk_score for a in enforced_actions)
        template_action_type: ActionType = (
            primary_action.action_type
            if primary_action.action_type in ACTION_TYPE_ALLOWLIST
            else "QUARANTINE_FOR_BROKER_REVIEW"
        )

        deterministic_payload: dict[str, Any] = {
            "crm_sync_payload": build_crm_sync_payload(
                plan.deal_id, template_action_type, any_quarantined
            ),
            "broker_escalation_notice": build_broker_escalation_notice(
                plan.deal_id,
                template_action_type,
                max_risk,
                any_quarantined,
                primary_action.rationale,
            ),
            "rollback": build_rollback_payload(plan.deal_id, template_action_type),
        }
        if dry_run:
            deterministic_payload["dry_run"] = True

        updated_plan = plan.model_copy(
            update={
                "actions": enforced_actions,
                "execution_payload": deterministic_payload,
            }
        )
        signed_plan = sign_plan(updated_plan, self._signing_secret, environment=self._environment)
        if not dry_run and cache_key:
            self._idempotency_cache[cache_key] = signed_plan
        return signed_plan


__all__ = [
    "GuardrailEngine",
    "build_broker_escalation_notice",
    "build_crm_sync_payload",
    "build_rollback_payload",
    "canonicalize_plan",
    "score_action_risk",
    "sign_plan",
    "synthesize_rollback_steps",
    "validate_and_quarantine",
    "validate_signing_secret",
    "verify_plan_signature",
]
