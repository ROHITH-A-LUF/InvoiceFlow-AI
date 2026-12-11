"""Structured data models for InvoiceFlow AI."""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class LineItem:
    description: str = ""
    quantity: float = 1.0
    unit_price: float = 0.0
    amount: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class InvoiceData:
    vendor_name: str = ""
    invoice_number: str = ""
    invoice_date: str = ""
    due_date: str = ""
    gstin: str = ""
    subtotal: float = 0.0
    gst_amount: float = 0.0
    total_amount: float = 0.0
    currency: str = "INR"
    line_items: List[Dict[str, Any]] = field(default_factory=list)
    source_filename: str = ""
    extraction_method: str = "deterministic_fallback"
    raw_text_preview: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "vendor_name": self.vendor_name,
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date,
            "due_date": self.due_date,
            "gstin": self.gstin,
            "subtotal": round(float(self.subtotal or 0.0), 2),
            "gst_amount": round(float(self.gst_amount or 0.0), 2),
            "total_amount": round(float(self.total_amount or 0.0), 2),
            "currency": self.currency or "INR",
            "line_items": self.line_items or [],
            "source_filename": self.source_filename,
            "extraction_method": self.extraction_method,
        }


@dataclass
class ValidationResult:
    status: str  # VALID | REVIEW_REQUIRED | REJECTED
    is_valid: bool
    is_duplicate: bool = False
    duplicate_invoice_id: Optional[int] = None
    missing_fields: List[str] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    calculated_total: Optional[float] = None
    confidence_score: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AuditLogRecord:
    invoice_id: Optional[int]
    agent_name: str
    action: str
    decision_reason: str
    status: str
    error_message: str = ""
    timestamp: str = ""


@dataclass
class ApprovalRecord:
    invoice_id: int
    decision: str
    reviewer: str
    comments: str = ""
    timestamp: str = ""


@dataclass
class ProcessingSummary:
    success: bool
    workflow_status: str  # APPROVED | PENDING_APPROVAL | REJECTED | FAILED
    invoice_data: Dict[str, Any]
    validation_result: Dict[str, Any]
    decision: str
    decision_reason: str
    saved_invoice_id: Optional[int] = None
    pending_review_id: Optional[int] = None
    agent_steps: List[Dict[str, Any]] = field(default_factory=list)
    error_message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
