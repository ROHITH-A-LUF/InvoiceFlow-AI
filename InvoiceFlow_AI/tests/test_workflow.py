"""End-to-end workflow tests for Orchestrator, synthetic PDFs/images, and human approval."""

from pathlib import Path

import pytest

from agents.orchestrator import Orchestrator
from database.db import DatabaseManager
from services.ocr_service import FileValidationError
from services.sample_generator import ensure_sample_invoices


def test_end_to_end_valid_duplicate_invalid_and_human_approval(tmp_path: Path):
    db = DatabaseManager(tmp_path / "workflow.db")
    sample_paths = ensure_sample_invoices(tmp_path / "samples")
    orchestrator = Orchestrator(db=db)

    # 1. Valid PDF -> Auto-approved and saved to invoices table
    valid_bytes = sample_paths["valid_pdf"].read_bytes()
    res1 = orchestrator.process_invoice(sample_paths["valid_pdf"].name, valid_bytes)
    assert res1.success is True
    assert res1.workflow_status == "APPROVED"
    assert res1.saved_invoice_id is not None
    assert len(db.get_invoices()) == 1

    # 2. Duplicate PDF -> Flagged and queued in pending_reviews (NOT inserted into invoices)
    dup_bytes = sample_paths["duplicate_pdf"].read_bytes()
    res2 = orchestrator.process_invoice(sample_paths["duplicate_pdf"].name, dup_bytes)
    assert res2.success is True
    assert res2.workflow_status == "PENDING_APPROVAL"
    assert res2.saved_invoice_id is None
    assert res2.pending_review_id is not None
    assert res2.validation_result["is_duplicate"] is True
    assert len(db.get_invoices()) == 1

    # Human tries to approve duplicate without changing invoice number -> blocked!
    ok_dup, msg_dup, _ = orchestrator.execution_agent.execute_human_decision(
        review_id=res2.pending_review_id,
        decision="APPROVED",
        reviewer="Test Reviewer",
    )
    assert ok_dup is False
    assert "duplicate" in msg_dup.lower()

    # Human rejects the duplicate -> cleanly resolved as REJECTED
    ok_rej, _, _ = orchestrator.execution_agent.execute_human_decision(
        review_id=res2.pending_review_id,
        decision="REJECTED",
        reviewer="Test Reviewer",
        comments="Confirmed duplicate invoice.",
    )
    assert ok_rej is True
    assert len(db.get_invoices()) == 1

    # 3. Invalid PDF (math mismatch + invalid GSTIN + prompt injection) -> Pending approval
    inv_bytes = sample_paths["invalid_pdf"].read_bytes()
    res3 = orchestrator.process_invoice(sample_paths["invalid_pdf"].name, inv_bytes)
    assert res3.success is True
    assert res3.workflow_status == "PENDING_APPROVAL"
    assert res3.pending_review_id is not None
    assert len(db.get_invoices()) == 1  # Still NOT saved before human approval

    # Human fixes the total amount (5000 + 900 = 5900) and GSTIN, then approves
    # Note: raw_text prompt injection was during extraction; edited fields pass validation
    ok_fix, _, saved_id_3 = orchestrator.execution_agent.execute_human_decision(
        review_id=res3.pending_review_id,
        decision="APPROVED",
        updated_fields={
            "total_amount": 5900.0,
            "gstin": "29ABCDE1234F1Z5",
        },
        reviewer="Finance Admin",
        comments="Corrected total and GSTIN after vendor verification.",
    )
    assert ok_fix is True
    assert saved_id_3 is not None
    assert len(db.get_invoices()) == 2

    # 4. Audit logs recorded across all steps
    logs = db.get_audit_logs(limit=50)
    agent_names = {log["agent_name"] for log in logs}
    assert "InvoiceReaderAgent" in agent_names
    assert "ValidationAgent" in agent_names
    assert "DecisionAgent" in agent_names
    assert "ExecutionAgent" in agent_names


def test_corrupted_pdf_and_invalid_extension_handled_safely(tmp_path: Path):
    db = DatabaseManager(tmp_path / "errors.db")
    orchestrator = Orchestrator(db=db)

    # Bad extension
    res_ext = orchestrator.process_invoice("malware.exe", b"MZ...")
    assert res_ext.success is False
    assert res_ext.workflow_status == "FAILED"
    assert "Unsupported file type" in res_ext.error_message

    # Corrupted PDF
    res_corrupt = orchestrator.process_invoice("broken.pdf", b"%PDF-corrupt-bytes")
    assert res_corrupt.success is False
    assert res_corrupt.workflow_status == "FAILED"
    assert res_corrupt.error_message


def test_image_invoice_ocr_workflow(tmp_path: Path):
    db = DatabaseManager(tmp_path / "img_workflow.db")
    sample_paths = ensure_sample_invoices(tmp_path / "samples")
    orchestrator = Orchestrator(db=db)

    img_bytes = sample_paths["image_png"].read_bytes()
    res = orchestrator.process_invoice(sample_paths["image_png"].name, img_bytes)
    assert res.success is True
    assert res.workflow_status == "APPROVED"
    assert res.invoice_data["vendor_name"] == "Veridian Systems LLP"
    assert res.invoice_data["invoice_number"] == "INV-IMG-2045"
    assert res.invoice_data["total_amount"] == 29500.0
    assert res.saved_invoice_id is not None
