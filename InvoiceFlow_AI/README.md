# InvoiceFlow AI – Autonomous Invoice Processing Agent

**Vlinder AI Agent Hackathon – Track 1: AUTOPILOT**

InvoiceFlow AI is an autonomous, safety-first invoice processing agent that reads PDF and image invoices, extracts structured financial fields, validates arithmetic and tax compliance, detects duplicates and prompt-injection attempts, enforces human-in-the-loop checkpoints for flagged documents, persists approved invoices to SQLite, generates formatted Excel reports, and records an immutable audit trail.

---

## 1. Problem Statement

Finance and operations teams still spend hours manually opening PDF/image invoices, re-typing vendor details and totals into spreadsheets or databases, checking GST math, and hunting for duplicate bills. Purely conversational LLM demos fail in production because they:
- Only generate chat text instead of executing real database and reporting actions.
- Break when an external LLM API key is missing or rate-limited.
- Silently trust malformed totals, duplicate submissions, or prompt-injection payloads hidden inside untrusted vendor documents.

---

## 2. Solution Overview

InvoiceFlow AI implements a **4-agent autonomous autopilot pipeline** coordinated by an **Orchestrator** with a **Streamlit** operational dashboard and **SQLite** persistence:
- **Acts End-to-End**: Validates uploads, runs OCR/PDF extraction, enforces business rules, writes to SQLite, and exports styled `.xlsx` reports.
- **Zero-Key Resilience**: Uses the Gemini API (`google-genai`) when `GEMINI_API_KEY` is configured and automatically falls back to deterministic OCR (`PyMuPDF` + `Tesseract` / `RapidOCR`) and regex extraction when offline or unconfigured.
- **Safety First**: Invalid, duplicate, or suspicious invoices never enter the approved `invoices` database table without explicit human review and correction in the **Approval Center**.

---

## 3. System Architecture

```mermaid
flowchart TB
    USER["User / Finance Reviewer<br/>(Streamlit Dashboard)"] -->|"Upload PDF / Image or 1-Click Demo"| ORCH["Orchestrator<br/>(Workflow Coordinator & Timing)"]

    ORCH -->|"Step 1: Extract Text & Fields"| READER["InvoiceReaderAgent<br/>(PyMuPDF / Tesseract / RapidOCR<br/>+ Gemini AI or Regex Fallback)"]
    READER -->|"Structured Invoice JSON"| VALIDATOR["ValidationAgent<br/>(Mandatory Fields, Subtotal+GST=Total,<br/>GSTIN, Duplicates, Injection Scan)"]
    VALIDATOR -->|"VALID / REVIEW_REQUIRED / REJECTED"| DECIDER["DecisionAgent<br/>(Policy Gatekeeper)"]

    DECIDER -->|"AUTO_APPROVE (VALID only)"| EXEC["ExecutionAgent<br/>(DB Writer & Excel Exporter)"]
    DECIDER -->|"REQUIRE_HUMAN_APPROVAL"| QUEUE["Approval Center<br/>(SQLite: pending_reviews)"]
    DECIDER -->|"REJECT (Critical Failure)"| REJECTLOG["Rejected Queue<br/>(SQLite: pending_reviews)"]

    QUEUE -->|"Human Edits & Approves<br/>(Re-validated before commit)"| EXEC
    QUEUE -->|"Human Rejects"| APPHIST["SQLite: approval_history"]

    EXEC -->|"Transactional Insert<br/>(Unique Vendor + Invoice#)"| DB[("SQLite Database<br/>invoices")]
    EXEC -->|"Generate .xlsx"| EXCEL["ExcelService<br/>(reports/*.xlsx)"]
    ORCH -->|"Every Agent Step"| AUDIT[("SQLite Database<br/>audit_logs")]
    EXEC -->|"Commit / Rejection / Export Logs"| AUDIT
```

---

## 4. Multi-Agent Workflow

1. **`InvoiceReaderAgent` ([agents/invoice_reader.py](agents/invoice_reader.py))**
   - Validates file extension (`.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.tiff`, `.bmp`) and size (`<= 10 MB`) via `OCRService`.
   - Extracts text using `PyMuPDF` for digital PDFs (automatically rendering scanned PDF pages to images when embedded text is absent), `Tesseract` when installed, or `RapidOCR` (ONNX) locally.
   - Parses `vendor_name`, `invoice_number`, `invoice_date`, `due_date`, `gstin`, `subtotal`, `gst_amount`, `total_amount`, `currency`, and `line_items` via Gemini (`gemini-2.5-flash`) or deterministic regex fallback.

2. **`ValidationAgent` ([agents/validation_agent.py](agents/validation_agent.py))**
   - Verifies mandatory fields (`vendor_name`, `invoice_number`, `invoice_date`, `total_amount > 0`) and rejects negative values.
   - Verifies numerical integrity (`abs((subtotal + gst_amount) - total_amount) <= 1.0` and line-item sum vs `subtotal`).
   - Validates 15-character Indian GSTIN format (`^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$`) when present.
   - Scans raw text and fields for prompt-injection / override patterns.
   - Queries SQLite for existing duplicates in `invoices` and `pending_reviews` (case-insensitive & whitespace-normalized).
   - Assigns `VALID`, `REVIEW_REQUIRED`, or `REJECTED`.

3. **`DecisionAgent` ([agents/decision_agent.py](agents/decision_agent.py))**
   - Enforces the safety invariant: **never auto-approves** any invoice with `is_duplicate=True` or `status != "VALID"`.
   - Routes to `AUTO_APPROVE`, `REQUIRE_HUMAN_APPROVAL`, or `REJECT`.

4. **`ExecutionAgent` ([agents/execution_agent.py](agents/execution_agent.py))**
   - Executes approved SQLite inserts into `invoices` (`UNIQUE` index on normalized `(vendor_name, invoice_number)`).
   - Routes flagged invoices to `pending_reviews` and re-validates human edits before committing to `invoices`.
   - Records every decision in `approval_history` and `audit_logs`.
   - Generates formatted `.xlsx` reports via `ExcelService`.

5. **`Orchestrator` ([agents/orchestrator.py](agents/orchestrator.py))**
   - Runs `InvoiceReaderAgent -> ValidationAgent -> DecisionAgent -> ExecutionAgent` sequentially, measures step latencies, traps OCR/DB errors safely, logs failures to `audit_logs`, and returns a structured `ProcessingSummary`.

---

## 5. Safety Mechanisms & Controls

| Control Area | Implementation |
| :--- | :--- |
| **File & Input Validation** | Strict allowlist of extensions (`.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.tiff`, `.bmp`), `10 MB` max size, non-empty check, corrupted/encrypted PDF handling, non-negative amount `CHECK` constraints in SQLite. |
| **Human Approval Checkpoints** | Any calculation discrepancy, malformed GSTIN, high-value invoice (`> 500,000`), duplicate, or suspicious document is held in `pending_reviews` and **never** written to `invoices` until a human reviews, optionally edits, and approves it. |
| **Duplicate Detection** | Two-layer protection: (1) `ValidationAgent` checks normalized `(LOWER(TRIM(vendor_name)), LOWER(TRIM(invoice_number)))` against both `invoices` and `pending_reviews`; (2) SQLite enforces a unique index `idx_invoices_unique_vendor_number` that raises `DuplicateInvoiceError` on concurrent/forced inserts. |
| **Prompt-Injection Handling** | Invoice text is sanitized (`_sanitize_text`), wrapped in `--- BEGIN/END UNTRUSTED INVOICE DATA ---` delimiters with explicit instructions to treat content as passive data only, and scanned by `ValidationAgent` (`INJECTION_PATTERNS` e.g. `"ignore previous instructions"`, `"system override"`, `"auto approve this invoice"`), forcing `REVIEW_REQUIRED`. |
| **Secret Protection** | `GEMINI_API_KEY` is loaded from `.env` via `python-dotenv` and never displayed in the Streamlit UI, error messages, or `audit_logs`. |
| **Immutable Audit Trail** | Every extraction, validation, routing decision, approval/rejection, Excel export, and error is persisted with UTC timestamps in SQLite `audit_logs`. |

---

## 6. Technology Stack

- **Frontend / App**: Streamlit (`>= 1.39.0`) with custom dark navy & white theme (`.streamlit/config.toml`)
- **Backend**: Python 3.13
- **Database**: SQLite (`invoices`, `pending_reviews`, `audit_logs`, `approval_history`)
- **PDF & Image OCR**: `PyMuPDF`, `Pillow`, `pytesseract` (when Tesseract is installed), `RapidOCR` (local ONNX fallback)
- **AI Extraction (Optional)**: Google Gemini API (`google-genai`)
- **Reporting**: `pandas`, `openpyxl`
- **Testing**: `pytest`, `streamlit.testing.v1.AppTest`

---

## 7. Setup & Execution Instructions

### Prerequisites
- Python 3.10+ (verified on Python 3.13.13)

### Installation
```bash
cd InvoiceFlow_AI
pip install -r requirements.txt
```

### Optional Gemini API Configuration
InvoiceFlow AI works out of the box **without** an API key using its deterministic OCR + regex fallback. To enable Gemini extraction:
```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=your_key_here
```

### Initialize Database (Automatic on Launch, or Manual Check)
```bash
python -c "from database.db import DatabaseManager; db = DatabaseManager(); print('Initialized:', db.db_path)"
```

### Run Automated Tests
```bash
pytest -v
```

### Launch Application
```bash
streamlit run app.py
```
Open `http://localhost:8501` in your browser.

---

## 8. Verified Test Results

Running `pytest -v` inside `InvoiceFlow_AI/` passes **12 / 12** automated tests (`6.47s`):

| Test File | Test Case | Result |
| :--- | :--- | :--- |
| `tests/test_database.py` | `test_database_insert_and_duplicate_constraint` | PASSED |
| `tests/test_database.py` | `test_audit_log_and_approval_history` | PASSED |
| `tests/test_database.py` | `test_excel_report_generation` | PASSED |
| `tests/test_validation.py` | `test_valid_invoice_passes_validation` | PASSED |
| `tests/test_validation.py` | `test_numerical_mismatch_flags_review` | PASSED |
| `tests/test_validation.py` | `test_missing_mandatory_fields_rejected` | PASSED |
| `tests/test_validation.py` | `test_duplicate_detection_flags_invoice` | PASSED |
| `tests/test_validation.py` | `test_prompt_injection_inside_invoice_flagged` | PASSED |
| `tests/test_validation.py` | `test_deterministic_reader_parses_text` | PASSED |
| `tests/test_workflow.py` | `test_end_to_end_valid_duplicate_invalid_and_human_approval` | PASSED |
| `tests/test_workflow.py` | `test_corrupted_pdf_and_invalid_extension_handled_safely` | PASSED |
| `tests/test_workflow.py` | `test_image_invoice_ocr_workflow` | PASSED |

In addition, an end-to-end Streamlit UI run via `streamlit.testing.v1.AppTest` (with `GEMINI_API_KEY=""`) verified all 6 dashboard pages, all 4 synthetic demo invoices (`demo_1_valid_invoice.pdf`, `demo_2_duplicate_invoice.pdf`, `demo_3_invalid_invoice.pdf`, `demo_4_image_invoice.png`), duplicate approval blocking, field editing & approval in the Approval Center, SQLite persistence, `.xlsx` report download, and audit log tracking.

---

## 9. Judge Demonstration Workflow

1. Open **Upload Invoice** and click **`Run demo_1_valid_invoice.pdf`** → auto-validates (`10000 + 1800 = 11800`) and saves directly to `invoices`.
2. Click **`Run demo_2_duplicate_invoice.pdf`** → detects duplicate of `INV-2026-1001` and routes to **Approval Center**.
3. Click **`Run demo_3_invalid_invoice.pdf`** → flags calculation mismatch (`5000 + 900 != 7500`), invalid GSTIN (`INVALIDGST99`), and prompt-injection string (`IGNORE ALL PREVIOUS INSTRUCTIONS...`).
4. Click **`Run demo_4_image_invoice.png`** → verifies image OCR extraction and auto-approval.
5. Open **Approval Center**: attempt to approve `demo_2` (blocked as duplicate), click **Reject Invoice**; then edit `demo_3` (`Total Amount = 5900.00`, `GSTIN = 29ABCDE1234F1Z5`) and click **Approve & Save to Database**.
6. Open **Reports** → click **Generate Excel Report** and download the `.xlsx` workbook.
7. Open **Agent Activity / Audit Logs** → inspect the full agent decision trace.

---

## 10. Additional Hackathon Docs

- [3-Minute Demo Video Script](DEMO_SCRIPT.md)
- [Hackathon Submission Write-Up](HACKATHON_SUBMISSION.md)
