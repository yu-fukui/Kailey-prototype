"""SQLite 初期化と取引・経費申請の CRUD（標準ライブラリのみ）。"""
import os
import sqlite3
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kaikei.db")

# 勘定科目（青色申告の標準科目）— SPEC.md の定義
INCOME_ACCOUNTS = ["売上高"]
EXPENSE_ACCOUNTS = [
    "仕入高", "給料賃金", "外注工賃", "地代家賃", "水道光熱費", "旅費交通費", "通信費",
    "広告宣伝費", "接待交際費", "消耗品費", "修繕費", "租税公課", "荷造運賃", "福利厚生費",
    "諸会費", "支払手数料", "車両費", "新聞図書費", "雑費",
]
ALL_ACCOUNTS = INCOME_ACCOUNTS + EXPENSE_ACCOUNTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT    NOT NULL,                       -- YYYY-MM-DD
    kind       TEXT    NOT NULL CHECK (kind IN ('income', 'expense')),
    amount     INTEGER NOT NULL CHECK (amount > 0),    -- 円・正の整数
    account    TEXT    NOT NULL,
    memo       TEXT    NOT NULL DEFAULT '',
    source     TEXT    NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'csv')),
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);

CREATE TABLE IF NOT EXISTS expense_claims (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    applicant   TEXT    NOT NULL,
    date        TEXT    NOT NULL,                      -- 経費の発生日
    amount      INTEGER NOT NULL CHECK (amount > 0),
    description TEXT    NOT NULL DEFAULT '',
    status      TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved')),
    approved_by TEXT,
    created_at  TEXT    NOT NULL,                      -- 申請操作の日時
    acted_at    TEXT    NOT NULL                       -- 最後の操作（申請または承認）の日時
);
"""


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as conn:
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------- 取引

def add_transaction(date, kind, amount, account, memo="", source="manual"):
    if kind not in ("income", "expense"):
        raise ValueError("kind は income / expense のいずれかです")
    amount = int(amount)
    if amount <= 0:
        raise ValueError("金額は正の整数で入力してください")
    if account not in ALL_ACCOUNTS:
        raise ValueError(f"未定義の勘定科目です: {account}")
    datetime.strptime(date, "%Y-%m-%d")  # 形式チェック
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO transactions (date, kind, amount, account, memo, source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (date, kind, amount, account, memo, source, now_str()),
        )
        return cur.lastrowid


def list_transactions(month=None):
    """新しい順。month = 'YYYY-MM' で絞り込み。"""
    sql = "SELECT * FROM transactions"
    params = []
    if month:
        sql += " WHERE substr(date, 1, 7) = ?"
        params.append(month)
    sql += " ORDER BY date DESC, id DESC"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def delete_transaction(tx_id):
    with connect() as conn:
        conn.execute("DELETE FROM transactions WHERE id = ?", (int(tx_id),))


def list_months():
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT substr(date, 1, 7) AS m FROM transactions ORDER BY m DESC"
        )
        return [r["m"] for r in rows]


def list_years():
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT substr(date, 1, 4) AS y FROM transactions ORDER BY y DESC"
        )
        return [r["y"] for r in rows]


def totals(month=None):
    """収入合計・支出合計・差引。"""
    sql = ("SELECT COALESCE(SUM(CASE WHEN kind='income' THEN amount END), 0) AS income,"
           " COALESCE(SUM(CASE WHEN kind='expense' THEN amount END), 0) AS expense"
           " FROM transactions")
    params = []
    if month:
        sql += " WHERE substr(date, 1, 7) = ?"
        params.append(month)
    with connect() as conn:
        r = conn.execute(sql, params).fetchone()
    return {"income": r["income"], "expense": r["expense"], "net": r["income"] - r["expense"]}


def monthly_summary(year):
    """{1..12: {income, expense, net}}"""
    result = {m: {"income": 0, "expense": 0, "net": 0} for m in range(1, 13)}
    with connect() as conn:
        rows = conn.execute(
            "SELECT CAST(substr(date, 6, 2) AS INTEGER) AS m, kind, SUM(amount) AS total"
            " FROM transactions WHERE substr(date, 1, 4) = ? GROUP BY m, kind",
            (str(year),),
        )
        for r in rows:
            result[r["m"]][r["kind"]] = r["total"]
    for v in result.values():
        v["net"] = v["income"] - v["expense"]
    return result


def account_monthly(year):
    """{(kind, account): {1..12: amount}}"""
    data = {}
    with connect() as conn:
        rows = conn.execute(
            "SELECT kind, account, CAST(substr(date, 6, 2) AS INTEGER) AS m, SUM(amount) AS total"
            " FROM transactions WHERE substr(date, 1, 4) = ? GROUP BY kind, account, m",
            (str(year),),
        )
        for r in rows:
            data.setdefault((r["kind"], r["account"]), {})[r["m"]] = r["total"]
    return data


# ---------------------------------------------------------------- 経費申請

def add_claim(applicant, date, amount, description):
    applicant = applicant.strip()
    if not applicant:
        raise ValueError("申請者名を入力してください")
    amount = int(amount)
    if amount <= 0:
        raise ValueError("金額は正の整数で入力してください")
    datetime.strptime(date, "%Y-%m-%d")
    ts = now_str()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO expense_claims (applicant, date, amount, description, status,"
            " approved_by, created_at, acted_at) VALUES (?, ?, ?, ?, 'pending', NULL, ?, ?)",
            (applicant, date, amount, description, ts, ts),
        )
        return cur.lastrowid


def approve_claim(claim_id, approver):
    approver = approver.strip()
    if not approver:
        raise ValueError("承認者名を入力してください")
    with connect() as conn:
        cur = conn.execute(
            "UPDATE expense_claims SET status='approved', approved_by=?, acted_at=?"
            " WHERE id=? AND status='pending'",
            (approver, now_str(), int(claim_id)),
        )
        if cur.rowcount == 0:
            raise ValueError("対象の申請が見つからないか、既に承認済みです")


def list_claims():
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM expense_claims ORDER BY created_at DESC, id DESC")]


def claim_actors(month):
    """その月に「申請」または「承認」の操作をしたユーザーと操作内容。

    申請操作の日時は created_at、承認操作の日時は承認済みレコードの acted_at
    （承認時に更新される）で判定する。
    戻り値: {ユーザー名: set(['申請', '承認'])}
    """
    actors = {}
    with connect() as conn:
        for r in conn.execute(
            "SELECT DISTINCT applicant AS u FROM expense_claims"
            " WHERE substr(created_at, 1, 7) = ?", (month,)):
            actors.setdefault(r["u"], set()).add("申請")
        for r in conn.execute(
            "SELECT DISTINCT approved_by AS u FROM expense_claims"
            " WHERE status='approved' AND approved_by IS NOT NULL"
            " AND substr(acted_at, 1, 7) = ?", (month,)):
            actors.setdefault(r["u"], set()).add("承認")
    return actors
