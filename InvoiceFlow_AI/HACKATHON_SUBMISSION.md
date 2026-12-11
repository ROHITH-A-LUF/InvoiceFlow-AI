# InvoiceFlow AI – Vlinder Hackathon Submission Write-Up

**Track**: Track 1 – AUTOPILOT  
**Project**: InvoiceFlow AI – Autonomous Invoice Processing Agent

---

## 1. Problem

Small and mid-sized finance teams process hundreds of vendor invoices arriving as digital PDFs, scanned documents, and images. Manual processing causes three recurring bottlenecks:
1. **Repetitive data entry** across vendor names, invoice numbers, dates, GSTINs, line items, and totals.
2. **Silent financial errors**, including mismatched subtotals/taxes and accidental double-payments from duplicate invoices.
3. **Fragile AI automation**, where prompt-only wrappers fail when API keys are unavailable, hallucinate approval decisions, or cannot execute real database and reporting workflows.

---

## 2. Solution & Innovation

**InvoiceFlow AI** is a deterministic-first, AI-enhanced **autonomous invoice autopilot** that executes the full invoice lifecycle from document upload to SQLite persistence and Excel reporting:
- **Action-Oriented Multi-Agent Architecture**: Rather than generating chat responses, specialized agents extract data, verify accounting math, enforce policy gates, execute SQLite transactions, and produce formatted `.xlsx` spreadsheets.
- **Hybrid AI + Zero-Dependency Fallback**: When `GEMINI_API_KEY` is configured, `InvoiceReaderAgent` uses Gemini (`gemini-2.5-flash`) for structured JSON extraction; when no API key is present or an API call fails, it seamlessly falls back to `PyMuPDF` + `Tesseract` / local ONNX `RapidOCR` + regex extraction so the system never stalls.
- **Built-in Prompt-Injection Resilience**: Vendor invoices are treated strictly as untrusted data, preventing adversarial text embedded inside PDFs from hijacking approval decisions.

---

## 3. Architecture Overview

```text
[Upload / Demo Invoice]
         │
         ▼
   [Orchestrator] ──────────────────────────────────────┐
         │                                              │
         ├──► 1. InvoiceReaderAgent (PyMuPDF/OCR + AI/Regex)
         ├──► 2. ValidationAgent (Fields, Math, GSTIN, Duplicates, Injection)
         ├──► 3. DecisionAgent (AUTO_APPROVE | REQUIRE_HUMAN_APPROVAL | REJECT)
         └──► 4. ExecutionAgent                             │
                   ├── VALID ──► SQLite: invoices           │
                   ├── FLAGGED ► Approval Center (pending_reviews)
                   │                └── Human Edit & Approve ──► SQLite: invoices
                   └── REPORTS ► ExcelService (.xlsx)       │
                                                            ▼
                                               [SQLite: audit_logs]
```

- **Database Schema (`database/db.py`)**:
  - `invoices`: Approved records with `CHECK` constraints on non-negative amounts and a case-insensitive unique index on `(LOWER(TRIM(vendor_name)), LOWER(TRIM(invoice_number)))`.
  - `pending_reviews`: Staging queue holding flagged invoices **prior** to database insertion.
  - `approval_history`: Reviewer decisions, names, comments, and timestamps.
  - `audit_logs`: Immutable trace of every agent action, decision rationale, status, and error.

---

## 4. Safety, Control & Human Checkpoints

1. **Pre-Commit Human Gate**: Flagged, duplicate, or suspicious invoices never enter the `invoices` table automatically. They are held in `pending_reviews` and displayed in the **Approval Center**, where reviewers can correct extracted values or reject the record. Re-validation runs again before any edited record is committed.
2. **Two-Layer Duplicate Defense**: `ValidationAgent` detects duplicates against both `invoices` and `pending_reviews`, and SQLite enforces `idx_invoices_unique_vendor_number` at the storage layer.
3. **Untrusted Document Handling**: Control characters are stripped, Gemini prompts isolate document text inside explicit untrusted delimiters, and `ValidationAgent` flags override phrases (`"ignore previous instructions"`, `"system override"`, `"auto approve this invoice"`).
4. **Input & Secret Hygiene**: Upload extensions and file sizes (`<= 10 MB`) are strictly validated, corrupted/encrypted PDFs are caught gracefully, and `GEMINI_API_KEY` is never exposed to the UI or logs.

---

## 5. Evidence of Functionality

- **Automated Test Suite (`pytest -v`)**: **12 passed, 0 failed** (`6.47s`) covering unit validation, SQLite duplicate constraints, audit logging, `.xlsx` generation, corrupted file handling, PNG image OCR, and full end-to-end human approval/rejection workflows.
- **Live End-to-End Streamlit Verification (`streamlit.testing.v1.AppTest` with `GEMINI_API_KEY=""`)**:
  - Processed `demo_1_valid_invoice.pdf` and `demo_4_image_invoice.png` autonomously into SQLite `invoices`.
  - Caught `demo_2_duplicate_invoice.pdf`, blocked accidental approval in the Approval Center, and verified rejection logging.
  - Flagged `demo_3_invalid_invoice.pdf` (total mismatch + invalid GSTIN + prompt injection), edited fields in Approval Center, re-validated, and persisted to SQLite.
  - Verified `3` approved rows in `invoices`, `2` records in `approval_history`, `19` entries in `audit_logs`, and a valid multi-row `.xlsx` workbook generated via `Reports` (`openpyxl`-verified).
- **Live Server Check**: `streamlit run app.py` verified serving `200 ok` on `/_stcore/health` and `200` on `http://localhost:8501`.
