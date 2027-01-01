"""The Japanese names of a report's page in Notion: the columns of the data source, and the values of the two that have a
fixed list. The owner makes the columns with these names, and reads the sentences here when a column is not as it has to
be. Python standard library only.
"""

TITLE = "タイトル"  # title
REPOSITORY = "リポジトリ"  # text
PR_URL = "PR の URL"  # url
COMMIT = "コミット"  # text
KIND = "種類"  # select
RESULT = "結果"  # select
BLOCKING = "マージを止める指摘"  # number

DATABASE_TITLE = "PR のレポート"  # of a database that the setup makes

# KIND
VERIFICATION = "検証"
TRIAGE = "判断"

# RESULT
PASSED = "合格"
FAILED = "不合格"
WAITS_FOR_OWNER = "判断待ち"
UNDECIDED = "未対応あり"
DECIDED = "対応ずみ"

# The type of each column, as Notion's fetch names it.
COLUMNS = {TITLE: "title", REPOSITORY: "text", PR_URL: "url", COMMIT: "text", KIND: "select", RESULT: "select",
           BLOCKING: "number"}
RESULTS = {VERIFICATION: (PASSED, FAILED), TRIAGE: (WAITS_FOR_OWNER, UNDECIDED, DECIDED)}
# As Notion shows them. A type that is not here shows as its name in the fetch.
TYPES = {"title": "タイトル", "text": "テキスト", "url": "URL", "select": "セレクト", "number": "数値",
         "multi_select": "マルチセレクト", "status": "ステータス"}


def missing_column(name, wanted, options=()):
    if options:
        return f"列「{name}」がありません。種類が「{TYPES[wanted]}」の列を作り、選択肢に{_quoted(options)}を入れてください。"
    return f"列「{name}」がありません。種類が「{TYPES[wanted]}」の列を作ってください。"


def wrong_type(name, found, wanted, options=()):
    if options:
        return (f"列「{name}」の種類が「{TYPES.get(found, found)}」です。「{TYPES[wanted]}」に変え、"
                f"選択肢に{_quoted(options)}を入れてください。")
    return f"列「{name}」の種類が「{TYPES.get(found, found)}」です。「{TYPES[wanted]}」に変えてください。"


def missing_option(name, option):
    return f"列「{name}」に選択肢「{option}」がありません。足してください。"


def taken_title(found):
    return f"列「{TITLE}」の種類が「{TYPES.get(found, found)}」です。この列を別の名前に変えてください。"


def other_title(title_column):
    """A database has one title column and cannot get a second one, so this one has to be renamed."""
    return f"種類が「{TYPES['title']}」の列「{title_column}」の名前を、「{TITLE}」に変えてください。"


def columns_message(automation, problems):
    """All that the owner has to know to fix the columns."""
    return "\n".join((
        f"{automation} のレポートを Notion に書けません。データベースの列が、必要な構成と違います。次のとおりに直してください。",
        *(f"- {problem}" for problem in problems),
        f"直すデータベースは、config/automations/{automation}.yaml の notion.data_source に書いてあるものです。"
        "必要な列の一覧は、dark-factory の orca/README.ja.md の「Notion のレポート」にあります。",
        "検証、修正、コミットステータス、マージは止まっていません。直すと、待っているページは 10 分ほどで自動で書かれます。"
        "直したら、この item に答えてください。"))


def _quoted(options):
    return "".join(f"「{option}」" for option in options)
