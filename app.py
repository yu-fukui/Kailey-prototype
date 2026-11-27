"""会計システム試作 v1 — エントリポイント（http.server + sqlite3、標準ライブラリのみ）。

起動: python3 app.py  →  http://localhost:8000/
"""
import csv
import email.parser
import email.policy
import html
import io
import re
import sys
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import db
import rules

PORT = 8000
MAX_BODY = 5 * 1024 * 1024  # アップロード上限 5MB
BASE_FEE = 5480             # 経費精算 基本料（仮）
PER_USER_FEE = 300          # 従量課金 単価

KIND_LABEL = {"income": "収入", "expense": "支出"}
SOURCE_LABEL = {"manual": "手入力", "csv": "CSV"}
STATUS_LABEL = {"pending": "申請中", "approved": "承認済み"}


# ================================================================ HTML ヘルパ

def e(value):
    return html.escape("" if value is None else str(value), quote=True)


def yen(n):
    return f"{int(n):,}円"


def yen_cell(n):
    cls = ' class="num neg"' if n < 0 else ' class="num"'
    return f"<td{cls}>{int(n):,}</td>"


STYLE = """
body{font-family:"Hiragino Sans","Noto Sans JP","Yu Gothic",sans-serif;margin:0;background:#f5f6f8;color:#222}
header{background:#1f4e79;color:#fff;padding:10px 20px}
header h1{font-size:18px;margin:0 0 6px}
nav a{color:#fff;margin-right:14px;text-decoration:none}
nav a.cur{text-decoration:underline;font-weight:bold}
main{padding:16px 20px;max-width:1200px}
table{border-collapse:collapse;background:#fff;margin:8px 0 16px}
th,td{border:1px solid #ccd;padding:4px 8px;font-size:14px}
th{background:#e8edf3}
td.num{text-align:right;font-variant-numeric:tabular-nums}
td.neg{color:#c00}
.box{background:#fff;border:1px solid #ccd;padding:12px 16px;margin:8px 0 16px;display:inline-block}
.msg{background:#e6f4ea;border:1px solid #9c9;padding:8px 12px;margin:8px 0}
.err{background:#fdecea;border:1px solid #e99;padding:8px 12px;margin:8px 0}
form.inline{display:inline}
label{display:inline-block;min-width:90px}
.row{margin:6px 0}
.big{font-size:20px;font-weight:bold}
small{color:#666}
"""

NAV = [("/", "取引一覧"), ("/new", "取引登録"), ("/import", "CSV取込"),
       ("/report", "集計レポート"), ("/claims", "経費申請"), ("/billing", "請求試算")]


def page(title, body, current="/"):
    cur = ' class="cur"'
    links = "".join(
        f'<a href="{href}"{cur if href == current else ""}>{label}</a>'
        for href, label in NAV)
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><title>{e(title)} | 会計試作v1</title>
<style>{STYLE}</style></head>
<body><header><h1>会計システム試作 v1</h1><nav>{links}</nav></header>
<main><h2>{e(title)}</h2>{body}</main></body></html>"""


def flash(query):
    out = ""
    if "msg" in query:
        out += f'<div class="msg">{e(query["msg"])}</div>'
    if "err" in query:
        out += f'<div class="err">{e(query["err"])}</div>'
    return out


def account_options(selected=None):
    opts = ['<optgroup label="収入">']
    opts += [f'<option{" selected" if a == selected else ""}>{e(a)}</option>' for a in db.INCOME_ACCOUNTS]
    opts.append('</optgroup><optgroup label="支出">')
    opts += [f'<option{" selected" if a == selected else ""}>{e(a)}</option>' for a in db.EXPENSE_ACCOUNTS]
    opts.append("</optgroup>")
    return "".join(opts)


def valid_month(s):
    return bool(s) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", s) is not None


def parse_amount(text):
    """'1,234' '¥1,234' '-500' '△500' → int。空なら None。"""
    t = (text or "").strip().replace(",", "").replace("¥", "").replace("￥", "").replace("円", "")
    t = t.replace("△", "-").replace("▲", "-").replace("−", "-")
    if not t:
        return None
    return int(float(t))


def normalize_date(text):
    t = (text or "").strip().replace("/", "-").replace(".", "-")
    return datetime.strptime(t, "%Y-%m-%d").strftime("%Y-%m-%d")


# ================================================================ CSV 取込

DATE_COLS = ("日付", "取引日", "利用日", "date")
DESC_COLS = ("摘要", "内容", "取引内容", "利用店名", "description", "memo")
AMOUNT_COLS = ("金額", "amount")
IN_COLS = ("入金", "入金額", "預入")
OUT_COLS = ("出金", "出金額", "支払", "引出")


def decode_csv(raw):
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("CSVの文字コードを判別できません（UTF-8 / Shift_JIS に対応）")


def import_csv(raw):
    """CSV バイト列を取り込み、結果 dict を返す。"""
    text = decode_csv(raw)
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise ValueError("CSVが空です")

    header = [h.strip() for h in rows[0]]

    def find(names):
        for i, h in enumerate(header):
            if h.lower() in [n.lower() for n in names]:
                return i
        return None

    i_date, i_desc = find(DATE_COLS), find(DESC_COLS)
    i_amt, i_in, i_out = find(AMOUNT_COLS), find(IN_COLS), find(OUT_COLS)
    if i_date is None or i_desc is None or (i_amt is None and i_in is None and i_out is None):
        # ヘッダー名が想定外 → 「日付,摘要,金額」の列順とみなす
        i_date, i_desc, i_amt, i_in, i_out = 0, 1, 2, None, None

    imported, skipped, breakdown = [], [], {}
    for lineno, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        try:
            d = normalize_date(row[i_date])
            desc = row[i_desc].strip()
            if i_amt is not None:
                amount = parse_amount(row[i_amt])
            else:
                inc = parse_amount(row[i_in]) if i_in is not None and i_in < len(row) else None
                out = parse_amount(row[i_out]) if i_out is not None and i_out < len(row) else None
                amount = (inc or 0) - (out or 0)
            if not amount:
                raise ValueError("金額が0または空です")
            kind, account, rule_name = rules.guess(desc, amount)
            db.add_transaction(d, kind, abs(amount), account, desc, source="csv")
        except (ValueError, IndexError) as ex:
            skipped.append((lineno, ",".join(row), str(ex)))
            continue
        imported.append({"date": d, "desc": desc, "kind": kind, "amount": abs(amount),
                         "account": account, "rule": rule_name or "（該当なし→既定科目）"})
        key = (kind, account)
        b = breakdown.setdefault(key, {"count": 0, "total": 0})
        b["count"] += 1
        b["total"] += abs(amount)
    return {"imported": imported, "skipped": skipped, "breakdown": breakdown}


def parse_multipart(content_type, body):
    """multipart/form-data を email パッケージで解析し {name: (filename, bytes)} を返す。"""
    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ValueError("multipart/form-data として解析できません")
    fields = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name:
            fields[name] = (part.get_filename(), part.get_payload(decode=True) or b"")
    return fields


# ================================================================ 画面

def view_index(q):
    month = q.get("month", "")
    if month and not valid_month(month):
        month = ""
    txs = db.list_transactions(month or None)
    t = db.totals(month or None)
    months = db.list_months()
    month_links = " ".join(f'<a href="/?month={m}">{m}</a>' for m in months[:12])
    rows = "".join(
        f"<tr><td>{e(x['date'])}</td><td>{KIND_LABEL[x['kind']]}</td><td>{e(x['account'])}</td>"
        f"{yen_cell(x['amount'])}<td>{e(x['memo'])}</td><td>{SOURCE_LABEL.get(x['source'], x['source'])}</td>"
        f'<td><form class="inline" method="post" action="/delete" onsubmit="return confirm(\'削除しますか？\')">'
        f'<input type="hidden" name="id" value="{x["id"]}"><input type="hidden" name="month" value="{e(month)}">'
        f'<button>削除</button></form></td></tr>'
        for x in txs) or '<tr><td colspan="7">取引がありません</td></tr>'
    label = f"{month} の合計" if month else "全期間の合計"
    body = f"""{flash(q)}
<form method="get" action="/">月で絞り込み:
 <input type="month" name="month" value="{e(month)}"> <button>表示</button> <a href="/">すべて表示</a></form>
<div><small>データのある月: {month_links or "なし"}</small></div>
<div class="box"><b>{label}</b><br>
 収入 <span class="big">{yen(t['income'])}</span> ／ 支出 <span class="big">{yen(t['expense'])}</span>
 ／ 差引 <span class="big">{yen(t['net'])}</span></div>
<table><tr><th>日付</th><th>区分</th><th>勘定科目</th><th>金額(円)</th><th>メモ</th><th>入力元</th><th></th></tr>
{rows}</table>"""
    return page("取引一覧", body, "/")


def view_new(q, values=None, error=None):
    v = values or {}
    kind = v.get("kind", "expense")
    body = f"""{flash(q)}{f'<div class="err">{e(error)}</div>' if error else ''}
<form method="post" action="/new" class="box">
<div class="row"><label>日付</label><input type="date" name="date" required value="{e(v.get('date', date.today().isoformat()))}"></div>
<div class="row"><label>区分</label>
 <label style="min-width:0"><input type="radio" name="kind" value="income"{" checked" if kind == "income" else ""}>収入</label>
 <label style="min-width:0"><input type="radio" name="kind" value="expense"{" checked" if kind == "expense" else ""}>支出</label></div>
<div class="row"><label>金額（円）</label><input type="number" name="amount" min="1" step="1" required value="{e(v.get('amount', ''))}"></div>
<div class="row"><label>勘定科目</label><select name="account">{account_options(v.get('account', '消耗品費'))}</select></div>
<div class="row"><label>メモ</label><input type="text" name="memo" size="40" value="{e(v.get('memo', ''))}"></div>
<div class="row"><button>登録</button></div>
</form>
<p><small>区分と勘定科目の整合（収入なら売上高）は登録時にチェックします。</small></p>"""
    return page("取引登録", body, "/new")


def view_import(q, result=None, error=None):
    out = ""
    if error:
        out += f'<div class="err">{e(error)}</div>'
    if result:
        n, s = len(result["imported"]), len(result["skipped"])
        out += f'<div class="msg">{n} 件を取り込みました。' + (f"（{s} 件はスキップ）" if s else "") + "</div>"
        out += "<h3>推測内訳</h3><table><tr><th>区分</th><th>勘定科目</th><th>件数</th><th>金額(円)</th></tr>"
        for (kind, acc), b in sorted(result["breakdown"].items(),
                                     key=lambda kv: (kv[0][0] != "income", db.ALL_ACCOUNTS.index(kv[0][1]))):
            out += f"<tr><td>{KIND_LABEL[kind]}</td><td>{e(acc)}</td><td class=\"num\">{b['count']}</td>{yen_cell(b['total'])}</tr>"
        out += "</table><h3>取込明細</h3><table><tr><th>日付</th><th>摘要</th><th>区分</th><th>金額(円)</th><th>推測科目</th><th>適用ルール</th></tr>"
        for x in result["imported"]:
            out += (f"<tr><td>{e(x['date'])}</td><td>{e(x['desc'])}</td><td>{KIND_LABEL[x['kind']]}</td>"
                    f"{yen_cell(x['amount'])}<td>{e(x['account'])}</td><td>{e(x['rule'])}</td></tr>")
        out += "</table>"
        if result["skipped"]:
            out += "<h3>スキップした行</h3><table><tr><th>行</th><th>内容</th><th>理由</th></tr>"
            out += "".join(f"<tr><td>{ln}</td><td>{e(raw)}</td><td>{e(why)}</td></tr>"
                           for ln, raw, why in result["skipped"])
            out += "</table>"
    rule_rows = "".join(
        f"<tr><td>{KIND_LABEL[k]}</td><td>{e(acc)}</td><td>{e('、'.join(kws))}</td></tr>"
        for _, k, acc, kws in rules.RULES)
    body = f"""{out}
<form method="post" action="/import" enctype="multipart/form-data" class="box">
<div class="row"><input type="file" name="file" accept=".csv,text/csv" required></div>
<div class="row"><button>取り込む</button></div>
<small>形式: ヘッダーあり「日付,摘要,金額」。金額が負数なら支出、正数なら収入。<br>
「入金」「出金」列を持つ明細にも対応。文字コードは UTF-8 / Shift_JIS。</small>
</form>
<details><summary>自動推測ルール一覧（上から順に評価。該当なしは 支出→雑費 / 収入→売上高）</summary>
<table><tr><th>区分</th><th>勘定科目</th><th>キーワード</th></tr>{rule_rows}</table></details>"""
    return page("CSV取込", body, "/import")


def view_report(q):
    years = db.list_years()
    this_year = str(date.today().year)
    year = q.get("year") or (years[0] if years else this_year)
    if not re.fullmatch(r"\d{4}", year):
        year = this_year
    if year not in years:
        years = sorted(set(years) | {year}, reverse=True)
    opts = "".join(f'<option{" selected" if y == year else ""}>{y}</option>' for y in years)

    ms = db.monthly_summary(year)
    head = "".join(f"<th>{m}月</th>" for m in range(1, 13))
    tot = {k: sum(ms[m][k] for m in ms) for k in ("income", "expense", "net")}
    monthly = (f"<table><tr><th></th>{head}<th>年間合計</th></tr>"
               + "".join(f"<tr><th>{label}</th>" + "".join(yen_cell(ms[m][k]) for m in range(1, 13))
                         + yen_cell(tot[k]) + "</tr>"
                         for k, label in (("income", "収入合計"), ("expense", "支出合計"), ("net", "差引")))
               + "</table>")

    am = db.account_monthly(year)

    def acc_rows(kind, accounts):
        out, col_tot = "", {m: 0 for m in range(1, 13)}
        for acc in accounts:
            vals = am.get((kind, acc), {})
            for m in range(1, 13):
                col_tot[m] += vals.get(m, 0)
            out += (f"<tr><td>{e(acc)}</td>" + "".join(yen_cell(vals.get(m, 0)) for m in range(1, 13))
                    + yen_cell(sum(vals.values())) + "</tr>")
        return out, col_tot

    # 定義外の科目名が DB にあっても落とさない
    extra_in = sorted({a for k, a in am if k == "income" and a not in db.INCOME_ACCOUNTS})
    extra_ex = sorted({a for k, a in am if k == "expense" and a not in db.EXPENSE_ACCOUNTS})
    in_rows, in_tot = acc_rows("income", db.INCOME_ACCOUNTS + extra_in)
    ex_rows, ex_tot = acc_rows("expense", db.EXPENSE_ACCOUNTS + extra_ex)

    def total_row(label, col):
        return (f"<tr><th>{label}</th>" + "".join(yen_cell(col[m]) for m in range(1, 13))
                + yen_cell(sum(col.values())) + "</tr>")

    net_col = {m: in_tot[m] - ex_tot[m] for m in range(1, 13)}
    by_account = (f"<table><tr><th>勘定科目</th>{head}<th>年間合計</th></tr>"
                  f'<tr><th colspan="14" style="text-align:left">【収入】</th></tr>{in_rows}{total_row("収入計", in_tot)}'
                  f'<tr><th colspan="14" style="text-align:left">【経費】</th></tr>{ex_rows}{total_row("経費計", ex_tot)}'
                  f"{total_row('所得金額（差引）', net_col)}</table>")

    body = f"""<form method="get" action="/report">対象年: <select name="year">{opts}</select> <button>表示</button></form>
<h3>{e(year)}年 月次集計</h3>{monthly}
<h3>{e(year)}年 勘定科目別集計（損益計算書イメージ）</h3>{by_account}
<small>単位: 円。青色申告特別控除前の金額です。</small>"""
    return page("集計レポート", body, "/report")


def view_claims(q):
    claims = db.list_claims()
    rows = ""
    for c in claims:
        if c["status"] == "pending":
            action = (f'<form class="inline" method="post" action="/claims/approve">'
                      f'<input type="hidden" name="id" value="{c["id"]}">'
                      f'<input type="text" name="approver" placeholder="承認者名" size="10" required> '
                      f"<button>承認</button></form>")
        else:
            action = f"承認者: {e(c['approved_by'])}"
        rows += (f"<tr><td>{c['id']}</td><td>{e(c['applicant'])}</td><td>{e(c['date'])}</td>"
                 f"{yen_cell(c['amount'])}<td>{e(c['description'])}</td><td>{STATUS_LABEL[c['status']]}</td>"
                 f"<td>{e(c['created_at'])}</td><td>{e(c['acted_at'])}</td><td>{action}</td></tr>")
    rows = rows or '<tr><td colspan="9">申請はまだありません</td></tr>'
    body = f"""{flash(q)}
<form method="post" action="/claims" class="box"><b>新規申請</b>
<div class="row"><label>申請者名</label><input type="text" name="applicant" required></div>
<div class="row"><label>日付</label><input type="date" name="date" required value="{date.today().isoformat()}"></div>
<div class="row"><label>金額（円）</label><input type="number" name="amount" min="1" step="1" required></div>
<div class="row"><label>内容</label><input type="text" name="description" size="40"></div>
<div class="row"><button>申請する</button></div></form>
<table><tr><th>ID</th><th>申請者</th><th>日付</th><th>金額(円)</th><th>内容</th><th>状態</th>
<th>申請日時</th><th>最終操作日時</th><th>操作</th></tr>{rows}</table>"""
    return page("経費申請", body, "/claims")


def view_billing(q):
    month = q.get("month", "")
    if not valid_month(month):
        month = date.today().strftime("%Y-%m")
    actors = db.claim_actors(month)
    n = len(actors)
    usage = PER_USER_FEE * n
    total = BASE_FEE + usage
    rows = "".join(f"<tr><td>{e(u)}</td><td>{'・'.join(sorted(ops, key=['申請', '承認'].index))}</td></tr>"
                   for u, ops in sorted(actors.items())) or '<tr><td colspan="2">対象ユーザーはいません</td></tr>'
    body = f"""<form method="get" action="/billing">対象月: <input type="month" name="month" value="{month}"> <button>試算</button></form>
<div class="box"><b>{month} 請求イメージ</b>
<table>
<tr><td>基本料（月額・仮）</td>{yen_cell(BASE_FEE)}</tr>
<tr><td>従量課金 {PER_USER_FEE}円 × {n}人</td>{yen_cell(usage)}</tr>
<tr><th>合計</th><td class="num big">{total:,}</td></tr>
</table><small>単位: 円（税抜イメージ）</small></div>
<h3>課金対象ユーザー（{n}人）</h3>
<table><tr><th>ユーザー</th><th>当月の操作</th></tr>{rows}</table>
<p><small>その月に経費精算で「申請」または「承認」の操作をしたユニークユーザー数で計算します。
申請は申請操作日時、承認は承認操作日時で月を判定します（経費の発生日ではありません）。
同じ人が申請と承認の両方をしても1人として数えます。</small></p>"""
    return page("請求試算", body, "/billing")


# ================================================================ ハンドラ

class Handler(BaseHTTPRequestHandler):
    server_version = "KaikeiProto/1.0"

    # ---- 共通
    def send_html(self, content, status=200):
        data = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("アップロードサイズが大きすぎます（上限5MB）")
        return self.rfile.read(length)

    def read_form(self):
        qs = parse_qs(self.read_body().decode("utf-8"), keep_blank_values=True)
        return {k: v[0] for k, v in qs.items()}

    @staticmethod
    def query_dict(url):
        return {k: v[0] for k, v in parse_qs(url.query).items()}

    # ---- GET
    def do_GET(self):
        url = urlparse(self.path)
        q = self.query_dict(url)
        routes = {"/": view_index, "/new": view_new, "/import": view_import,
                  "/report": view_report, "/claims": view_claims, "/billing": view_billing}
        view = routes.get(url.path)
        if view is None:
            self.send_html(page("ページが見つかりません", '<p><a href="/">取引一覧へ戻る</a></p>'), 404)
            return
        self.send_html(view(q))

    # ---- POST
    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/new":
                self.post_new()
            elif path == "/delete":
                f = self.read_form()
                db.delete_transaction(f["id"])
                m = f.get("month", "")
                self.redirect("/?" + (f"month={quote(m)}&" if valid_month(m) else "") + "msg=" + quote("削除しました"))
            elif path == "/import":
                self.post_import()
            elif path == "/claims":
                f = self.read_form()
                try:
                    db.add_claim(f.get("applicant", ""), f.get("date", ""), f.get("amount", ""), f.get("description", "").strip())
                    self.redirect("/claims?msg=" + quote("申請を登録しました"))
                except ValueError as ex:
                    self.redirect("/claims?err=" + quote(f"申請できません: {ex}"))
            elif path == "/claims/approve":
                f = self.read_form()
                try:
                    db.approve_claim(f.get("id", "0"), f.get("approver", ""))
                    self.redirect("/claims?msg=" + quote("承認しました"))
                except ValueError as ex:
                    self.redirect("/claims?err=" + quote(f"承認できません: {ex}"))
            else:
                self.send_html(page("ページが見つかりません", ""), 404)
        except Exception as ex:  # 想定外エラーでもサーバは落とさない
            self.log_error("POST %s failed: %r", path, ex)
            self.send_html(page("エラー", f'<div class="err">{e(ex)}</div>'), 500)

    def post_new(self):
        f = self.read_form()
        kind = f.get("kind", "")
        account = f.get("account", "")
        error = None
        if kind == "income" and account not in db.INCOME_ACCOUNTS:
            error = "収入には収入科目（売上高）を選んでください"
        elif kind == "expense" and account not in db.EXPENSE_ACCOUNTS:
            error = "支出には経費科目を選んでください"
        else:
            try:
                db.add_transaction(f.get("date", ""), kind, f.get("amount", ""), account, f.get("memo", "").strip())
            except ValueError as ex:
                error = f"入力エラー: {ex}"
        if error:
            self.send_html(view_new({}, f, error), 400)
        else:
            self.redirect("/?month=" + f["date"][:7] + "&msg=" + quote("登録しました"))

    def post_import(self):
        ctype = self.headers.get("Content-Type", "")
        if not ctype.startswith("multipart/form-data"):
            self.send_html(view_import({}, error="multipart/form-data で送信してください"), 400)
            return
        try:
            fields = parse_multipart(ctype, self.read_body())
            if "file" not in fields or not fields["file"][1]:
                raise ValueError("ファイルが選択されていません")
            result = import_csv(fields["file"][1])
        except ValueError as ex:
            self.send_html(view_import({}, error=str(ex)), 400)
            return
        self.send_html(view_import({}, result=result))


def main():
    db.init_db()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"会計システム試作 v1: http://localhost:{port}/  （Ctrl+C で停止）")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
