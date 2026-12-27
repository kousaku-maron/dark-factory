"""Every sentence of the commit statuses, all Japanese and all in this file. GitHub shows them to everyone who can read
the repository, so they hold counts and never the text of a finding. Python standard library only.
"""

RUNNING = "検証しています"
WAITS = "検証の順番を待っています"
CI_RUNS = "CI の結果を待っています"
CI_STOPS = "CI が成功したら検証します"
BASELINE = "導入の前からあるコミットです。新しいコミットから検証します"
CANNOT_START = "検証を始められません。Bot の設定を確認してください"
UNREADABLE = "検証の記録を読めません"


def no_result(failures):
    return f"検証が {failures} 回続けて、結果を残さずに終わりました"


def blocked(findings):
    return f"マージを止める指摘が {findings} 件あります"


def passed(suggestions):
    return "マージを止める指摘はありません" + (f"（提案 {suggestions} 件）" if suggestions else "")
