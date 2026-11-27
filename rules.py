"""CSV 摘要キーワード → 勘定科目の自動推測ルール。

収入/支出は金額の符号で判定する（正 = 収入、負 = 支出）。
ルールは上から順に評価し、最初に当たったものを採用する。
英数字のみのキーワード（au, ETC, NTT 等）は前後が英数字でないときだけ一致させ、
"AUTO" のような語に au が誤って当たらないようにしている。
"""
import re
import unicodedata

# (ルール名, 種別, 勘定科目, キーワード一覧)
RULES = [
    # ---- 収入
    ("売上入金", "income", "売上高",
     ["売上", "入金", "振込", "フリコミ", "カ）", "（カ", "株式会社", "報酬", "請求"]),

    # ---- 支出（具体的なものを先に）
    ("支払手数料", "expense", "支払手数料", ["振込手数料", "手数料", "決済手数料"]),
    ("広告宣伝費", "expense", "広告宣伝費",
     ["Google広告", "Google Ads", "Meta広告", "Facebook広告", "Yahoo広告", "広告", "チラシ"]),
    ("通信費", "expense", "通信費",
     ["NTT", "ドコモ", "docomo", "au", "KDDI", "ソフトバンク", "SoftBank", "楽天モバイル",
      "インターネット", "プロバイダ", "携帯", "電話", "サーバー", "ドメイン"]),
    ("旅費交通費", "expense", "旅費交通費",
     ["ガソリン", "ENEOS", "エネオス", "出光", "コスモ石油", "高速", "ETC", "NEXCO",
      "タクシー", "電車", "JR", "Suica", "PASMO", "新幹線", "航空", "ANA", "JAL",
      "バス", "駐車場", "パーキング", "ホテル", "宿泊"]),
    ("水道光熱費", "expense", "水道光熱費", ["電気", "電力", "ガス", "水道"]),
    ("地代家賃", "expense", "地代家賃", ["家賃", "賃料", "レンタルオフィス", "コワーキング"]),
    ("接待交際費", "expense", "接待交際費", ["会食", "飲食", "居酒屋", "レストラン", "贈答", "お歳暮", "お中元"]),
    ("荷造運賃", "expense", "荷造運賃",
     ["ヤマト運輸", "佐川", "ゆうパック", "郵便", "日本郵便", "宅急便", "送料", "レターパック"]),
    ("新聞図書費", "expense", "新聞図書費", ["書籍", "書店", "新聞", "雑誌", "Kindle", "紀伊國屋"]),
    ("租税公課", "expense", "租税公課", ["収入印紙", "印紙", "固定資産税", "自動車税", "事業税"]),
    ("諸会費", "expense", "諸会費", ["年会費", "会費", "組合費", "商工会"]),
    ("外注工賃", "expense", "外注工賃", ["外注", "業務委託"]),
    ("車両費", "expense", "車両費", ["車検", "自動車保険", "オイル交換", "タイヤ"]),
    ("修繕費", "expense", "修繕費", ["修理", "修繕"]),
    ("消耗品費", "expense", "消耗品費",
     ["コンビニ文具", "文具", "事務用品", "コピー用紙", "トナー", "Amazon", "アマゾン",
      "アスクル", "ASKUL", "ヨドバシ", "ビックカメラ", "ホームセンター", "100均", "ダイソー"]),
]

DEFAULT_INCOME_ACCOUNT = "売上高"
DEFAULT_EXPENSE_ACCOUNT = "雑費"


def _normalize(text):
    # 全角英数 → 半角などを揃える（ＮＴＴ → NTT）
    return unicodedata.normalize("NFKC", text or "")


def _compile(keyword):
    kw = _normalize(keyword)
    if re.fullmatch(r"[A-Za-z0-9 ]+", kw):
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(kw) + r"(?![A-Za-z0-9])", re.IGNORECASE)
    return re.compile(re.escape(kw), re.IGNORECASE)


_COMPILED = [(name, kind, account, [_compile(k) for k in kws]) for name, kind, account, kws in RULES]


def guess(description, amount):
    """摘要と符号付き金額から (kind, account, rule_name) を返す。

    rule_name はどのルールにも当たらなかった場合 None（デフォルト科目を適用）。
    """
    kind = "income" if amount > 0 else "expense"
    text = _normalize(description)
    for name, rule_kind, account, patterns in _COMPILED:
        if rule_kind != kind:
            continue
        if any(p.search(text) for p in patterns):
            return kind, account, name
    default = DEFAULT_INCOME_ACCOUNT if kind == "income" else DEFAULT_EXPENSE_ACCOUNT
    return kind, default, None
