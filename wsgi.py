# 会計システム試作 v1 — WSGI エントリポイント
#
# 【PythonAnywhere での使い方】
#   Web タブの「WSGI configuration file」（/var/www/<ユーザー名>_pythonanywhere_com_wsgi.py）を開き、
#   中身をすべて消してから、このファイルの内容をまるごと貼り付けて保存し、Reload してください。
#   手順の詳細は DEPLOY.md を参照。
#
# 【パスワード保護（公開時は必須）】
#   下の行のコメント（先頭の「# 」）を外し、"ここに自分のパスワード" を自分で決めた値に書き換えてください。
#   ※ WSGI 設定ファイル（/var/www/ 側）にだけ書き、このリポジトリ／GitHub には絶対に上げないこと。
#
# os.environ["KAIKEI_PASSWORD"] = "ここに自分のパスワード"

import os
import sys


def _find_project_dir():
    """app.py があるプロジェクトディレクトリを探す。"""
    candidates = []
    if os.environ.get("KAIKEI_PROJECT_DIR"):
        candidates.append(os.environ["KAIKEI_PROJECT_DIR"])
    try:
        candidates.append(os.path.dirname(os.path.abspath(__file__)))
    except NameError:
        pass
    home = os.path.expanduser("~")
    candidates.append(os.path.join(home, "Kailey-prototype"))
    candidates.append(os.path.join(home, "kaikei_prototype"))
    for d in candidates:
        if d and os.path.isfile(os.path.join(d, "app.py")):
            return d
    raise RuntimeError("app.py が見つかりません。KAIKEI_PROJECT_DIR にプロジェクトのパスを設定してください。"
                       f"（探した場所: {candidates}）")


PROJECT_DIR = _find_project_dir()
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from app import wsgi_application as application  # noqa: E402
