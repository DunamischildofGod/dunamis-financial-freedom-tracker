import csv
import io
import sqlite3
from datetime import date
from pathlib import Path
import streamlit as st
from calculations import BUCKETS, LedgerSummary

DB_PATH = "tracker.db"
CURRENCY = "UGX"
APP_NAME = "Dunamis Financial Freedom Tracker"

page_icon = "logo.jpg" if Path("logo.jpg").exists() else "📊"
st.set_page_config(page_title=APP_NAME, page_icon=page_icon, layout="wide")

def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_date TEXT NOT NULL,
                bucket TEXT NOT NULL,
                category TEXT NOT NULL,
                amount REAL NOT NULL CHECK (amount >= 0),
                note TEXT DEFAULT ''
            )
            """
        )

def load_entries() -> list[dict]:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, entry_date, bucket, category, amount, note FROM entries ORDER BY entry_date DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]

def add_entry(entry_date: date, bucket: str, category: str, amount: float, note: str) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO entries (entry_date, bucket, category, amount, note) VALUES (?, ?, ?, ?, ?)",
            (entry_date.isoformat(), bucket, category.strip(), amount, note.strip()),
        )

def delete_entry(entry_id: int) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))

def summarize(rows: list[dict]) -> LedgerSummary:
    totals: dict[str, float] = {}
    for r in rows:
        b = r["bucket"]
        totals[b] = totals.get(b, 0.0) + float(r["amount"])
    return LedgerSummary(
        income=totals.get("Income", 0.0),
        daily_expense=totals.get("Daily Expense", 0.0),
        monthly_expense=totals.get("Monthly Expense", 0.0),
        experiences=totals.get("Must-Have Experience", 0.0),
        savings=totals.get("Savings", 0.0),
        investments=totals.get("Investment", 0.0),
    )

def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["id", "entry_date", "bucket", "category", "amount", "note"])
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()

init_db()

if Path("logo.jpg").exists():
    col_logo, col_title = st.columns([1, 6], vertical_alignment="center")
    with col_logo:
        st.image("logo.jpg", width=72)
    with col_title:
        st.title(APP_NAME)
else:
    st.title(APP_NAME)

with st.sidebar:
    st.header("Log Entry")
    with st.form("entry_form", clear_on_submit=True):
        entry_date = st.date_input("Date", value=date.today())
        bucket = st.selectbox("Bucket", BUCKETS)
        category = st.text_input("Category", placeholder="e.g. Transport, Rent, MMF")
        amount = st.number_input(f"Amount ({CURRENCY})", min_value=0.0, step=1000.0)
        note = st.text_input("Note (optional)")
        submitted = st.form_submit_button("Save Entry")
        if submitted and category.strip() and amount > 0:
            add_entry(entry_date, bucket, category, amount, note)
            st.rerun()

rows = load_entries()
if rows:
    months = ["All Time"] + sorted({r["entry_date"][:7] for r in rows}, reverse=True)
    selected_month = st.selectbox("View Period", months)
    filtered = rows if selected_month == "All Time" else [r for r in rows if r["entry_date"].startswith(selected_month)]
    today_iso = date.today().isoformat()
    expense_buckets = {"Daily Expense", "Monthly Expense", "Must-Have Experience"}
    today_spent = sum(
        float(r["amount"]) for r in filtered
        if r["entry_date"] == today_iso and r["bucket"] in expense_buckets
    )
else:
    filtered = []
    today_spent = 0.0

summary = summarize(filtered)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Income", f"{CURRENCY} {summary.income:,.0f}")
c2.metric("Total Expenses", f"{CURRENCY} {summary.total_outflows:,.0f}")
c3.metric("Net Cashflow", f"{CURRENCY} {summary.net_cashflow:,.0f}")
c4.metric("Spent Today", f"{CURRENCY} {today_spent:,.0f}")

st.subheader("Recent Entries")
if filtered:
    headers = ["id", "entry_date", "bucket", "category", "amount", "note"]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for r in filtered:
        row_vals = [
            str(r["id"]),
            str(r["entry_date"]),
            str(r["bucket"]),
            str(r["category"]).replace("|", "/"),
            f"{float(r['amount']):,.0f}",
            str(r.get("note") or "").replace("|", "/"),
        ]
        lines.append("| " + " | ".join(row_vals) + " |")
    st.markdown("\n".join(lines))

    st.download_button("Backup Ledger (CSV)", to_csv(filtered), "dunamis_tracker_backup.csv", "text/csv")

    with st.expander("Delete an Entry"):
        entry_id = st.number_input("Entry ID to delete", min_value=1, step=1)
        if st.button("Delete Entry"):
            delete_entry(int(entry_id))
            st.rerun()
else:
    st.info("No entries yet. Open the sidebar (>>) to log your first entry.")
