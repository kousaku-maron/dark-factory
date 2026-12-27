"""Every sentence of the commit statuses, all Japanese and all in this file. GitHub shows them to everyone who can read
the repository, so they hold counts and never the text of a comment or a finding. Python standard library only.
"""

RUNNING = "worker が対応しています"
HELD = "ほかの作業が終わるのを待っています"
WAITS = "対応の順番を待っています"
NEW = "新しいコミットを確認しています"
CANNOT_START = "worker を始められません。Bot の設定を確認してください"
GAVE_UP = "修正の上限に達したか、worker が続けて止まりました。オーナーの対応が必要です"

CONFLICT = "コンフリクト"
UNKNOWN_CONFLICT = "コンフリクトの有無の確認"
CI = "CI の結果"
VERIFICATION = "検証の結果"
COMMENTS_UNREAD = "コメントの読み込み"


def ci_failed(count):
    return f"CI の失敗 {count} 件"


def comments(count):
    return f"終わっていないコメント {count} 件"


def findings(count):
    return f"検証の指摘 {count} 件"


def questions(count):
    return f"質問 {count} 件"


def left(what):
    return f"残っています: {'、'.join(what)}"


def owner(what):
    return f"オーナーの返事か対応を待っています: {'、'.join(what)}"


def waits(what):
    return f"待っています: {'、'.join(what)}"


def done(suggestions):
    return "残っているものはありません" + (f"（対応していない提案 {suggestions} 件）" if suggestions else "")
