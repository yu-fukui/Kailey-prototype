# kaikei-prototype

freee会計に近い会計システムの試作v1。Claude Codeで作成。Python標準ライブラリのみ（http.server + sqlite3）で動作する、単一ユーザー向けのローカルWebアプリです。

## 起動方法

```
python3 app.py
```

ブラウザで http://localhost:8000/ を開きます。データは起動時に `kaikei.db`（SQLite）へ自動生成されます。

ウェブ公開（PythonAnywhere 無料枠）の手順は [DEPLOY.md](DEPLOY.md) を参照してください。

## 機能

- 取引の登録・一覧・削除（勘定科目は青色申告の標準科目）
- 銀行・カード明細CSVの取り込み（日付,摘要,金額 形式／入金・出金2列形式対応、UTF-8・Shift_JIS自動判定）
- 摘要キーワードから勘定科目を自動推測（rules.py、16ルール）
- 月ごとの帳簿表示
- 集計レポート（月次の収入・支出・差引、勘定科目別の年間集計）
- 経費精算の申請・承認（簡易版）
- 請求試算：その月に申請または承認をした人数 × 300円 ＋ 基本料（freee法人の従量課金の再現）

## ファイル

- `app.py` — HTTPサーバと全画面
- `db.py` — SQLiteの初期化とCRUD・集計
- `rules.py` — 摘要→勘定科目の推測ルール
- `sample.csv` — 検証用サンプル明細
- `SPEC.md` — 仕様メモ

## 注意

試作です。認証なし・単一ユーザー前提。銀行API・e-Tax等の外部連携はありません。
