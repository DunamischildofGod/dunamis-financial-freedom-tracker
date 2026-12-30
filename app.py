import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import uuid
from datetime import date
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

BUCKETS = ["Income", "Daily Expense", "Monthly Expense", "Savings", "Investment"]
CATEGORIES_BY_BUCKET = {
    "Income": ["Salary", "Allowance", "Business", "Gift", "Other"],
    "Daily Expense": ["Food", "Transport", "Data/Airtime", "Utilities", "Health", "Other"],
    "Monthly Expense": ["Rent", "Subscriptions", "Loan", "School Fees", "Other"],
    "Savings": ["Emergency Fund", "Goal Savings", "Other"],
    "Investment": ["SACCO", "Treasury/Bonds", "Stocks", "Other"],
}

st.set_page_config(page_title="Dunamis Financial Freedom Tracker", layout="centered")

def render_watermark() -> None:
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' width='220' height='220' viewBox='0 0 220 220'>"
        "<g fill='none' stroke='#111827' stroke-opacity='0.06' stroke-width='2'>"
        "<circle cx='110' cy='110' r='74'/>"
        "<path d='M78 142 V78 h30 a32 32 0 0 1 0 64 Z'/>"
        "</g>"
        "<text x='110' y='196' text-anchor='middle' fill='#111827' fill-opacity='0.06' "
        "font-family='sans-serif' font-size='11' letter-spacing='2'>DUNAMIS</text>"
        "</svg>"
    )
    import base64
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    st.markdown(
        f"""
        <style>
        .dunamis-watermark {{
            position: fixed;
            inset: 0;
            pointer-events: none;
            z-index: 0;
            background-image: url("data:image/svg+xml;base64,{encoded}");
            background-repeat: repeat;
            background-size: 220px 220px;
        }}
        .stApp > header, .block-container {{
            position: relative;
            z-index: 1;
        }}
        </style>
        <div class="dunamis-watermark"></div>
        """,
        unsafe_allow_html=True,
    )



def get_database_url() -> str | None:
    try:
        if "DATABASE_URL" in st.secrets:
            return str(st.secrets["DATABASE_URL"])
    except Exception:
        pass
    return os.getenv("DATABASE_URL")


def using_postgres() -> bool:
    url = get_database_url()
    return bool(url and url.startswith(("postgres://", "postgresql://")))


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, expected = stored_hash.split("$", 1)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return hmac.compare_digest(digest.hex(), expected)


class DB:
    def __init__(self):
        self.is_pg = using_postgres()
        if self.is_pg:
            import psycopg
            from psycopg.rows import dict_row

            self.conn = psycopg.connect(get_database_url(), row_factory=dict_row)
        else:
            self.conn = sqlite3.connect("tracker_multi.db", check_same_thread=False)
            self.conn.row_factory = sqlite3.Row

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.is_pg else query

    def execute(self, query: str, params: tuple = ()):
        cur = self.conn.cursor()
        cur.execute(self._sql(query), params)
        return cur

    def commit(self):
        self.conn.commit()


def init_db(db: DB) -> None:
    if db.is_pg:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id SERIAL PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                client_id TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                bucket TEXT NOT NULL,
                category TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                UNIQUE (user_id, client_id)
            )
            """
        )
    else:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                client_id TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                bucket TEXT NOT NULL,
                category TEXT NOT NULL,
                amount REAL NOT NULL,
                UNIQUE (user_id, client_id)
            )
            """
        )
    db.commit()


def create_user(db: DB, email: str, password: str) -> tuple[bool, str]:
    clean_email = email.strip().lower()
    if "@" not in clean_email or len(password) < 6:
        return False, "Use a valid email and a password of at least 6 characters."
    existing = db.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
    if existing:
        return False, "An account with that email already exists."
    user_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users (id, email, password_hash) VALUES (?, ?, ?)",
        (user_id, clean_email, hash_password(password)),
    )
    db.commit()
    return True, user_id


def authenticate_user(db: DB, email: str, password: str) -> dict | None:
    clean_email = email.strip().lower()
    row = db.execute(
        "SELECT id, email, password_hash FROM users WHERE email = ?",
        (clean_email,),
    ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        return None
    return {"id": row["id"], "email": row["email"]}


def insert_entries(db: DB, user_id: str, rows: list[dict]) -> tuple[int, int]:
    added = 0
    skipped = 0
    for row in rows:
        cid = (str(row.get("client_id") or "")).strip() or str(uuid.uuid4())
        entry_date = str(row["entry_date"]).strip()
        bucket = str(row["bucket"]).strip()
        category = (str(row.get("category") or "General")).strip() or "General"
        amount = float(row["amount"])
        if amount <= 0:
            continue
        if db.is_pg:
            cur = db.execute(
                """
                INSERT INTO entries (user_id, client_id, entry_date, bucket, category, amount)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, client_id) DO NOTHING
                """,
                (user_id, cid, entry_date, bucket, category, amount),
            )
        else:
            cur = db.execute(
                """
                INSERT OR IGNORE INTO entries (user_id, client_id, entry_date, bucket, category, amount)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, cid, entry_date, bucket, category, amount),
            )
        if cur.rowcount > 0:
            added += 1
        else:
            skipped += 1
    db.commit()
    return added, skipped


def load_user_entries(db: DB, user_id: str, period: str) -> pd.DataFrame:
    rows = db.execute(
        """
        SELECT id, entry_date, bucket, category, amount
        FROM entries
        WHERE user_id = ?
        ORDER BY id DESC
        """,
        (user_id,),
    ).fetchall()
    df = pd.DataFrame([dict(r) for r in rows])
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


db = DB()
init_db(db)

if "user" not in st.session_state:
    st.session_state.user = None

if not st.session_state.user:
    st.title("Dunamis Financial Freedom Tracker — Sign In")
    st.caption("Each account keeps its own ledger, CSV backup, and offline sync queue.")
    tab_login, tab_signup = st.tabs(["Sign In", "Create Account"])

    with tab_login:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign In", type="primary"):
                user = authenticate_user(db, email, password)
                if user:
                    st.session_state.user = user
                    st.rerun()
                else:
                    st.error("Invalid email or password.")

    with tab_signup:
        with st.form("signup_form"):
            new_email = st.text_input("Email", key="su_email")
            new_password = st.text_input("Password (min 6 chars)", type="password", key="su_pass")
            if st.form_submit_button("Create Account"):
                ok, result = create_user(db, new_email, new_password)
                if ok:
                    st.session_state.user = {"id": result, "email": new_email.strip().lower()}
                    st.rerun()
                else:
                    st.error(result)
    st.stop()

user = st.session_state.user
queue_key = f"dunamis_offline_queue_v1_{user['id']}"

with st.sidebar:
    st.caption(f"Signed in as **{user['email']}**")
    if st.button("Sign Out"):
        st.session_state.user = None
        st.rerun()

    st.divider()
    st.header("Log Entry")
    with st.form("online_entry_form", clear_on_submit=True):
        entry_date = st.date_input("Date", value=date.today())
        bucket = st.selectbox("Bucket", BUCKETS)
        category = st.selectbox("Category", CATEGORIES_BY_BUCKET.get(bucket, ["General"]))
        custom_cat = st.text_input("Or custom category (optional)")
        amount = st.number_input("Amount (UGX)", min_value=0.0, step=500.0)
        if st.form_submit_button("Save Entry", type="primary"):
            if amount <= 0:
                st.error("Enter an amount greater than 0.")
            else:
                final_cat = custom_cat.strip() or category
                insert_entries(
                    db,
                    user["id"],
                    [
                        {
                            "client_id": str(uuid.uuid4()),
                            "entry_date": entry_date.isoformat(),
                            "bucket": bucket,
                            "category": final_cat,
                            "amount": amount,
                        }
                    ],
                )
                st.success("Saved!")
                st.rerun()

st.title("Dunamis Financial Freedom Tracker")
period = st.selectbox("Period", ["All Time", "This Month", "Today"], label_visibility="collapsed")
df = load_user_entries(db, user["id"], period)
all_df = load_user_entries(db, user["id"], "All Time")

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
    st.info("No entries yet for this account. Open the sidebar (>>) to log your first entry.")
else:
    st.dataframe(df, use_container_width=True, hide_index=True)
    st.download_button(
        "Backup Ledger (CSV)",
        data=df.to_csv(index=False).encode("utf-8"),
        file_name=f"freedom_tracker_{date.today().isoformat()}.csv",
        mime="text/csv",
    )

st.divider()
st.subheader("Offline Queue & Sync")
with st.form("offline_draft_form", clear_on_submit=True):
    q_date = st.text_input("Date (YYYY-MM-DD)", value=date.today().isoformat())
    q_bucket = st.selectbox("Bucket", BUCKETS, key="q_bucket")
    q_category = st.text_input("Category", value="Transport", key="q_cat")
    q_amount = st.number_input("Amount (UGX)", min_value=0.0, step=500.0, key="q_amt")
    if st.form_submit_button("Save to Offline Queue"):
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
                  const KEY = {json.dumps(queue_key)};
                  const rows = JSON.parse(localStorage.getItem(KEY) || "[]");
                  rows.push({json.dumps(draft)});
                  localStorage.setItem(KEY, JSON.stringify(rows));
                </script>
                """,
                height=0,
            )
            st.success("Draft queued for your account in browser storage.")

queue_json = st.text_area("Queued JSON to Sync", height=110)
c1, c2 = st.columns(2)
with c1:
    if st.button("Sync Queue", type="primary"):
        try:
            payload = json.loads(queue_json or "[]")
            if not isinstance(payload, list):
                st.error("JSON must be a list of entry objects.")
            else:
                added, dupes = insert_entries(db, user["id"], payload)
                st.success(f"Synced {added} new; skipped {dupes} duplicate(s).")
                st.rerun()
        except Exception as exc:
            st.error(f"Sync failed: {exc}")
with c2:
    if st.button("Clear Browser Queue"):
        components.html(
            f"""
            <script>localStorage.removeItem({json.dumps(queue_key)});</script>
            """,
            height=0,
        )
        st.info("Cleared browser queue for your account.")
