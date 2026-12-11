"""SQLite database manager with duplicate protection, review queue, and audit logging."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from config import DB_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DuplicateInvoiceError(Exception):
    """Raised when attempting to insert a duplicate invoice into the database."""


class DatabaseManager:
    """Thread-safe SQLite manager for InvoiceFlow AI."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create required tables, constraints, and indexes if they do not exist."""
        with self.get_connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS invoices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vendor_name TEXT NOT NULL CHECK(length(trim(vendor_name)) > 0),
                    invoice_number TEXT NOT NULL CHECK(length(trim(invoice_number)) > 0),
                    invoice_date TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL DEFAULT '',
                    gstin TEXT NOT NULL DEFAULT '',
                    subtotal REAL NOT NULL DEFAULT 0.0 CHECK(subtotal >= 0),
                    gst_amount REAL NOT NULL DEFAULT 0.0 CHECK(gst_amount >= 0),
                    total_amount REAL NOT NULL DEFAULT 0.0 CHECK(total_amount >= 0),
                    currency TEXT NOT NULL DEFAULT 'INR',
                    status TEXT NOT NULL DEFAULT 'APPROVED' CHECK(status IN ('APPROVED', 'REJECTED', 'PENDING_APPROVAL')),
                    source_filename TEXT NOT NULL DEFAULT '',
                    line_items_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_unique_vendor_number
                ON invoices (LOWER(TRIM(vendor_name)), LOWER(TRIM(invoice_number)));

                CREATE TABLE IF NOT EXISTS pending_reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vendor_name TEXT NOT NULL DEFAULT '',
                    invoice_number TEXT NOT NULL DEFAULT '',
                    invoice_date TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL DEFAULT '',
                    gstin TEXT NOT NULL DEFAULT '',
                    subtotal REAL NOT NULL DEFAULT 0.0,
                    gst_amount REAL NOT NULL DEFAULT 0.0,
                    total_amount REAL NOT NULL DEFAULT 0.0,
                    currency TEXT NOT NULL DEFAULT 'INR',
                    line_items_json TEXT NOT NULL DEFAULT '[]',
                    validation_status TEXT NOT NULL DEFAULT 'REVIEW_REQUIRED',
                    review_status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL'
                        CHECK(review_status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED')),
                    issues_json TEXT NOT NULL DEFAULT '[]',
                    extraction_method TEXT NOT NULL DEFAULT 'deterministic_fallback',
                    source_filename TEXT NOT NULL DEFAULT '',
                    saved_invoice_id INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_id INTEGER,
                    agent_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    decision_reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    error_message TEXT NOT NULL DEFAULT '',
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approval_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_id INTEGER NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('APPROVED', 'REJECTED')),
                    reviewer TEXT NOT NULL DEFAULT 'Human Reviewer',
                    comments TEXT NOT NULL DEFAULT '',
                    timestamp TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _normalize_key(vendor_name: str, invoice_number: str) -> tuple[str, str]:
        return (vendor_name or "").strip().lower(), (invoice_number or "").strip().lower()

    def find_duplicate_invoice(
        self, vendor_name: str, invoice_number: str
    ) -> Optional[Dict[str, Any]]:
        """Check whether an invoice with the same vendor and invoice number already exists."""
        v_norm, inv_norm = self._normalize_key(vendor_name, invoice_number)
        if not v_norm or not inv_norm:
            return None
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM invoices
                WHERE LOWER(TRIM(vendor_name)) = ?
                  AND LOWER(TRIM(invoice_number)) = ?
                LIMIT 1
                """,
                (v_norm, inv_norm),
            ).fetchone()
            return dict(row) if row else None

    def find_pending_duplicate(
        self,
        vendor_name: str,
        invoice_number: str,
        exclude_review_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Check if a matching invoice is already waiting in pending_reviews."""
        v_norm, inv_norm = self._normalize_key(vendor_name, invoice_number)
        if not v_norm or not inv_norm:
            return None
        query = """
            SELECT * FROM pending_reviews
            WHERE review_status = 'PENDING_APPROVAL'
              AND LOWER(TRIM(vendor_name)) = ?
              AND LOWER(TRIM(invoice_number)) = ?
        """
        params: List[Any] = [v_norm, inv_norm]
        if exclude_review_id is not None:
            query += " AND id != ?"
            params.append(exclude_review_id)
        query += " LIMIT 1"
        with self.get_connection() as conn:
            row = conn.execute(query, tuple(params)).fetchone()
            return dict(row) if row else None

    def insert_invoice(self, invoice: Dict[str, Any], status: str = "APPROVED") -> int:
        """Insert a validated/approved invoice into the invoices table with duplicate protection."""
        vendor_name = str(invoice.get("vendor_name", "")).strip()
        invoice_number = str(invoice.get("invoice_number", "")).strip()
        if not vendor_name or not invoice_number:
            raise ValueError("Vendor name and invoice number are required for database insertion.")

        subtotal = float(invoice.get("subtotal") or 0.0)
        gst_amount = float(invoice.get("gst_amount") or 0.0)
        total_amount = float(invoice.get("total_amount") or 0.0)
        if subtotal < 0 or gst_amount < 0 or total_amount < 0:
            raise ValueError("Invoice monetary amounts cannot be negative.")

        line_items = invoice.get("line_items", [])
        line_items_json = (
            line_items if isinstance(line_items, str) else json.dumps(line_items)
        )
        now = utc_now_iso()

        try:
            with self.get_connection() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO invoices (
                        vendor_name, invoice_number, invoice_date, due_date, gstin,
                        subtotal, gst_amount, total_amount, currency, status,
                        source_filename, line_items_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        vendor_name,
                        invoice_number,
                        str(invoice.get("invoice_date", "")).strip(),
                        str(invoice.get("due_date", "")).strip(),
                        str(invoice.get("gstin", "")).strip().upper(),
                        round(subtotal, 2),
                        round(gst_amount, 2),
                        round(total_amount, 2),
                        str(invoice.get("currency", "INR") or "INR").strip().upper(),
                        status,
                        str(invoice.get("source_filename", "")).strip(),
                        line_items_json,
                        now,
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise DuplicateInvoiceError(
                f"Duplicate invoice blocked by database constraint: "
                f"{vendor_name} / {invoice_number}"
            ) from exc

    def create_pending_review(
        self,
        invoice: Dict[str, Any],
        validation_status: str,
        issues: List[str],
    ) -> int:
        """Store a flagged invoice in pending_reviews before human approval."""
        now = utc_now_iso()
        line_items = invoice.get("line_items", [])
        line_items_json = (
            line_items if isinstance(line_items, str) else json.dumps(line_items)
        )
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO pending_reviews (
                    vendor_name, invoice_number, invoice_date, due_date, gstin,
                    subtotal, gst_amount, total_amount, currency, line_items_json,
                    validation_status, review_status, issues_json,
                    extraction_method, source_filename, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?, ?, ?, ?)
                """,
                (
                    str(invoice.get("vendor_name", "")).strip(),
                    str(invoice.get("invoice_number", "")).strip(),
                    str(invoice.get("invoice_date", "")).strip(),
                    str(invoice.get("due_date", "")).strip(),
                    str(invoice.get("gstin", "")).strip().upper(),
                    round(float(invoice.get("subtotal") or 0.0), 2),
                    round(float(invoice.get("gst_amount") or 0.0), 2),
                    round(float(invoice.get("total_amount") or 0.0), 2),
                    str(invoice.get("currency", "INR") or "INR").strip().upper(),
                    line_items_json,
                    validation_status,
                    json.dumps(issues),
                    str(invoice.get("extraction_method", "deterministic_fallback")),
                    str(invoice.get("source_filename", "")).strip(),
                    now,
                    now,
                ),
            )
            return int(cursor.lastrowid)

    def get_pending_reviews(self, review_status: str = "PENDING_APPROVAL") -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM pending_reviews
                WHERE review_status = ?
                ORDER BY id DESC
                """,
                (review_status,),
            ).fetchall()
            results = []
            for r in rows:
                item = dict(r)
                item["issues"] = json.loads(item.get("issues_json") or "[]")
                item["line_items"] = json.loads(item.get("line_items_json") or "[]")
                results.append(item)
            return results

    def get_pending_review_by_id(self, review_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM pending_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["issues"] = json.loads(item.get("issues_json") or "[]")
            item["line_items"] = json.loads(item.get("line_items_json") or "[]")
            return item

    def resolve_pending_review(
        self,
        review_id: int,
        decision: str,
        updated_fields: Optional[Dict[str, Any]] = None,
        saved_invoice_id: Optional[int] = None,
    ) -> None:
        now = utc_now_iso()
        fields = updated_fields or {}
        with self.get_connection() as conn:
            if fields:
                conn.execute(
                    """
                    UPDATE pending_reviews
                    SET vendor_name = COALESCE(?, vendor_name),
                        invoice_number = COALESCE(?, invoice_number),
                        invoice_date = COALESCE(?, invoice_date),
                        due_date = COALESCE(?, due_date),
                        gstin = COALESCE(?, gstin),
                        subtotal = COALESCE(?, subtotal),
                        gst_amount = COALESCE(?, gst_amount),
                        total_amount = COALESCE(?, total_amount),
                        currency = COALESCE(?, currency),
                        review_status = ?,
                        saved_invoice_id = COALESCE(?, saved_invoice_id),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        fields.get("vendor_name"),
                        fields.get("invoice_number"),
                        fields.get("invoice_date"),
                        fields.get("due_date"),
                        fields.get("gstin"),
                        fields.get("subtotal"),
                        fields.get("gst_amount"),
                        fields.get("total_amount"),
                        fields.get("currency"),
                        decision,
                        saved_invoice_id,
                        now,
                        review_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE pending_reviews
                    SET review_status = ?,
                        saved_invoice_id = COALESCE(?, saved_invoice_id),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (decision, saved_invoice_id, now, review_id),
                )

    def add_approval_history(
        self,
        invoice_id: int,
        decision: str,
        reviewer: str = "Human Reviewer",
        comments: str = "",
    ) -> int:
        now = utc_now_iso()
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO approval_history (invoice_id, decision, reviewer, comments, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                (invoice_id, decision, reviewer.strip() or "Human Reviewer", comments.strip(), now),
            )
            return int(cursor.lastrowid)

    def add_audit_log(
        self,
        agent_name: str,
        action: str,
        decision_reason: str,
        status: str,
        invoice_id: Optional[int] = None,
        error_message: str = "",
    ) -> int:
        now = utc_now_iso()
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO audit_logs (
                    invoice_id, agent_name, action, decision_reason, status, error_message, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invoice_id,
                    agent_name,
                    action,
                    decision_reason,
                    status,
                    error_message,
                    now,
                ),
            )
            return int(cursor.lastrowid)

    def get_invoices(
        self,
        search_query: str = "",
        status_filter: str = "ALL",
        start_date: str = "",
        end_date: str = "",
    ) -> List[Dict[str, Any]]:
        """Query saved invoices from the invoices table."""
        query = "SELECT * FROM invoices WHERE 1=1"
        params: List[Any] = []

        if search_query.strip():
            like = f"%{search_query.strip()}%"
            query += " AND (vendor_name LIKE ? OR invoice_number LIKE ?)"
            params.extend([like, like])

        if status_filter and status_filter != "ALL":
            query += " AND status = ?"
            params.append(status_filter)

        if start_date:
            query += " AND invoice_date >= ?"
            params.append(start_date)

        if end_date:
            query += " AND invoice_date <= ?"
            params.append(end_date)

        query += " ORDER BY id DESC"
        with self.get_connection() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            results = []
            for r in rows:
                item = dict(r)
                item["line_items"] = json.loads(item.get("line_items_json") or "[]")
                results.append(item)
            return results

    def get_all_tracked_records(
        self,
        search_query: str = "",
        status_filter: str = "ALL",
        start_date: str = "",
        end_date: str = "",
    ) -> List[Dict[str, Any]]:
        """Return unified view of saved invoices plus pending/rejected review queue items."""
        records: List[Dict[str, Any]] = []

        if status_filter in ("ALL", "APPROVED"):
            for inv in self.get_invoices(search_query, "APPROVED", start_date, end_date):
                inv["record_source"] = "Database (invoices)"
                records.append(inv)

        if status_filter in ("ALL", "PENDING_APPROVAL", "REJECTED"):
            query = """
                SELECT * FROM pending_reviews
                WHERE review_status IN ('PENDING_APPROVAL', 'REJECTED')
            """
            params: List[Any] = []
            if status_filter in ("PENDING_APPROVAL", "REJECTED"):
                query = "SELECT * FROM pending_reviews WHERE review_status = ?"
                params.append(status_filter)
            if search_query.strip():
                like = f"%{search_query.strip()}%"
                query += " AND (vendor_name LIKE ? OR invoice_number LIKE ?)"
                params.extend([like, like])
            if start_date:
                query += " AND invoice_date >= ?"
                params.append(start_date)
            if end_date:
                query += " AND invoice_date <= ?"
                params.append(end_date)
            query += " ORDER BY id DESC"

            with self.get_connection() as conn:
                rows = conn.execute(query, tuple(params)).fetchall()
                for r in rows:
                    item = dict(r)
                    item["status"] = item["review_status"]
                    item["line_items"] = json.loads(item.get("line_items_json") or "[]")
                    item["record_source"] = "Review Queue"
                    records.append(item)

        records.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return records

    def get_audit_logs(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_approval_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM approval_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_dashboard_metrics(self) -> Dict[str, Any]:
        with self.get_connection() as conn:
            approved_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(total_amount), 0.0) AS total_val
                FROM invoices WHERE status = 'APPROVED'
                """
            ).fetchone()
            pending_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, COALESCE(SUM(total_amount), 0.0) AS total_val
                FROM pending_reviews WHERE review_status = 'PENDING_APPROVAL'
                """
            ).fetchone()
            rejected_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM pending_reviews WHERE review_status = 'REJECTED'
                """
            ).fetchone()

            approved_count = int(approved_row["cnt"])
            pending_count = int(pending_row["cnt"])
            rejected_count = int(rejected_row["cnt"])
            total_processed = approved_count + pending_count + rejected_count
            total_value = float(approved_row["total_val"])

            return {
                "total_processed": total_processed,
                "approved_count": approved_count,
                "pending_count": pending_count,
                "rejected_count": rejected_count,
                "approved_total_value": round(total_value, 2),
                "pending_total_value": round(float(pending_row["total_val"]), 2),
            }
