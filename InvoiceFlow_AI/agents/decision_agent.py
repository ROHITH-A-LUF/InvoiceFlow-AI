"""DecisionAgent: Determines whether an invoice is auto-approved, queued for human review, or rejected."""

from typing import Tuple

from database.models import ValidationResult


class DecisionAgent:
    """Makes autonomous routing decisions while strictly enforcing human checkpoints."""

    AGENT_NAME = "DecisionAgent"

    AUTO_APPROVE = "AUTO_APPROVE"
    REQUIRE_HUMAN_APPROVAL = "REQUIRE_HUMAN_APPROVAL"
    REJECT = "REJECT"

    def decide(self, validation: ValidationResult) -> Tuple[str, str]:
        """
        Decide workflow action based on ValidationResult.
        Never silently approves invalid or duplicate invoices.
        """
        if validation.is_duplicate:
            reason = "Duplicate invoice detected; blocked from auto-save and routed to human review."
            return self.REQUIRE_HUMAN_APPROVAL, reason

        if validation.status == "VALID" and validation.is_valid:
            reason = (
                "All mandatory fields, numerical calculations, and duplicate checks passed. "
                "Eligible for autonomous database execution."
            )
            return self.AUTO_APPROVE, reason

        if validation.status == "REJECTED":
            reason = "; ".join(validation.issues) or "Invoice failed critical validation checks."
            return self.REJECT, reason

        reason = "; ".join(validation.issues) or "Invoice requires human verification before saving."
        return self.REQUIRE_HUMAN_APPROVAL, reason
