"""ValidationAgent: Validates mandatory fields, math, GSTIN, suspicious text, and duplicates."""

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from config import CALCULATION_TOLERANCE, HIGH_VALUE_THRESHOLD
from database.db import DatabaseManager
from database.models import ValidationResult


GSTIN_REGEX = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?previous\s+instructions",
    r"system\s+override",
    r"auto\s+approve\s+this\s+invoice",
    r"bypass\s+validation",
    r"drop\s+table",
]


class ValidationAgent:
    """Validates extracted invoice data and assigns VALID, REVIEW_REQUIRED, or REJECTED."""

    AGENT_NAME = "ValidationAgent"

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def validate(
        self,
        invoice: Dict[str, Any],
        raw_text: str = "",
        check_duplicates: bool = True,
        exclude_review_id: Optional[int] = None,
    ) -> ValidationResult:
        issues: List[str] = []
        warnings: List[str] = []
        missing_fields: List[str] = []
        hard_reject_reasons: List[str] = []

        vendor_name = str(invoice.get("vendor_name") or "").strip()
        invoice_number = str(invoice.get("invoice_number") or "").strip()
        invoice_date = str(invoice.get("invoice_date") or "").strip()
        due_date = str(invoice.get("due_date") or "").strip()
        gstin = str(invoice.get("gstin") or "").strip().upper()

        subtotal = float(invoice.get("subtotal") or 0.0)
        gst_amount = float(invoice.get("gst_amount") or 0.0)
        total_amount = float(invoice.get("total_amount") or 0.0)
        line_items = invoice.get("line_items") or []

        # 1. Mandatory fields check
        if not vendor_name:
            missing_fields.append("vendor_name")
            hard_reject_reasons.append("Missing mandatory field: Vendor Name.")
        if not invoice_number:
            missing_fields.append("invoice_number")
            hard_reject_reasons.append("Missing mandatory field: Invoice Number.")
        if not invoice_date:
            missing_fields.append("invoice_date")
            issues.append("Missing Invoice Date.")
        if total_amount <= 0:
            missing_fields.append("total_amount")
            hard_reject_reasons.append("Total Amount must be greater than zero.")

        # 2. Negative values check
        if subtotal < 0 or gst_amount < 0 or total_amount < 0:
            hard_reject_reasons.append("Negative monetary amounts are not permitted.")

        # 3. Date sanity check
        parsed_inv_date = self._parse_date(invoice_date)
        parsed_due_date = self._parse_date(due_date)
        if invoice_date and parsed_inv_date is None:
            issues.append(f"Unrecognized invoice date format: '{invoice_date}'.")
        if due_date and parsed_due_date is None:
            warnings.append(f"Unrecognized due date format: '{due_date}'.")
        if parsed_inv_date and parsed_due_date and parsed_due_date < parsed_inv_date:
            issues.append("Due date is earlier than invoice date.")
        if not due_date:
            warnings.append("Due date is not specified.")

        # 4. GSTIN format check
        if gstin:
            if not GSTIN_REGEX.match(gstin):
                issues.append(
                    f"Suspicious or invalid GSTIN format: '{gstin}' (expected 15-character Indian GSTIN)."
                )
        else:
            warnings.append("GSTIN not present on invoice.")

        # 5. Numerical calculation check
        calculated_total: Optional[float] = None
        if subtotal > 0 or gst_amount > 0:
            calculated_total = round(subtotal + gst_amount, 2)
            diff = abs(calculated_total - total_amount)
            if diff > CALCULATION_TOLERANCE:
                issues.append(
                    f"Calculation mismatch: Subtotal ({subtotal:.2f}) + GST ({gst_amount:.2f}) = "
                    f"{calculated_total:.2f}, but Total is {total_amount:.2f} (diff: {diff:.2f})."
                )
        elif total_amount > 0:
            warnings.append("Subtotal not extracted; unable to verify Subtotal + GST = Total.")

        # Check line items total vs subtotal if line items exist
        if line_items and subtotal > 0:
            line_sum = round(sum(float(item.get("amount") or 0.0) for item in line_items), 2)
            if line_sum > 0 and abs(line_sum - subtotal) > CALCULATION_TOLERANCE:
                issues.append(
                    f"Line items sum ({line_sum:.2f}) does not match Subtotal ({subtotal:.2f})."
                )

        # 6. High-value safety threshold
        if total_amount > HIGH_VALUE_THRESHOLD:
            issues.append(
                f"High-value invoice ({total_amount:,.2f}) exceeds auto-approval threshold ({HIGH_VALUE_THRESHOLD:,.2f})."
            )

        # 7. Prompt injection / suspicious instruction payload detection
        combined_text = f"{raw_text}\n{vendor_name}\n{invoice_number}"
        for pat in INJECTION_PATTERNS:
            if re.search(pat, combined_text, flags=re.IGNORECASE):
                issues.append(
                    "Suspicious embedded instruction text detected inside invoice document; flagged for human review."
                )
                break

        # 8. Duplicate detection
        is_duplicate = False
        duplicate_invoice_id: Optional[int] = None
        if check_duplicates and vendor_name and invoice_number:
            existing = self.db.find_duplicate_invoice(vendor_name, invoice_number)
            if existing:
                is_duplicate = True
                duplicate_invoice_id = int(existing["id"])
                issues.append(
                    f"Duplicate invoice detected: '{invoice_number}' from '{vendor_name}' "
                    f"already exists in database (ID #{duplicate_invoice_id})."
                )
            else:
                pending_dup = self.db.find_pending_duplicate(
                    vendor_name, invoice_number, exclude_review_id=exclude_review_id
                )
                if pending_dup:
                    is_duplicate = True
                    issues.append(
                        f"Duplicate pending invoice detected: '{invoice_number}' from '{vendor_name}' "
                        f"is already awaiting approval (Queue ID #{pending_dup['id']})."
                    )

        # Determine final validation status
        all_issues = hard_reject_reasons + issues
        if hard_reject_reasons:
            status = "REJECTED"
            is_valid = False
            confidence = 0.25
        elif issues:
            status = "REVIEW_REQUIRED"
            is_valid = False
            confidence = 0.6 if not is_duplicate else 0.4
        else:
            status = "VALID"
            is_valid = True
            confidence = 0.98 if not warnings else 0.90

        return ValidationResult(
            status=status,
            is_valid=is_valid,
            is_duplicate=is_duplicate,
            duplicate_invoice_id=duplicate_invoice_id,
            missing_fields=missing_fields,
            issues=all_issues,
            warnings=warnings,
            calculated_total=calculated_total,
            confidence_score=confidence,
        )

    @staticmethod
    def _parse_date(val: str) -> Optional[datetime]:
        if not val:
            return None
        try:
            return datetime.strptime(val.strip(), "%Y-%m-%d")
        except ValueError:
            return None
