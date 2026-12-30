import json
import sqlite3
import uuid
from datetime import date
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

DB_PATH = "tracker.db"
BUCKETS = ["Income", "Daily Expense", "Monthly Expense", "Savings", "Investment"]
CATEGORIES_BY_BUCKET = {
    "Income": ["Salary", "Allowance", "Business", "Gift", "Other"],
    "Daily Expense": ["Food", "Transport", "Data/Airtime", "Utilities", "Health", "Other"],
    "Monthly Expense": ["Rent", "Subscriptions", "Loan", "School Fees", "Other"],
    "Savings": ["Emergency Fund", "Goal Savings", "Other"],
    "Investment": ["SACCO", "Treasury/Bonds", "Stocks", "Other"],
}

st.set_page_config(page_title="Freedom Tracker", layout="centered")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id TEXT,
                entry_date TEXT NOT NULL,
                bucket TEXT NOT NULL,
                category TEXT NOT NULL,
                amount REAL NOT NULL
            )
            """
        )
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(entries)").fetchall()]
        if "client_id" not in cols:
            conn.execute("ALTER TABLE entries ADD COLUMN client_id TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_entries_client_id ON entries(client_id)"
        )
        # Backfill NULL client_ids on older rows so uniqueness stays clean
        missing = conn.execute("SELECT id FROM entries WHERE client_id IS NULL").fetchall()
        for row in missing:
            conn.execute(
                "UPDATE entries SET client_id = ? WHERE id = ?",
                (f"legacy-{row['id']}", row["id"]),
            )


def insert_entries(rows: list[dict]) -> tuple[int, int]:
    inserted = 0
    skipped = 0
    with get_conn() as conn:
        for row in rows:
            cid = (row.get("client_id") or "").strip() or str(uuid.uuid4())
            entry_date = str(row["entry_date"]).strip()
            bucket = str(row["bucket"]).strip()
            category = (str(row.get("category") or "General")).strip() or "General"
            amount = float(row["amount"])
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO entries (client_id, entry_date, bucket, category, amount)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cid, entry_date, bucket, category, amount),
            )
            if cur.rowcount > 0:
                inserted += 1
            else:
                skipped += 1
    return inserted, skipped


def load_entries(period: str) -> pd.DataFrame:
    with get_conn() as conn:
        df = pd.read_sql_query(
            "SELECT id, entry_date, bucket, category, amount FROM entries ORDER BY id DESC",
            conn,
        )
    if df.empty:
        return df
    df["parsed_date"] = pd.to_datetime(df["entry_date"], errors="coerce")
    today = pd.Timestamp(date.today())
    if period == "Today":
        df = df[df["parsed_date"] == today]
    elif period == "This Month":
        df = df[
            (df["parsed_date"].dt.year == today.year)
            & (df["parsed_date"].dt.month == today.month)
        ]
    return df.drop(columns=["parsed_date"])


init_db()

# Sidebar: Online entry form
with st.sidebar:
    st.header("Log Entry")
    with st.form("online_entry_form", clear_on_submit=True):
        entry_date = st.date_input("Date", value=date.today())
        bucket = st.selectbox("Bucket", BUCKETS)
        default_cats = CATEGORIES_BY_BUCKET.get(bucket, ["General"])
        category = st.selectbox("Category", default_cats)
        custom_cat = st.text_input("Or custom category (optional)")
        amount = st.number_input("Amount (UGX)", min_value=0.0, step=500.0)
        submitted = st.form_submit_button("Save Entry", type="primary")

    if submitted:
        if amount <= 0:
            st.error("Enter an amount greater than 0.")
        else:
            final_cat = custom_cat.strip() or category
            added, _ = insert_entries(
                [
                    {
                        "client_id": str(uuid.uuid4()),
                        "entry_date": entry_date.isoformat(),
                        "bucket": bucket,
                        "category": final_cat,
                        "amount": amount,
                    }
                ]
            )
            if added:
                st.success("Saved!")
                st.rerun()

st.title("Freedom Tracker")

period = st.selectbox("Period", ["All Time", "This Month", "Today"], label_visibility="collapsed")
df = load_entries(period)

with get_conn() as conn:
    all_df = pd.read_sql_query("SELECT entry_date, bucket, amount FROM entries", conn)

income = df.loc[df["bucket"] == "Income", "amount"].sum() if not df.empty else 0.0
expenses = (
    df.loc[df["bucket"].isin(["Daily Expense", "Monthly Expense"]), "amount"].sum()
    if not df.empty
    else 0.0
)
net_cashflow = income - expenses
today_str = date.today().isoformat()
spent_today = (
    all_df.loc[
        (all_df["entry_date"] == today_str)
        & (all_df["bucket"].isin(["Daily Expense", "Monthly Expense"])),
        "amount",
    ].sum()
    if not all_df.empty
    else 0.0
)

st.metric("Income", f"UGX {income:,.0f}")
st.metric("Total Expenses", f"UGX {expenses:,.0f}")
st.metric("Net Cashflow", f"UGX {net_cashflow:,.0f}")
st.metric("Spent Today", f"UGX {spent_today:,.0f}")

st.subheader("Recent Entries")
if df.empty:
    st.info("No entries yet. Open the sidebar (>>) to log your first entry.")
else:
    st.dataframe(df, use_container_width=True, hide_index=True)
    csv_bytes = df.to_csv(index=False).encode("utf-8")
    st.download_button(
        "Backup Ledger (CSV)",
        data=csv_bytes,
        file_name=f"freedom_tracker_{date.today().isoformat()}.csv",
        mime="text/csv",
    )

st.divider()
st.subheader("Offline Queue & Sync")
st.caption(
    "When connection drops, queue drafts into browser storage, then paste/sync the JSON array once online."
)

with st.form("offline_draft_form", clear_on_submit=True):
    q_date = st.text_input("Date (YYYY-MM-DD)", value=date.today().isoformat())
    q_bucket = st.selectbox("Bucket", BUCKETS, key="q_bucket")
    q_category = st.text_input("Category", value="Transport", key="q_cat")
    q_amount = st.number_input("Amount (UGX)", min_value=0.0, step=500.0, key="q_amt")
    queue_btn = st.form_submit_button("Save to Offline Queue")

if queue_btn:
    if q_amount <= 0:
        st.error("Enter an amount greater than 0.")
    else:
        draft = {
            "client_id": str(uuid.uuid4()),
            "entry_date": q_date.strip(),
            "bucket": q_bucket,
            "category": q_category.strip() or "General",
            "amount": q_amount,
        }
        components.html(
            f"""
            <script>
              const KEY = "dunamis_offline_queue_v1";
              const rows = JSON.parse(localStorage.getItem(KEY) || "[]");
              rows.push({json.dumps(draft)});
              localStorage.setItem(KEY, JSON.stringify(rows));
            </script>
            """,
            height=0,
        )
        st.success("Draft added to browser localStorage queue.")

queue_json = st.text_area(
    "Queued JSON to Sync",
    placeholder='[{"client_id":"...","entry_date":"2026-12-30","bucket":"Daily Expense","category":"Transport","amount":5000}]',
    height=110,
)

c1, c2 = st.columns(2)
with c1:
    if st.button("Sync Queue", type="primary"):
        try:
            payload = json.loads(queue_json or "[]")
            if not isinstance(payload, list):
                st.error("JSON must be a list of entry objects.")
            else:
                added, dupes = insert_entries(payload)
                st.success(f"Synced {added} new; skipped {dupes} duplicate(s).")
                st.rerun()
        except Exception as exc:
            st.error(f"Sync failed: {exc}")

with c2:
    if st.button("Clear Browser Queue"):
        components.html(
            """
            <script>localStorage.removeItem("dunamis_offline_queue_v1");</script>
            """,
            height=0,
        )
        st.info("Cleared browser queue.")
