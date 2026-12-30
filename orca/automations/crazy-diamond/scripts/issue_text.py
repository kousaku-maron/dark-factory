"""The Japanese text of the issue about the suggestions left on a merged PR, all kept in this file.

GitHub shows an issue to everyone who can read the repository. So in a public one it holds counts and links, and never the
text of a finding. Python standard library only.
"""
from __future__ import annotations

import re

import issue_marks
from verification_artifacts import finding_label

MAX_BODY = 60_000  # bytes. GitHub takes 65,536 characters


def mark(repo, number):
    """The hidden first line, which says whose issue this is."""
    return issue_marks.mark("crazy-diamond", "suggestions", f"{repo}#{number}")


def is_marked(body, repo, number):
    return (body or "").startswith(mark(repo, number))


def title(number, count):
    return f"#{number} に残った提案 {count} 件"


def body(repo, number, found, head_sha, sha, report_url, *, private):
    """found are the EarlierFindings that are left, as the verification of commit sha has them, and head_sha is the commit
    that was merged."""
    pr_url = f"https://github.com/{repo}/pull/{number}"
    lines = [mark(repo, number), f"[#{number}]({pr_url}) には、直していない提案が {len(found)} 件残っています。"]
    if report_url:
        lines += ["", f"[レポート]({report_url})"]
    short = "\n".join([*lines, "", "指摘の中身は、ここには書いていません。"])
    if not private:
        return short
    if sha != head_sha:
        lines += ["", f"マージされた `{head_sha[:12]}` は検証していません。`{sha[:12]}` を検証したときの指摘です。"]
    for e in found:
        label = finding_label(e.finding)
        place = " ".join(label["file"].replace("`", "'").split()) + (f":{label['line']}" if label["line"] else "")
        lines += ["", f"### 指摘 {e.number}", "", f"- 場所: `{place}`", f"- 要約: {_plain(label['summary'])}"]
        path = e.finding.get("failure_path")
        if isinstance(path, str) and path.strip():
            lines.append(f"- 失敗の道筋: {_plain(path)}")
    full = "\n".join(lines).replace("\0", "")  # no argument of gh can hold one
    return full if len(full.encode()) <= MAX_BODY else short


def _plain(text):
    """The text in one line. A zero-width space after "<" and "@" keeps it from starting HTML and from calling anybody."""
    return re.sub(r"(<(?=[A-Za-z/!?])|@(?=\w))", "\\1\u200b", " ".join(text.split()))
