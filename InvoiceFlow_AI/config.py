"""Central configuration for InvoiceFlow AI."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
SAMPLE_INVOICES_DIR = BASE_DIR / "sample_invoices"
UPLOAD_TEMP_DIR = DATA_DIR / "uploads"

DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_INVOICES_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_TEMP_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("INVOICEFLOW_DB_PATH", str(DATA_DIR / "invoiceflow.db")))

# File upload & safety constraints
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"}
MAX_FILE_SIZE_MB = 10
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
MAX_EXTRACTED_TEXT_CHARS = 30000

# AI configuration (never logged or exposed to frontend)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()

# Numerical validation tolerance (to handle minor rounding differences)
CALCULATION_TOLERANCE = 1.0
HIGH_VALUE_THRESHOLD = 500000.0
DEFAULT_CURRENCY = "INR"
