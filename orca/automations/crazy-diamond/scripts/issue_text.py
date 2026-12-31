"""The Japanese text of the issue about one suggestion left on a merged PR, all kept in this file, and what may not be in it.

A worker writes the sections, and whoever can read the repository reads them. So forbidden looks for what must not get out
when the issue is recorded and again before it is opened. Python standard library only.
"""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

import crazy_diamond  # noqa: F401  (puts orca/lib on sys.path)
import issue_marks
from record_fields import TriageError, as_line, as_object, as_text, too_long

# The sections of a body, in their order, by the key that a worker gives
SECTIONS = {"problem": "問題", "place": "場所", "done": "直った状態", "fix": "直し方の案", "check": "確かめ方",
            "out_of_scope": "範囲の外"}
REQUIRED = ("title", "problem", "done")
MAX_BODY, AIM = 2000, 1000

_FENCE = re.compile(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})")
_SPAN = re.compile(r"(?<![\\`])(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_HEADING = re.compile(r" {0,3}#{1,2}(?:[ \t]|$)")
_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")

# \w would also take a Japanese character before a path for a part of its name.
_PERSONAL_PATH = re.compile(
    r"(?<![A-Za-z0-9_}.~>-])(?:/mnt|/var)?(?:/[a-z])?/(?:home|Users)/\w[\w.-]*"
    r"|(?i:\b[a-z]:[\\/]+users[\\/]+\w[\w.-]*)"
    r"|(?<![A-Za-z0-9_-])-(?:home|Users)-\w+-")
_TOKENS = tuple(re.compile(pattern) for pattern in (
    r"gh[pousr]_[A-Za-z0-9]{36}", r"github_pat_[A-Za-z0-9_]{22,}", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}",
    r"xox[abprs]-[A-Za-z0-9-]{10,}", r"(?:AKIA|ASIA)[0-9A-Z]{16}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"AIza[0-9A-Za-z_-]{35}", r"glpat-[A-Za-z0-9_-]{20,}", r"npm_[A-Za-z0-9]{36}", r"ntn_[A-Za-z0-9]{20,}",
    r"[sr]k_live_[A-Za-z0-9]{10,}", r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*",
    r"(?i:bearer)\s+(?=[^\s]*[0-9])([A-Za-z0-9._~+/=-]{16,})",
    # A placeholder ($X, <x>, {x}) and a call such as randomBytes(16) are no values.
    r"(?i:token|secret|password|passwd|api[_-]?key)[\"']?\s*[=:]\s*[\"']?"
    r"(?![$<{]|[A-Za-z_][\w.]*\()(?=[^\s\"'`]*[0-9])([^\s\"'`]{16,})"))
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s<>\"'`)\]]*")
_URL_WITHOUT_SCHEME = re.compile(
    r"(?<![A-Za-z0-9])(?i:www)\.[A-Za-z0-9][A-Za-z0-9.-]*|\]\(\s*<?//[^\s)>]*|^ {0,3}\[[^\]]+\]:\s*<?//\S*")


def subject(repo, number, fingerprint):
    """The name of one finding of a PR, in the mark of its issue and in issues.json."""
    return f"{repo}#{number}/{fingerprint}"


def mark(repo, number, fingerprint):
    """The hidden first line, which says which finding the issue is about."""
    return issue_marks.mark("crazy-diamond", "suggestion", subject(repo, number, fingerprint))


def compose(raw, where, report_url=None):
    """{"title", "body"} of the issue from the title and the sections a worker gives, or TriageError with all problems."""
    as_object(raw, where, REQUIRED, [key for key in SECTIONS if key not in REQUIRED])
    texts, problems = {}, []
    for key in ("title", *SECTIONS):
        if key not in raw:
            continue
        at, value = f"{where}.{key}", raw[key]
        try:
            value = value.replace("\0", "").replace("\r\n", "\n").replace("\r", "\n") if isinstance(value, str) else value
            texts[key] = (as_line if key == "title" else as_text)(value, at)
        except TriageError as e:
            problems.append(str(e))
            continue
        if key != "title":
            problems += [f"{at}: {problem}" for problem in _breaks_the_sections(texts[key])]
        problems += [f"{at}: {problem}" for problem in forbidden(texts[key], report_url)]
    problems.append(too_long(texts.get("title"), f"{where}.title", "problem"))
    body = "\n\n".join(f"## {heading}\n\n{_harmless(texts[key])}" for key, heading in SECTIONS.items() if key in texts)
    if len(body) > MAX_BODY:
        problems.append(f"{where}: the body has {len(body)} characters, and the limit is {MAX_BODY}; aim for {AIM}")
    if any(problems):
        raise TriageError("\n".join(filter(None, problems)))
    return {"title": texts["title"], "body": body}


def post_body(repo, number, fingerprint, body, report_url=None):
    """The whole body on GitHub. report_url is the page of the report in Notion, when there is one."""
    evidence = [f"- PR: [#{number}](https://github.com/{repo}/pull/{number})"]
    if report_url:
        evidence.append(f"- 検証レポート: [Notion]({report_url})")
    return "\n".join([mark(repo, number, fingerprint), "", body, "", "## 証跡", "", *evidence])


# ---------------------------------------------------------------- code and prose

def _lines(text):
    """([(line, whether it is in a fenced block of code)], the number of the line whose block never ends or None)."""
    lines, fence, opened = [], None, None
    for number, line in enumerate(text.split("\n"), 1):
        if fence:
            lines.append((line, True))
            if re.fullmatch(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line):
                fence = opened = None
            continue
        found = _FENCE.match(line)
        if found:
            fence, opened = found[1], number
        lines.append((line, bool(found)))
    return lines, opened


def _breaks_the_sections(text):
    lines, opened = _lines(text)
    problems = [f"line {opened}: the block of code that begins here does not end"] if opened else []
    before = ""
    for number, (line, is_code) in enumerate(lines, 1):
        if not is_code and (_HEADING.match(line) or (before.strip() and _UNDERLINE.fullmatch(line))):
            problems.append(f"line {number}: a heading of level 1 or 2 ({line.strip()[:20]!r}); the sections have those, so "
                            "use ### or lower, and an empty line before ---")
        before = "" if is_code else line
    return problems


def _harmless(text):
    """The text, where a zero-width space after "<" and "@" outside code keeps it from starting HTML and from calling
    anybody."""
    def prose(part):
        return re.sub(r"(<(?=[A-Za-z/!?])|@(?=\w))", "\\1\u200b", part)

    def in_line(line):
        done, at = "", 0
        for span in _SPAN.finditer(line):
            done, at = done + prose(line[at:span.start()]) + span[0], span.end()
        return done + prose(line[at:])

    return "\n".join(line if is_code else in_line(line) for line, is_code in _lines(text)[0])


# ---------------------------------------------------------------- what must not get out

def forbidden(text, report_url=None):
    """What in the text must not be in an issue, one problem per place. No problem repeats a token or the path of a URL."""
    return [f"line {number}: {problem}" for number, line in enumerate(text.split("\n"), 1)
            for problem in dict.fromkeys(_forbidden_in(line, report_url))]


def _forbidden_in(line, report_url):
    # As Markdown reads the target of a link: with the characters behind &#47; and \/
    read = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", html.unescape(line))
    for found in _PERSONAL_PATH.finditer(line):
        yield f"the folder of a person: {found[0]}; write the path from the root of the repository, or with <name>"
    for token in _TOKENS:
        for found in token.finditer(line):
            yield (f"what looks like a token or a password: {found[found.lastindex or 0][:4]}...; write a placeholder such as "
                   "<token>")
    rest = read
    for found in dict.fromkeys(_URL.findall(read)):
        rest = rest.replace(found, " ")
        if not _is_allowed(found, report_url):
            yield (f"a URL that is not on github.com: {_origin(found)}; only links to github.com may be in an issue, so say "
                   "in words what is there")
    for found in _URL_WITHOUT_SCHEME.finditer(rest):
        yield f"a URL without https://: {found[0][:40]!r}; only links to github.com may be in an issue"


def _is_allowed(url, report_url):
    if report_url and url == report_url:
        return True
    try:
        parts = urlsplit(url)
        return parts.scheme.lower() in ("http", "https") and parts.hostname == "github.com" and "@" not in parts.netloc
    except ValueError:
        return False


def _origin(url):
    """The URL without its path and without a name and password."""
    scheme, _, rest = url.partition("://")
    return f"{scheme}://{re.split(r'[/?#]', rest)[0].rpartition('@')[2]}"
