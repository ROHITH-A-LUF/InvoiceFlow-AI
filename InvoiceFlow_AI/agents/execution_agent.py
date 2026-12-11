"""ExecutionAgent: Executes approved DB writes, human approval actions, Excel reports, and audit logs."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from database.db import DatabaseManager, DuplicateInvoiceError
from database.models import ValidationResult
from services.excel_service import ExcelService
from agents.validation_agent import ValidationAgent


class ExecutionAgent:
    """Performs side effects safely and logs every action to audit_logs."""

    AGENT_NAME = "ExecutionAgent"

    def __init__(
        self,
        db: DatabaseManager,
        excel_service: Optional[ExcelService] = None,
    ) -> None:
        self.db = db
        self.excel_service = excel_service or ExcelService()

    def execute_auto_approve(self, invoice: Dict[str, Any], reason: str) -> int:
        """Persist a validated invoice directly into the invoices table."""
        invoice_id = self.db.insert_invoice(invoice, status="APPROVED")
        self.db.add_audit_log(
            agent_name=self.AGENT_NAME,
            action="SAVE_APPROVED_INVOICE",
            decision_reason=reason,
            status="SUCCESS",
            invoice_id=invoice_id,
        )
        return invoice_id

    def execute_queue_for_approval(
        self,
        invoice: Dict[str, Any],
        validation: ValidationResult,
        reason: str,
    ) -> int:
        """Store flagged invoice in pending_reviews until human decision."""
        review_id = self.db.create_pending_review(
            invoice=invoice,
            validation_status=validation.status,
            issues=validation.issues,
        )
        self.db.add_audit_log(
            agent_name=self.AGENT_NAME,
            action="QUEUE_FOR_HUMAN_APPROVAL",
            decision_reason=reason,
            status="PENDING_APPROVAL",
            invoice_id=review_id,
        )
        return review_id

    def execute_auto_reject(
        self,
        invoice: Dict[str, Any],
        validation: ValidationResult,
        reason: str,
    ) -> int:
        """Record critically invalid invoice as REJECTED in review history without adding to invoices."""
        review_id = self.db.create_pending_review(
            invoice=invoice,
            validation_status=validation.status,
            issues=validation.issues,
        )
        self.db.resolve_pending_review(review_id=review_id, decision="REJECTED")
        self.db.add_audit_log(
            agent_name=self.AGENT_NAME,
            action="REJECT_INVALID_INVOICE",
            decision_reason=reason,
            status="REJECTED",
            invoice_id=review_id,
        )
        return review_id

    def execute_human_decision(
        self,
        review_id: int,
        decision: str,
        updated_fields: Optional[Dict[str, Any]] = None,
        reviewer: str = "Human Reviewer",
        comments: str = "",
        validation_agent: Optional[ValidationAgent] = None,
    ) -> Tuple[bool, str, Optional[int]]:
        """
        Process human approval or rejection from the Approval Center.
        Returns (success, message, saved_invoice_id).
        """
        pending = self.db.get_pending_review_by_id(review_id)
        if not pending:
            msg = f"Pending review record #{review_id} was not found."
            self.db.add_audit_log(
                agent_name=self.AGENT_NAME,
                action="HUMAN_REVIEW_ERROR",
                decision_reason=msg,
                status="FAILED",
                error_message=msg,
            )
            return False, msg, None

        if pending["review_status"] != "PENDING_APPROVAL":
            msg = f"Record #{review_id} has already been resolved as {pending['review_status']}."
            return False, msg, pending.get("saved_invoice_id")

        merged = dict(pending)
        if updated_fields:
            for key, val in updated_fields.items():
                if val is not None:
                    merged[key] = val

        if decision == "REJECTED":
            self.db.resolve_pending_review(
                review_id=review_id,
                decision="REJECTED",
                updated_fields=updated_fields,
            )
            self.db.add_approval_history(
                invoice_id=review_id,
                decision="REJECTED",
                reviewer=reviewer,
                comments=comments or "Rejected during human review.",
            )
            self.db.add_audit_log(
                agent_name=self.AGENT_NAME,
                action="HUMAN_REJECTED_INVOICE",
                decision_reason=comments or "Human reviewer rejected the flagged invoice.",
                status="REJECTED",
                invoice_id=review_id,
            )
            return True, f"Invoice #{review_id} rejected and logged.", None

        if decision != "APPROVED":
            return False, f"Unsupported decision '{decision}'.", None

        # Re-validate edited fields before DB execution
        validator = validation_agent or ValidationAgent(self.db)
        recheck = validator.validate(
            merged, check_duplicates=True, exclude_review_id=review_id
        )
        if recheck.is_duplicate:
            err = (
                f"Cannot approve duplicate invoice '{merged.get('invoice_number')}' "
                f"for vendor '{merged.get('vendor_name')}' (existing DB ID #{recheck.duplicate_invoice_id})."
            )
            self.db.add_audit_log(
                agent_name=self.AGENT_NAME,
                action="HUMAN_APPROVAL_BLOCKED_DUPLICATE",
                decision_reason=err,
                status="FAILED",
                invoice_id=review_id,
                error_message=err,
            )
            return False, err, None

        if recheck.missing_fields or recheck.status == "REJECTED":
            err = "Cannot approve invoice with missing or invalid mandatory fields: " + "; ".join(recheck.issues)
            self.db.add_audit_log(
                agent_name=self.AGENT_NAME,
                action="HUMAN_APPROVAL_BLOCKED_INVALID",
                decision_reason=err,
                status="FAILED",
                invoice_id=review_id,
                error_message=err,
            )
            return False, err, None

        if recheck.status == "REVIEW_REQUIRED":
            err = "Please resolve remaining validation issues before approving: " + "; ".join(recheck.issues)
            return False, err, None

        try:
            saved_id = self.db.insert_invoice(merged, status="APPROVED")
        except (DuplicateInvoiceError, ValueError) as exc:
            self.db.add_audit_log(
                agent_name=self.AGENT_NAME,
                action="HUMAN_APPROVAL_DB_ERROR",
                decision_reason="Database insertion blocked.",
                status="FAILED",
                invoice_id=review_id,
                error_message=str(exc),
            )
            return False, str(exc), None

        self.db.resolve_pending_review(
            review_id=review_id,
            decision="APPROVED",
            updated_fields=updated_fields,
            saved_invoice_id=saved_id,
        )
        self.db.add_approval_history(
            invoice_id=saved_id,
            decision="APPROVED",
            reviewer=reviewer,
            comments=comments or "Approved after human review.",
        )
        self.db.add_audit_log(
            agent_name=self.AGENT_NAME,
            action="HUMAN_APPROVED_AND_SAVED",
            decision_reason=comments or f"Human reviewer approved record #{review_id}; saved as Invoice #{saved_id}.",
            status="SUCCESS",
            invoice_id=saved_id,
        )
        return True, f"Invoice approved and saved to database as ID #{saved_id}.", saved_id

    def generate_report(
        self,
        records: List[Dict[str, Any]],
        filename_prefix: str = "invoiceflow_report",
    ) -> Tuple[Path, bytes]:
        path, data = self.excel_service.generate_excel_report(
            records=records,
            filename_prefix=filename_prefix,
        )
        self.db.add_audit_log(
            agent_name=self.AGENT_NAME,
            action="GENERATE_EXCEL_REPORT",
            decision_reason=f"Generated Excel report '{path.name}' with {len(records)} record(s).",
            status="SUCCESS",
        )
        return path, data
