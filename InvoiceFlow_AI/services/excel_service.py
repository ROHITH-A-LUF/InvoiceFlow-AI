"""Excel report generation service using Pandas and OpenPyXL."""

from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from config import REPORTS_DIR


class ExcelService:
    """Generates styled Excel reports from invoice records."""

    REPORT_COLUMNS = [
        ("invoice_number", "Invoice Number"),
        ("vendor_name", "Vendor"),
        ("invoice_date", "Date"),
        ("due_date", "Due Date"),
        ("gstin", "GSTIN"),
        ("subtotal", "Subtotal"),
        ("gst_amount", "GST"),
        ("total_amount", "Total"),
        ("currency", "Currency"),
        ("status", "Status"),
        ("source_filename", "Source File"),
        ("created_at", "Created At"),
    ]

    def __init__(self, reports_dir: Path = REPORTS_DIR) -> None:
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def build_dataframe(self, records: List[Dict[str, Any]]) -> pd.DataFrame:
        rows = []
        for rec in records:
            row = {}
            for key, label in self.REPORT_COLUMNS:
                val = rec.get(key, "")
                if key in ("subtotal", "gst_amount", "total_amount"):
                    try:
                        val = round(float(val or 0.0), 2)
                    except (TypeError, ValueError):
                        val = 0.0
                row[label] = val
            rows.append(row)

        if not rows:
            return pd.DataFrame(columns=[label for _, label in self.REPORT_COLUMNS])
        return pd.DataFrame(rows)

    def generate_excel_report(
        self,
        records: List[Dict[str, Any]],
        filename_prefix: str = "invoiceflow_report",
    ) -> Tuple[Path, bytes]:
        """
        Generate an Excel (.xlsx) report file on disk and return (file_path, file_bytes).
        """
        df = self.build_dataframe(records)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = self.reports_dir / f"{filename_prefix}_{timestamp}.xlsx"

        buffer = BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Invoices")
            ws = writer.sheets["Invoices"]

            header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
            header_font = Font(color="FFFFFF", bold=True, size=11)
            thin_border = Border(
                left=Side(style="thin", color="CBD5E1"),
                right=Side(style="thin", color="CBD5E1"),
                top=Side(style="thin", color="CBD5E1"),
                bottom=Side(style="thin", color="CBD5E1"),
            )

            for col_idx in range(1, len(self.REPORT_COLUMNS) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.border = thin_border

            # Format numeric columns and borders
            numeric_cols = {"Subtotal", "GST", "Total"}
            col_names = [label for _, label in self.REPORT_COLUMNS]
            for row_idx in range(2, len(df) + 2):
                for col_idx, col_name in enumerate(col_names, start=1):
                    cell = ws.cell(row=row_idx, column=col_idx)
                    cell.border = thin_border
                    if col_name in numeric_cols:
                        cell.number_format = "#,##0.00"
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                    elif col_name in ("Status", "Currency", "Date", "Due Date"):
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center")

            # Add totals summary row when records exist
            if len(df) > 0:
                total_row = len(df) + 2
                ws.cell(row=total_row, column=1, value="TOTAL").font = Font(bold=True)
                for col_name in ("Subtotal", "GST", "Total"):
                    c_idx = col_names.index(col_name) + 1
                    col_letter = get_column_letter(c_idx)
                    cell = ws.cell(
                        row=total_row,
                        column=c_idx,
                        value=f"=SUM({col_letter}2:{col_letter}{total_row - 1})",
                    )
                    cell.font = Font(bold=True)
                    cell.number_format = "#,##0.00"
                    cell.fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")

            # Auto-fit column widths
            for col_idx, col_name in enumerate(col_names, start=1):
                max_len = len(col_name)
                for row_idx in range(2, len(df) + 2):
                    val = str(ws.cell(row=row_idx, column=col_idx).value or "")
                    if len(val) > max_len:
                        max_len = len(val)
                ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 5, 40)

            ws.freeze_panes = "A2"

        excel_bytes = buffer.getvalue()
        output_path.write_bytes(excel_bytes)
        return output_path, excel_bytes
