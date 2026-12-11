"""InvoiceFlow AI - Autonomous Invoice Processing Agent (Streamlit Application)."""

from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from agents.orchestrator import Orchestrator
from config import ALLOWED_EXTENSIONS, GEMINI_API_KEY, MAX_FILE_SIZE_MB, REPORTS_DIR
from database.db import DatabaseManager
from services.sample_generator import ensure_sample_invoices, get_demo_invoices


st.set_page_config(
    page_title="InvoiceFlow AI | Autonomous Invoice Agent",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Premium Dark Navy & White UI with Blue/Green Accents
st.markdown(
    """
    <style>
    .stApp {
        background: linear-gradient(180deg, #070D1F 0%, #0B142C 100%);
        color: #F8FAFC;
    }
    section[data-testid="stSidebar"] {
        background-color: #091024;
        border-right: 1px solid #1E293B;
    }
    .kpi-card {
        background: linear-gradient(145deg, #111C38 0%, #0D162D 100%);
        border: 1px solid #1E3A5F;
        border-radius: 12px;
        padding: 18px 20px;
        box-shadow: 0 4px 20px rgba(0, 0, 0, 0.25);
    }
    .kpi-label {
        color: #94A3B8;
        font-size: 0.82rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        margin-bottom: 6px;
    }
    .kpi-value {
        color: #FFFFFF;
        font-size: 1.85rem;
        font-weight: 700;
        line-height: 1.2;
    }
    .kpi-sub {
        color: #38BDF8;
        font-size: 0.8rem;
        margin-top: 6px;
    }
    .agent-step {
        background: #101A34;
        border-left: 4px solid #3B82F6;
        border-radius: 8px;
        padding: 14px 16px;
        margin-bottom: 10px;
    }
    .agent-step.success {
        border-left-color: #10B981;
    }
    .agent-step.warning {
        border-left-color: #F59E0B;
    }
    .agent-step.error {
        border-left-color: #EF4444;
    }
    .badge {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 999px;
        font-size: 0.75rem;
        font-weight: 700;
        letter-spacing: 0.03em;
    }
    .badge-green { background: rgba(16, 185, 129, 0.18); color: #34D399; border: 1px solid #10B981; }
    .badge-blue { background: rgba(59, 130, 246, 0.18); color: #60A5FA; border: 1px solid #3B82F6; }
    .badge-amber { background: rgba(245, 158, 11, 0.18); color: #FBBF24; border: 1px solid #F59E0B; }
    .badge-red { background: rgba(239, 68, 68, 0.18); color: #F87171; border: 1px solid #EF4444; }
    .hero-header {
        background: linear-gradient(90deg, rgba(59, 130, 246, 0.16) 0%, rgba(16, 185, 129, 0.12) 100%);
        border: 1px solid #1E3A5F;
        border-radius: 14px;
        padding: 18px 24px;
        margin-bottom: 20px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_orchestrator() -> Orchestrator:
    ensure_sample_invoices()
    db = DatabaseManager()
    return Orchestrator(db=db)


orchestrator = get_orchestrator()
db = orchestrator.db


def render_kpi_card(label: str, value: str, sub: str = "", accent: str = "#38BDF8") -> None:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">{label}</div>
            <div class="kpi-value">{value}</div>
            <div class="kpi-sub" style="color: {accent};">{sub}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_processing_result(summary: Dict[str, Any]) -> None:
    wf_status = summary.get("workflow_status", "FAILED")
    if wf_status == "APPROVED":
        st.success(
            f"Autonomous Execution Complete: Invoice saved to SQLite database (ID #{summary.get('saved_invoice_id')})."
        )
    elif wf_status == "PENDING_APPROVAL":
        st.warning(
            f"Human Checkpoint Triggered: Routed to Approval Center (Review Queue #{summary.get('pending_review_id')}). "
            f"Reason: {summary.get('decision_reason')}"
        )
    elif wf_status == "REJECTED":
        st.error(
            f"Invoice Rejected: {summary.get('decision_reason')} (Not saved to approved invoices table)."
        )
    else:
        st.error(f"Processing Failed: {summary.get('error_message')}")

    st.subheader("Agent-by-Agent Workflow Progress")
    for step in summary.get("agent_steps", []):
        status = str(step.get("status", "")).upper()
        css_cls = "success"
        badge_cls = "badge-green"
        if status in ("FAILED", "REJECT", "REJECTED"):
            css_cls = "error"
            badge_cls = "badge-red"
        elif status in ("REVIEW_REQUIRED", "REQUIRE_HUMAN_APPROVAL", "PENDING_APPROVAL"):
            css_cls = "warning"
            badge_cls = "badge-amber"
        elif status in ("COMPLETED", "VALID", "AUTO_APPROVE", "APPROVED"):
            css_cls = "success"
            badge_cls = "badge-green"

        st.markdown(
            f"""
            <div class="agent-step {css_cls}">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <strong style="font-size:1rem; color:#F8FAFC;">{step.get('agent')}</strong>
                    <span>
                        <span class="badge {badge_cls}">{status}</span>
                        <span style="color:#94A3B8; font-size:0.8rem; margin-left:8px;">{step.get('duration_ms', 0)} ms</span>
                    </span>
                </div>
                <div style="color:#CBD5E1; font-size:0.9rem; margin-top:6px;">{step.get('detail')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    inv = summary.get("invoice_data") or {}
    val = summary.get("validation_result") or {}
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Extracted Invoice Data")
        st.json(inv)
    with col2:
        st.subheader("Validation & Risk Analysis")
        if val:
            st.json(val)
        else:
            st.info("No validation output because extraction failed.")


# Sidebar Navigation
with st.sidebar:
    st.markdown("## ⚡ InvoiceFlow AI")
    st.caption("Track 1: AUTOPILOT • Autonomous Finance Agent")

    metrics_sb = db.get_dashboard_metrics()
    ai_badge = (
        '<span class="badge badge-green">Gemini AI + OCR Active</span>'
        if GEMINI_API_KEY
        else '<span class="badge badge-blue">Deterministic OCR + Regex Mode</span>'
    )
    st.markdown(ai_badge, unsafe_allow_html=True)
    st.markdown("---")

    pages = [
        "Dashboard",
        "Upload Invoice",
        "Approval Center",
        "Invoice Records",
        "Reports",
        "Agent Activity / Audit Logs",
    ]
    selected_page = st.radio("Navigation", pages, label_visibility="collapsed")
    if metrics_sb["pending_count"] > 0:
        st.warning(f"Pending Approvals: **{metrics_sb['pending_count']}**")
    else:
        st.caption("Pending Approvals: 0")
    st.markdown("---")
    st.caption(
        f"Limits: {', '.join(sorted(ALLOWED_EXTENSIONS))} • Max {MAX_FILE_SIZE_MB} MB\n\n"
        "Security: Invoice contents treated as untrusted data; human gate enforced for flagged items."
    )


# Hero Banner
st.markdown(
    """
    <div class="hero-header">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap;">
            <div>
                <h2 style="margin:0; color:#FFFFFF;">InvoiceFlow AI — Autonomous Invoice Autopilot</h2>
                <p style="margin:4px 0 0 0; color:#CBD5E1; font-size:0.95rem;">
                    End-to-end OCR extraction, calculation & duplicate verification, human-in-the-loop checkpoints, SQLite persistence, and Excel reporting.
                </p>
            </div>
            <div>
                <span class="badge badge-blue">4 Logical Agents</span>
                <span class="badge badge-green" style="margin-left:6px;">SQLite + Audit Trail</span>
            </div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)


# ==============================================================================
# PAGE 1: DASHBOARD
# ==============================================================================
if selected_page == "Dashboard":
    metrics = db.get_dashboard_metrics()
    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        render_kpi_card("Total Processed", str(metrics["total_processed"]), "All tracked invoices", "#60A5FA")
    with c2:
        render_kpi_card("Approved", str(metrics["approved_count"]), "Saved in SQLite DB", "#34D399")
    with c3:
        render_kpi_card("Pending Approvals", str(metrics["pending_count"]), "Awaiting human review", "#FBBF24")
    with c4:
        render_kpi_card("Rejected", str(metrics["rejected_count"]), "Blocked / rejected", "#F87171")
    with c5:
        render_kpi_card(
            "Approved Value",
            f"{metrics['approved_total_value']:,.2f}",
            f"Pending: {metrics['pending_total_value']:,.2f}",
            "#34D399",
        )

    st.markdown("### Recent Processing Activity")
    recent_logs = db.get_audit_logs(limit=15)
    if recent_logs:
        logs_df = pd.DataFrame(recent_logs)[
            ["timestamp", "agent_name", "action", "status", "decision_reason", "error_message"]
        ]
        st.dataframe(logs_df, width="stretch", hide_index=True)
    else:
        st.info(
            "No invoice activity yet. Head to **Upload Invoice** and click one of the Demo Invoice buttons to run the autonomous workflow."
        )

    st.markdown("### Saved Approved Invoices Snapshot")
    saved = db.get_invoices()
    if saved:
        snap_df = pd.DataFrame(saved)[
            ["id", "vendor_name", "invoice_number", "invoice_date", "subtotal", "gst_amount", "total_amount", "currency", "status"]
        ]
        st.dataframe(snap_df.head(10), width="stretch", hide_index=True)
    else:
        st.caption("No approved invoices stored in the database yet.")


# ==============================================================================
# PAGE 2: UPLOAD INVOICE
# ==============================================================================
elif selected_page == "Upload Invoice":
    col_upload, col_demo = st.columns([1.2, 1.0])

    with col_upload:
        st.subheader("Upload PDF or Image Invoice")
        uploaded_file = st.file_uploader(
            "Drag and drop an invoice file",
            type=[ext.lstrip(".") for ext in sorted(ALLOWED_EXTENSIONS)],
            help=f"Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}. Max size: {MAX_FILE_SIZE_MB} MB.",
        )

        process_clicked = st.button(
            "⚡ Process Invoice",
            type="primary",
            width="stretch",
            disabled=uploaded_file is None,
        )
        if process_clicked and uploaded_file is not None:
            with st.spinner("Running autonomous multi-agent pipeline..."):
                file_bytes = uploaded_file.getvalue()
                summary = orchestrator.process_invoice(uploaded_file.name, file_bytes)
                st.session_state["last_summary"] = summary.to_dict()
                st.rerun()

    with col_demo:
        st.subheader("Quick Demo Invoices (1-Click Test)")
        st.caption("Test the complete autonomous workflow without uploading external files:")
        demos = get_demo_invoices()
        for demo in demos:
            with st.container(border=True):
                st.markdown(f"**{demo['label']}**")
                st.caption(demo["description"])
                if st.button(f"Run {demo['filename']}", key=f"demo_{demo['key']}", width="stretch"):
                    with st.spinner(f"Processing {demo['filename']}..."):
                        demo_bytes = Path(demo["path"]).read_bytes()
                        summary = orchestrator.process_invoice(demo["filename"], demo_bytes)
                        st.session_state["last_summary"] = summary.to_dict()
                        st.rerun()

    if "last_summary" in st.session_state:
        st.markdown("---")
        render_processing_result(st.session_state["last_summary"])


# ==============================================================================
# PAGE 3: APPROVAL CENTER
# ==============================================================================
elif selected_page.startswith("Approval Center"):
    st.subheader("Human-in-the-Loop Approval Center")
    st.caption(
        "Flagged, duplicate, or suspicious invoices are held here and NEVER written to the approved database table until a human reviews and approves them."
    )

    pending_items = db.get_pending_reviews("PENDING_APPROVAL")
    if not pending_items:
        st.success("All caught up! There are no pending invoices awaiting approval.")
    else:
        for item in pending_items:
            rid = item["id"]
            header_title = (
                f"Review #{rid} • {item.get('vendor_name') or 'Unknown Vendor'} — "
                f"{item.get('invoice_number') or 'No Invoice #'} "
                f"({item.get('currency', 'INR')} {float(item.get('total_amount') or 0.0):,.2f})"
            )
            with st.expander(header_title, expanded=True):
                issues = item.get("issues", [])
                if issues:
                    st.error("**Flagged Validation Issues:**\n" + "\n".join(f"- {iss}" for iss in issues))
                st.caption(
                    f"Source File: `{item.get('source_filename')}` | Extraction: `{item.get('extraction_method')}` | Created: `{item.get('created_at')}`"
                )

                with st.form(key=f"review_form_{rid}"):
                    c1, c2, c3 = st.columns(3)
                    vendor_name = c1.text_input("Vendor Name", value=item.get("vendor_name", ""))
                    invoice_number = c2.text_input("Invoice Number", value=item.get("invoice_number", ""))
                    gstin = c3.text_input("GSTIN", value=item.get("gstin", ""))

                    c4, c5, c6 = st.columns(3)
                    invoice_date = c4.text_input("Invoice Date (YYYY-MM-DD)", value=item.get("invoice_date", ""))
                    due_date = c5.text_input("Due Date (YYYY-MM-DD)", value=item.get("due_date", ""))
                    currency = c6.text_input("Currency", value=item.get("currency", "INR"))

                    c7, c8, c9 = st.columns(3)
                    subtotal = c7.number_input("Subtotal", min_value=0.0, value=float(item.get("subtotal") or 0.0), step=10.0)
                    gst_amount = c8.number_input("GST Amount", min_value=0.0, value=float(item.get("gst_amount") or 0.0), step=10.0)
                    total_amount = c9.number_input("Total Amount", min_value=0.0, value=float(item.get("total_amount") or 0.0), step=10.0)

                    c10, c11 = st.columns([1, 2])
                    reviewer = c10.text_input("Reviewer Name", value="Finance Manager")
                    comments = c11.text_input("Review Comments", placeholder="Reason for approval or rejection...")

                    b1, b2 = st.columns(2)
                    approve_btn = b1.form_submit_button("✅ Approve & Save to Database", type="primary", width="stretch")
                    reject_btn = b2.form_submit_button("❌ Reject Invoice", width="stretch")

                    if approve_btn or reject_btn:
                        edited = {
                            "vendor_name": vendor_name.strip(),
                            "invoice_number": invoice_number.strip(),
                            "gstin": gstin.strip().upper(),
                            "invoice_date": invoice_date.strip(),
                            "due_date": due_date.strip(),
                            "currency": currency.strip().upper() or "INR",
                            "subtotal": float(subtotal),
                            "gst_amount": float(gst_amount),
                            "total_amount": float(total_amount),
                        }
                        decision = "APPROVED" if approve_btn else "REJECTED"
                        ok, msg, _ = orchestrator.execution_agent.execute_human_decision(
                            review_id=rid,
                            decision=decision,
                            updated_fields=edited,
                            reviewer=reviewer,
                            comments=comments,
                            validation_agent=orchestrator.validation_agent,
                        )
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)

    st.markdown("### Approval History")
    history = db.get_approval_history()
    if history:
        st.dataframe(pd.DataFrame(history), width="stretch", hide_index=True)
    else:
        st.caption("No manual approvals or rejections recorded yet.")


# ==============================================================================
# PAGE 4: INVOICE RECORDS
# ==============================================================================
elif selected_page == "Invoice Records":
    st.subheader("Invoice Records")

    f1, f2, f3, f4 = st.columns([2, 1, 1, 1])
    search_q = f1.text_input("Search by Vendor or Invoice Number", placeholder="e.g. Apex Cloud or INV-2026")
    status_filter = f2.selectbox("Status", ["ALL", "APPROVED", "PENDING_APPROVAL", "REJECTED"])
    use_date_filter = f3.checkbox("Filter by Invoice Date")
    start_d = ""
    end_d = ""
    if use_date_filter:
        d_col1, d_col2 = st.columns(2)
        start_d = d_col1.date_input("From Date", value=date(2026, 1, 1)).strftime("%Y-%m-%d")
        end_d = d_col2.date_input("To Date", value=date.today()).strftime("%Y-%m-%d")

    records = db.get_all_tracked_records(
        search_query=search_q,
        status_filter=status_filter,
        start_date=start_d,
        end_date=end_d,
    )

    if not records:
        st.info("No matching invoice records found.")
    else:
        display_cols = [
            "id",
            "vendor_name",
            "invoice_number",
            "invoice_date",
            "due_date",
            "gstin",
            "subtotal",
            "gst_amount",
            "total_amount",
            "currency",
            "status",
            "record_source",
            "source_filename",
        ]
        df = pd.DataFrame(records)
        available_cols = [c for c in display_cols if c in df.columns]
        st.dataframe(df[available_cols], width="stretch", hide_index=True)

        st.markdown("### Inspect Invoice Details")
        options = {
            f"{r.get('vendor_name')} | {r.get('invoice_number')} ({r.get('status')}) [#{r.get('id')}]": r
            for r in records
        }
        selected_label = st.selectbox("Select an invoice to view details & line items", list(options.keys()))
        chosen = options[selected_label]
        d1, d2 = st.columns(2)
        with d1:
            st.json(
                {
                    "id": chosen.get("id"),
                    "vendor_name": chosen.get("vendor_name"),
                    "invoice_number": chosen.get("invoice_number"),
                    "invoice_date": chosen.get("invoice_date"),
                    "due_date": chosen.get("due_date"),
                    "gstin": chosen.get("gstin"),
                    "subtotal": chosen.get("subtotal"),
                    "gst_amount": chosen.get("gst_amount"),
                    "total_amount": chosen.get("total_amount"),
                    "currency": chosen.get("currency"),
                    "status": chosen.get("status"),
                    "record_source": chosen.get("record_source"),
                    "source_filename": chosen.get("source_filename"),
                    "created_at": chosen.get("created_at"),
                }
            )
        with d2:
            st.markdown("**Extracted Line Items**")
            items = chosen.get("line_items") or []
            if items:
                st.dataframe(pd.DataFrame(items), width="stretch", hide_index=True)
            else:
                st.caption("No structured line items present on this invoice.")


# ==============================================================================
# PAGE 5: REPORTS
# ==============================================================================
elif selected_page == "Reports":
    st.subheader("Downloadable Excel Reports")
    st.caption("Generate formatted `.xlsx` reports backed directly by SQLite records.")

    scope = st.radio(
        "Report Scope",
        ["Approved Invoices (Database Table)", "All Tracked Invoices (Approved + Pending + Rejected)"],
        horizontal=True,
    )

    if scope.startswith("Approved"):
        export_records = db.get_invoices()
        prefix = "approved_invoices_report"
    else:
        export_records = db.get_all_tracked_records(status_filter="ALL")
        prefix = "all_invoices_report"

    preview_df = orchestrator.execution_agent.excel_service.build_dataframe(export_records)
    st.dataframe(preview_df, width="stretch", hide_index=True)

    col_btn, col_info = st.columns([1, 2])
    if col_btn.button("📊 Generate Excel Report", type="primary", width="stretch"):
        report_path, report_bytes = orchestrator.execution_agent.generate_report(
            records=export_records,
            filename_prefix=prefix,
        )
        st.session_state["latest_report_path"] = str(report_path)
        st.session_state["latest_report_name"] = report_path.name
        st.session_state["latest_report_bytes"] = report_bytes
        st.success(f"Report generated and saved to `{report_path}`")

    if "latest_report_bytes" in st.session_state:
        st.download_button(
            label=f"⬇️ Download {st.session_state['latest_report_name']}",
            data=st.session_state["latest_report_bytes"],
            file_name=st.session_state["latest_report_name"],
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )

    st.markdown("### Saved Reports Directory")
    existing_reports = sorted(Path(REPORTS_DIR).glob("*.xlsx"), reverse=True)
    if existing_reports:
        for rpt in existing_reports[:10]:
            st.caption(f"📄 `{rpt.name}` ({rpt.stat().st_size:,} bytes)")
    else:
        st.caption("No Excel reports generated yet.")


# ==============================================================================
# PAGE 6: AGENT ACTIVITY / AUDIT LOGS
# ==============================================================================
elif selected_page == "Agent Activity / Audit Logs":
    st.subheader("Agent Activity & Immutable Audit Logs")

    logs = db.get_audit_logs(limit=300)
    if not logs:
        st.info("No audit log entries recorded yet.")
    else:
        log_df = pd.DataFrame(logs)
        c1, c2 = st.columns(2)
        agent_opts = ["ALL"] + sorted(log_df["agent_name"].dropna().unique().tolist())
        status_opts = ["ALL"] + sorted(log_df["status"].dropna().unique().tolist())

        sel_agent = c1.selectbox("Filter by Agent", agent_opts)
        sel_status = c2.selectbox("Filter by Result Status", status_opts)

        filtered_df = log_df.copy()
        if sel_agent != "ALL":
            filtered_df = filtered_df[filtered_df["agent_name"] == sel_agent]
        if sel_status != "ALL":
            filtered_df = filtered_df[filtered_df["status"] == sel_status]

        ordered_cols = [
            "id",
            "timestamp",
            "agent_name",
            "action",
            "invoice_id",
            "status",
            "decision_reason",
            "error_message",
        ]
        st.dataframe(filtered_df[ordered_cols], width="stretch", hide_index=True)
