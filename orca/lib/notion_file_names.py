"""File names in a text for Notion, which takes text.py for a web address, because .py is also a country's domain, and
links it to a site that has nothing to do with the file. Notion links nothing in code. Python standard library only.
"""
from __future__ import annotations

import re

_QUOTE_RE = re.compile(r"((?:\s*>)*) ?(.*)")
_FENCE_RE = re.compile(r"\s*(?:(?:[-+*]|\d+[.)])\s+)*(`{3,}(?!.*`)|~{3,})(.*)")

_CODE = r"(?<!`)(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`)"
_LINK = r"\[(?:\\.|`[^`]*`|[^\[\]\\`])*\]\((?:[^()\s]|\([^()\s]*\))*\)"
# The limit keeps a long text without a space from taking minutes.
_URL = r"(?:[a-z][a-z0-9+.-]{0,30}://|www\.)(?:(?![<>`])[\w!-~])+"
# A dot between a word and at least two letters, as in a web address, so that no list of extensions is needed.
_PATH, _END = r"[a-z0-9_./\\@+-]*", r"(?![a-z0-9`]|://)"
_NAME = (rf"(?<![a-z0-9_./\\@+`-]){_PATH}(?<=\w)\.[a-z]{{2,}}{_END}"
         rf"(?:{_PATH}[a-z0-9/]{_END})?(?::\d+(?:[:-]\d+)*{_END})?")
_PART_RE = re.compile(
    rf"{_CODE}|{_LINK}|{_URL}|(?P<before>(?<=\w)\*\*)?(?P<name>{_NAME})(?P<after>\*\*(?=\w))?|\*\*", re.I)
_ESCAPE_RE = re.compile(r"\\([_./\\@+-])")


def file_names_as_code(markdown):
    """The Markdown with each file name outside code, links, and URLs as code. A name like example.com looks the same, so it
    becomes code too. A line with a backtick that has no partner stays as it is."""
    lines, fence, depth, may_be_code = [], None, 0, True
    for line in markdown.split("\n"):
        quote, text = _QUOTE_RE.match(line).groups()
        mark = _FENCE_RE.match(text)
        if fence and quote.count(">") < depth:
            fence = None  # The end of a quote ends its code block.
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
        elif mark:
            fence, depth = mark[1], quote.count(">")
        else:
            indented = may_be_code and text.startswith("    ")
            may_be_code = indented or not text.strip()
            line = line if indented else _in_line(line)
        lines.append(line)
    return "\n".join(lines)


def _in_line(line):
    if "`" in _PART_RE.sub("", line):
        return line  # A backtick without its partner would pair with a new one.
    bold = False

    def as_code(part):
        nonlocal bold
        if not part["name"]:
            bold ^= part[0] == "**"
            return part[0]
        name = _ESCAPE_RE.sub(r"\1", part["name"])
        before, after = part["before"] or "", part["after"] or ""
        # After a letter, "**" opens no bold text that starts with code, and before one it closes none that ends with code.
        if before:
            bold = not bold
            before = " **" if bold else "**"
        if after:
            bold = not bold
            after = "**" if bold else "** "
        return f"{before}`{name}`{after}"

    return _PART_RE.sub(as_code, line)
