"""What the owner reads on the Orca item of a PR, and what they answered there.

The item is the only record of the owner's consent: read_answer() takes it from the item's events each time, so neither an
agent nor a saved file can say yes for the owner. The owner reads Japanese. Python standard library only, no I/O.
"""
from __future__ import annotations

import dataclasses

import github
import readiness

MERGE, LATER = "マージする", "まだマージしない"
OPTIONS = (MERGE, LATER)
NOTHING, OTHER_WORDS = "nothing", "other_words"
REFUSED = "refused"      # this bot acted on the newest answer already, and did not merge
NOT_ASKED = "not_asked"  # the newest question on the item is not this one
FIELDS = (("changes", "何が変わるか"), ("before", "いま"), ("after", "マージした後"), ("notes", "注意点"))
MAX_FIELD = 600
DONE_MEANS = "PR がマージされたか、閉じられた"
WHY_NOT = {
    readiness.CLOSED: "PR が閉じられていた",
    readiness.DRAFT: "PR がドラフトに戻っていた",
    readiness.AUTO_MERGE: "自動マージがオンになっていた。条件がそろえば GitHub がマージする",
    readiness.CONFLICT: "コンフリクトがあった",
    readiness.BLOCKED: "必須のチェックが終わっていないか、失敗したか、承認が足りなかった",
    readiness.BEHIND: "ブランチがマージ先より古かった",
    readiness.CHECKS: "チェックが終わっていないか、失敗していた",
}
NEW_COMMIT = "聞いた後に、新しいコミットが積まれていた"
OTHER_BASE = "聞いた後に、マージ先のブランチが変わっていた"
NOT_MERGED = "マージしませんでした。"  # a comment of this bot that starts so uses up the answer before it
MERGED_IT, ALREADY_MERGED = "PR をマージした", "PR はもうマージされていた"
ENDED = {github.MERGED: "PR がマージされた", github.CLOSED: "PR が閉じられた"}
ASK_AGAIN = "新しいコミットが積まれて、マージできる状態になったら、また聞きます。"
SAME_COMMIT = f"同じコミットのままマージできる状態に戻ったときは、このアイテムに「{MERGE}」とだけ書けば、もう一度マージを試します。"


@dataclasses.dataclass(frozen=True)
class Answer:
    choice: str        # one of OPTIONS, NOTHING, OTHER_WORDS, REFUSED, or NOT_ASKED
    context: str = ""  # what the item showed with the question, when the owner answered it


def title(pr):
    return f"マージの確認: {pr.name}"


def prompt(number, sha):
    """The question line. It names the commit, so an answer to it is about that commit."""
    return f"#{number} のコミット {sha[:12]} をマージしますか？"


def target_line(base):
    return f"**マージ先**: `{base}`"


def _inline(text):
    """A text that somebody else wrote, on one line and without what would make a link or code of it."""
    return " ".join(text.split()).translate(str.maketrans("[]`<>", "［］'＜＞"))


def comment(look, text):
    """The text above the question. text has the FIELDS."""
    pr = look.pr
    lines = [f"[{pr.name} {_inline(pr.title)}]({pr.url})（{pr.author}）", ""]
    for name, heading in FIELDS:
        lines += [f"**{heading}**: {' '.join(text[name].split())}", ""]
    for heading, names in (("失敗している、必須でないチェック", look.checks.failed), ("まだ動いている、必須でないチェック", look.checks.running)):
        if names:
            lines += [f"**{heading}**: {', '.join(map(_inline, names))}", ""]
    return "\n".join([*lines, target_line(pr.base)]) + "\n"


def refused(why):
    return f"{NOT_MERGED}{why}。\n\n{ASK_AGAIN}{SAME_COMMIT}\n"


def by_github(error):
    return f"GitHub が断った（{error}）"


def moved(why):
    return f"{NOT_MERGED}{why}。\n\n{ASK_AGAIN}\n"


def postponed():
    return f"わかりました。{ASK_AGAIN}\n"


def is_asked(events, number, sha):
    """Whether the item has ever asked about this commit."""
    return any(q.get("prompt") == prompt(number, sha) for e in events for q in _questions(e))


def read_answer(events, number, sha):
    """The Answer to the question about this commit. The owner's newest comment since the question decides, so a later
    "wait" takes a yes back."""
    asked = [i for i, e in enumerate(events) if _questions(e)]
    if not asked or [q.get("prompt") for q in _questions(events[asked[-1]])] != [prompt(number, sha)]:
        return Answer(NOT_ASKED)
    question = events[asked[-1]]
    context = question["data"]["ask"].get("context") or ""
    for event in reversed(events[asked[-1] + 1:]):
        if event["kind"] != "commented":
            continue
        who, words = event["actor"]["kind"], (event["data"].get("text") or "").strip()
        if who == "bot" and words.startswith(NOT_MERGED):
            return Answer(REFUSED)
        if who == "owner":
            fits = words in OPTIONS and event["data"].get("answers", question["id"]) == question["id"]
            return Answer(words if fits else OTHER_WORDS, context)
    return Answer(NOTHING)


def shows_target(answer, base):
    return target_line(base) in answer.context.splitlines()


def _questions(event):
    if event["kind"] != "commented" or event["actor"]["kind"] != "bot":
        return []
    return ((event.get("data") or {}).get("ask") or {}).get("questions") or []
