"""GuardrailEngine coordinating risk scoring, quarantine, overwriting, and signing."""

from __future__ import annotations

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
    verify_plan_signature,
)
from real_estate_deal_desk_mcp.models.remediation import DealAction, DealBriefPlan


class GuardrailEngine:
    """Enforces safety scoring, quarantine, deterministic payload overwrite, and signing."""

    def __init__(self, signing_secret: str) -> None:
        self._signing_secret = signing_secret

    def apply(self, plan: DealBriefPlan) -> DealBriefPlan:
        """Validate actions, overwrite execution_payload deterministically, and sign plan."""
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

        deterministic_payload: dict[str, Any] = {
            "crm_sync_payload": build_crm_sync_payload(
                plan.deal_id, primary_action.action_type, any_quarantined
            ),
            "broker_escalation_notice": build_broker_escalation_notice(
                plan.deal_id,
                primary_action.action_type,
                max_risk,
                any_quarantined,
                primary_action.rationale,
            ),
            "rollback": build_rollback_payload(plan.deal_id, primary_action.action_type),
        }

        updated_plan = plan.model_copy(
            update={
                "actions": enforced_actions,
                "execution_payload": deterministic_payload,
            }
        )
        return sign_plan(updated_plan, self._signing_secret)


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
    "verify_plan_signature",
]
