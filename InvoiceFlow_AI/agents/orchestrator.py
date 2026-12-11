"""Orchestrator: Coordinates InvoiceReaderAgent, ValidationAgent, DecisionAgent, and ExecutionAgent."""

import time
from typing import Any, Dict, List, Optional

from database.db import DatabaseManager, DuplicateInvoiceError
from database.models import ProcessingSummary
from agents.invoice_reader import InvoiceReaderAgent
from agents.validation_agent import ValidationAgent
from agents.decision_agent import DecisionAgent
from agents.execution_agent import ExecutionAgent
from services.ocr_service import FileValidationError, OCRExtractionError


class Orchestrator:
    """Executes the end-to-end autonomous invoice processing workflow."""

    AGENT_NAME = "Orchestrator"

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        reader_agent: Optional[InvoiceReaderAgent] = None,
        validation_agent: Optional[ValidationAgent] = None,
        decision_agent: Optional[DecisionAgent] = None,
        execution_agent: Optional[ExecutionAgent] = None,
    ) -> None:
        self.db = db or DatabaseManager()
        self.reader_agent = reader_agent or InvoiceReaderAgent()
        self.validation_agent = validation_agent or ValidationAgent(self.db)
        self.decision_agent = decision_agent or DecisionAgent()
        self.execution_agent = execution_agent or ExecutionAgent(self.db)

    def process_invoice(self, filename: str, file_bytes: bytes) -> ProcessingSummary:
        """Run the full 4-agent pipeline on an uploaded invoice file."""
        agent_steps: List[Dict[str, Any]] = []

        # Step 1: InvoiceReaderAgent
        t0 = time.perf_counter()
        try:
            invoice_data, extraction_method = self.reader_agent.run(filename, file_bytes)
            invoice_dict = invoice_data.to_dict()
            elapsed = round((time.perf_counter() - t0) * 1000, 1)
            step_msg = (
                f"Extracted invoice '{invoice_dict.get('invoice_number') or 'N/A'}' "
                f"from '{invoice_dict.get('vendor_name') or 'Unknown Vendor'}' via {extraction_method}."
            )
            agent_steps.append(
                {
                    "agent": self.reader_agent.AGENT_NAME,
                    "status": "COMPLETED",
                    "duration_ms": elapsed,
                    "detail": step_msg,
                }
            )
            self.db.add_audit_log(
                agent_name=self.reader_agent.AGENT_NAME,
                action="EXTRACT_INVOICE",
                decision_reason=step_msg,
                status="SUCCESS",
            )
        except (FileValidationError, OCRExtractionError, Exception) as exc:
            elapsed = round((time.perf_counter() - t0) * 1000, 1)
            err_msg = str(exc)
            agent_steps.append(
                {
                    "agent": self.reader_agent.AGENT_NAME,
                    "status": "FAILED",
                    "duration_ms": elapsed,
                    "detail": err_msg,
                }
            )
            self.db.add_audit_log(
                agent_name=self.reader_agent.AGENT_NAME,
                action="EXTRACT_INVOICE",
                decision_reason=f"Failed to read '{filename}'.",
                status="FAILED",
                error_message=err_msg,
            )
            return ProcessingSummary(
                success=False,
                workflow_status="FAILED",
                invoice_data={"source_filename": filename},
                validation_result={},
                decision="ABORT",
                decision_reason=err_msg,
                agent_steps=agent_steps,
                error_message=err_msg,
            )

        # Step 2: ValidationAgent
        t1 = time.perf_counter()
        validation_res = self.validation_agent.validate(
            invoice_dict,
            raw_text=invoice_data.raw_text_preview,
            check_duplicates=True,
        )
        elapsed = round((time.perf_counter() - t1) * 1000, 1)
        val_detail = (
            f"Validation status: {validation_res.status}. "
            + ("; ".join(validation_res.issues) if validation_res.issues else "All checks passed.")
        )
        agent_steps.append(
            {
                "agent": self.validation_agent.AGENT_NAME,
                "status": validation_res.status,
                "duration_ms": elapsed,
                "detail": val_detail,
            }
        )
        self.db.add_audit_log(
            agent_name=self.validation_agent.AGENT_NAME,
            action="VALIDATE_INVOICE",
            decision_reason=val_detail,
            status=validation_res.status,
        )

        # Step 3: DecisionAgent
        t2 = time.perf_counter()
        decision, decision_reason = self.decision_agent.decide(validation_res)
        elapsed = round((time.perf_counter() - t2) * 1000, 1)
        agent_steps.append(
            {
                "agent": self.decision_agent.AGENT_NAME,
                "status": decision,
                "duration_ms": elapsed,
                "detail": decision_reason,
            }
        )
        self.db.add_audit_log(
            agent_name=self.decision_agent.AGENT_NAME,
            action="ROUTE_DECISION",
            decision_reason=f"{decision}: {decision_reason}",
            status="SUCCESS",
        )

        # Step 4: ExecutionAgent
        t3 = time.perf_counter()
        saved_invoice_id: Optional[int] = None
        pending_review_id: Optional[int] = None
        workflow_status = "PENDING_APPROVAL"

        try:
            if decision == DecisionAgent.AUTO_APPROVE:
                try:
                    saved_invoice_id = self.execution_agent.execute_auto_approve(
                        invoice_dict, decision_reason
                    )
                    workflow_status = "APPROVED"
                    exec_detail = f"Saved invoice to database (ID #{saved_invoice_id})."
                except DuplicateInvoiceError as dup_exc:
                    # Safety net if a concurrent duplicate slipped past validation
                    validation_res.is_duplicate = True
                    validation_res.status = "REVIEW_REQUIRED"
                    validation_res.issues.append(str(dup_exc))
                    pending_review_id = self.execution_agent.execute_queue_for_approval(
                        invoice_dict, validation_res, str(dup_exc)
                    )
                    decision = DecisionAgent.REQUIRE_HUMAN_APPROVAL
                    decision_reason = str(dup_exc)
                    workflow_status = "PENDING_APPROVAL"
                    exec_detail = f"Database duplicate guard triggered; queued as Review #{pending_review_id}."
            elif decision == DecisionAgent.REJECT:
                pending_review_id = self.execution_agent.execute_auto_reject(
                    invoice_dict, validation_res, decision_reason
                )
                workflow_status = "REJECTED"
                exec_detail = f"Invoice rejected and logged (Ref #{pending_review_id}); not saved to invoices table."
            else:
                pending_review_id = self.execution_agent.execute_queue_for_approval(
                    invoice_dict, validation_res, decision_reason
                )
                workflow_status = "PENDING_APPROVAL"
                exec_detail = f"Queued for human approval in Approval Center (Review #{pending_review_id})."

            elapsed = round((time.perf_counter() - t3) * 1000, 1)
            agent_steps.append(
                {
                    "agent": self.execution_agent.AGENT_NAME,
                    "status": workflow_status,
                    "duration_ms": elapsed,
                    "detail": exec_detail,
                }
            )
            return ProcessingSummary(
                success=True,
                workflow_status=workflow_status,
                invoice_data=invoice_dict,
                validation_result=validation_res.to_dict(),
                decision=decision,
                decision_reason=decision_reason,
                saved_invoice_id=saved_invoice_id,
                pending_review_id=pending_review_id,
                agent_steps=agent_steps,
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - t3) * 1000, 1)
            err_msg = f"Execution failed: {exc}"
            agent_steps.append(
                {
                    "agent": self.execution_agent.AGENT_NAME,
                    "status": "FAILED",
                    "duration_ms": elapsed,
                    "detail": err_msg,
                }
            )
            self.db.add_audit_log(
                agent_name=self.execution_agent.AGENT_NAME,
                action="EXECUTION_ERROR",
                decision_reason="Database or execution failure.",
                status="FAILED",
                error_message=err_msg,
            )
            return ProcessingSummary(
                success=False,
                workflow_status="FAILED",
                invoice_data=invoice_dict,
                validation_result=validation_res.to_dict(),
                decision=decision,
                decision_reason=decision_reason,
                agent_steps=agent_steps,
                error_message=err_msg,
            )
