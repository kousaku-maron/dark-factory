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
MAX_NAMES = 10  # of checks. Orca takes no more than 8000 characters beside a question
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
REOPENED = "聞いた後に、PR が閉じられ、開き直されていた"
NOT_MERGED = "マージしませんでした。"  # a comment of this bot that starts so uses up the answer before it
MERGED_IT, ALREADY_MERGED = "PR をマージした", "PR はもうマージされていた"
ENDED = {github.MERGED: "PR がマージされた", github.CLOSED: "PR が閉じられた"}
TARGET = "**マージ先**: "
ASK_AGAIN = "新しいコミットが積まれるか、PR が閉じて開き直された後に、マージできる状態になったら、また聞きます。"
SAME_COMMIT = f"PR が開いたまま、同じコミットでマージできる状態に戻ったときは、このアイテムに「{MERGE}」とだけ書けば、もう一度マージを試します。"


@dataclasses.dataclass(frozen=True)
class Answer:
    choice: str       # one of OPTIONS, NOTHING, OTHER_WORDS, REFUSED, or NOT_ASKED
    target: str = ""  # the target_line() that the owner had seen last when they answered


def title(pr):
    return f"マージの確認: {pr.name}"


def prompt(number, sha):
    """The question line. Of the commit it has only the start, because the owner reads it; commit_line() has it all."""
    return f"#{number} のコミット {sha[:12]} をマージしますか？"


def commit_line(name, sha, reopened):
    """What the question is about, and nothing else has the same. A PR that was opened again is asked about anew, so the
    line says since which reopening."""
    return f"**コミット**: `{name.lower()}` の `{sha}`" + (f"（`{reopened}` に開き直した後）" if reopened else "")


def target_line(base):
    return f"{TARGET}`{base}`"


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
            more = f"、ほか {len(names) - MAX_NAMES} 件" if len(names) > MAX_NAMES else ""
            lines += [f"**{heading}**: {', '.join(map(_inline, names[:MAX_NAMES]))}{more}", ""]
    return "\n".join([*lines, commit_line(pr.name, pr.sha, pr.reopened), "", target_line(pr.base)]) + "\n"


def refused(why):
    return f"{NOT_MERGED}{why}。\n\n{ASK_AGAIN}{SAME_COMMIT}\n"


def other_target(base):
    return refused("聞いた後に、マージ先のブランチが変わっていた") + f"\n{target_line(base)}\n"


def by_github(error):
    return f"GitHub が断った（{error}）"


def moved(why):
    return f"{NOT_MERGED}{why}。\n\n{ASK_AGAIN}\n"


def postponed():
    return f"わかりました。{ASK_AGAIN}\n"


def is_asked(events, pr):
    """Whether the item has asked about the head of this PR since the PR was opened again last."""
    return any(_asks_about(e, pr.name, pr.number, pr.sha, pr.reopened) for e in events)


def read_answer(events, name, number, sha, reopened):
    """The Answer to the question about this commit since this reopening of the PR. The owner's newest comment since the
    question decides, so a later "wait" takes a yes back."""
    asked = [i for i, e in enumerate(events) if _ask(e)]
    if not asked or not _asks_about(events[asked[-1]], name, number, sha, reopened):
        return Answer(NOT_ASKED)
    question, answer = events[asked[-1]], Answer(NOTHING)
    target = _target(_ask(question).get("context") or "")
    for event in events[asked[-1] + 1:]:
        if event["kind"] != "commented":
            continue
        who, words = event["actor"]["kind"], (event["data"].get("text") or "").strip()
        if who == "bot" and words.startswith(NOT_MERGED):
            answer, target = Answer(REFUSED), _target(words) or target
        elif who == "owner":
            fits = words in OPTIONS and event["data"].get("answers", question["id"]) == question["id"]
            answer = Answer(words if fits else OTHER_WORDS, target)
    return answer


def _ask(event):
    """The questions of the event with their context, or None."""
    return (event.get("data") or {}).get("ask") if event["kind"] == "commented" and event["actor"]["kind"] == "bot" else None


def _asks_about(event, name, number, sha, reopened):
    ask = _ask(event)
    return (ask is not None and [q.get("prompt") for q in ask.get("questions") or []] == [prompt(number, sha)]
            and commit_line(name, sha, reopened) in (ask.get("context") or "").splitlines())


def _target(text):
    return next((line for line in text.splitlines() if line.startswith(TARGET)), "")
