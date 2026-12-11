"""Tests for SQLite database constraints, duplicate blocking, audit logs, and Excel export."""

from pathlib import Path

import openpyxl
import pytest

from database.db import DatabaseManager, DuplicateInvoiceError
from services.excel_service import ExcelService


def test_database_insert_and_duplicate_constraint(tmp_path: Path):
    db = DatabaseManager(tmp_path / "test_db.db")
    payload = {
        "vendor_name": "Acme Robotics",
        "invoice_number": "INV-101",
        "invoice_date": "2026-12-01",
        "due_date": "2026-12-15",
        "gstin": "29ABCDE1234F1Z5",
        "subtotal": 2000.0,
        "gst_amount": 360.0,
        "total_amount": 2360.0,
        "currency": "INR",
        "source_filename": "acme.pdf",
    }
    inv_id = db.insert_invoice(payload)
    assert inv_id > 0

    with pytest.raises(DuplicateInvoiceError):
        db.insert_invoice(payload)

    # Case-insensitive & whitespace duplicate check
    with pytest.raises(DuplicateInvoiceError):
        db.insert_invoice({**payload, "vendor_name": " acme robotics ", "invoice_number": "inv-101"})


def test_audit_log_and_approval_history(tmp_path: Path):
    db = DatabaseManager(tmp_path / "test_audit.db")
    log_id = db.add_audit_log(
        agent_name="ExecutionAgent",
        action="SAVE_APPROVED_INVOICE",
        decision_reason="Passed all validation checks.",
        status="SUCCESS",
        invoice_id=1,
    )
    assert log_id > 0
    logs = db.get_audit_logs()
    assert len(logs) == 1
    assert logs[0]["agent_name"] == "ExecutionAgent"
    assert logs[0]["status"] == "SUCCESS"

    app_id = db.add_approval_history(
        invoice_id=1,
        decision="APPROVED",
        reviewer="Finance Lead",
        comments="Verified against PO.",
    )
    assert app_id > 0
    history = db.get_approval_history()
    assert len(history) == 1
    assert history[0]["decision"] == "APPROVED"


def test_excel_report_generation(tmp_path: Path):
    db = DatabaseManager(tmp_path / "test_excel.db")
    db.insert_invoice(
        {
            "vendor_name": "CloudNine Tech",
            "invoice_number": "CN-900",
            "invoice_date": "2026-12-04",
            "due_date": "2026-12-24",
            "gstin": "27ABCDE1234F1Z5",
            "subtotal": 5000.0,
            "gst_amount": 900.0,
            "total_amount": 5900.0,
            "currency": "INR",
            "source_filename": "cn900.pdf",
        }
    )
    records = db.get_invoices()
    excel_svc = ExcelService(reports_dir=tmp_path / "reports")
    out_path, excel_bytes = excel_svc.generate_excel_report(records)

    assert out_path.exists()
    assert len(excel_bytes) > 0

    wb = openpyxl.load_workbook(out_path)
    ws = wb["Invoices"]
    assert ws.cell(row=1, column=1).value == "Invoice Number"
    assert ws.cell(row=2, column=1).value == "CN-900"
    assert ws.cell(row=2, column=2).value == "CloudNine Tech"
    assert ws.cell(row=2, column=8).value == 5900.0
