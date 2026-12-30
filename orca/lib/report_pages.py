"""The reports of the bots as pages of one Notion data source, whose columns report_page_text names.

    with AppServer(client_name="my-automation") as server:
        page_id = ReportPages(server, "Work", data_source_id).put(report)

Python standard library only.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re

from notion_codex import (
    CREATE_PAGES,
    FETCH,
    QUERY,
    UPDATE_PAGE,
    Failure,
    NotionSession,
    Refused,
    content_refusal,
    normalize_id,
    property_values,
)
from notion_file_names import file_names_as_code
from report_page_text import BLOCKING, COMMIT, KIND, PR_URL, REPOSITORY, RESULT, TITLE

ALLOWED_TOOLS = frozenset({FETCH, QUERY, CREATE_PAGES, UPDATE_PAGE})
_SUMMARY_RE = re.compile(r"<summary>(.*?)</summary>")
# A "<" that starts a tag, for Notion also one with a space before the name of an object. <https://...> is a link.
_TAG_RE = re.compile(r"<(?=[A-Za-z/!?]|\s+(?:page|database|data-source)\b)(?!https?://[^\s<>]*>)", re.I)


@dataclasses.dataclass(frozen=True)
class Report:
    """One report. It has one page for each PR, commit, and kind."""
    repo: str
    number: int
    sha: str
    kind: str  # of report_page_text
    title: str
    result: str  # of report_page_text
    blocking: int
    markdown: str  # of verification_text

    @property
    def pr_url(self):
        return f"https://github.com/{self.repo}/pull/{self.number}"

    def properties(self):
        return {TITLE: file_names_as_code(_without_tags(self.title)), REPOSITORY: self.repo, PR_URL: self.pr_url,
                COMMIT: self.sha.lower(), KIND: self.kind, RESULT: self.result, BLOCKING: self.blocking}

    def content(self):
        return notion_markdown(self.markdown)

    def digest(self):
        """Changes when anything on the page would."""
        page = json.dumps([self.properties(), self.content()], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(page.encode()).hexdigest()


def notion_markdown(markdown):
    """A report of verification_text without HTML: a fold becomes its bold title and its body, and a line break in a table
    cell a space. Notion has two versions of its Markdown, and the newer one shows a <details> as text. A tag or an image in the
    text of a finding shows as it is, so that nothing is loaded from elsewhere. A file name is code."""
    text = _SUMMARY_RE.sub(r"**\1**", markdown).replace("<details>\n", "").replace("\n</details>\n", "")
    return file_names_as_code(_without_tags(text.replace("<br>", " ")).replace("![", "!\u200b["))


def _without_tags(text):
    """The text with a zero-width space in each tag, as verification_text has it for most of them."""
    return _TAG_RE.sub("<\u200b", text)


class ReportPages(NotionSession):
    def __init__(self, server, link_name, data_source_id):
        super().__init__(server, link_name, data_source_id, ALLOWED_TOOLS)

    def put(self, report, new_page=None):
        """Writes the page of the report, and returns its id. It looks for the page first, so a write whose answer was
        lost is found again and makes no second page, once Notion lists the page: report_queue.ready waits for that. When
        Notion lists none, it writes to new_page, the id of a page that may be too new for the list, or makes one. Raises
        Failure("unknown") when Notion does not say that the page is written, or whether there is one, and Refused before
        anything is sent when the text would move a page of Notion."""
        properties, content = report.properties(), report.content()
        refusal = content_refusal(content)
        if refusal:
            raise Refused(refusal)
        page_id = self._find(report) or new_page
        if page_id is None:
            return self._create(properties, content)
        self._write(UPDATE_PAGE, {"page_id": page_id, "command": "update_properties", "properties": properties})
        self._write(UPDATE_PAGE, {"page_id": page_id, "command": "replace_content", "new_str": content})
        return page_id

    def _find(self, report):
        """The id of the report's page, or None when Notion has none. When there are several, always the same one."""
        rows = self.query_rows({
            "mode": "rows",
            "data_source_url": f"collection://{self.data_source_id}",
            "filter": {"type": "group", "operator": "and", "filters": [
                _is(PR_URL, "url", report.pr_url), _is(COMMIT, "text", report.sha.lower())]},
            # Compared here, because a filter would have to know whether the column is a select or a text.
            "filter_properties": [KIND]})
        kinds = {normalize_id(row["url"]): property_values(row.get(KIND)) for row in rows}
        if None in kinds:
            raise _unknown(QUERY, "has a page without an id")
        found = [page_id for page_id, kind in kinds.items() if kind == [report.kind]]
        without = [page_id for page_id, kind in kinds.items() if not kind]
        if without and not found:
            raise Failure("unknown", f"page {without[0]} of {report.pr_url} has no {KIND}, so it may be the page of this report")
        return min(found, default=None)

    def query_answer(self, data):
        """An answer without a list of rows does not say that there is no page."""
        answer = _answer(QUERY, self.call(QUERY, {"data": data}))
        if not isinstance(answer.get("results"), list):
            raise _unknown(QUERY, "lists no pages")
        return answer

    def _create(self, properties, content):
        answer = self._write(CREATE_PAGES, {
            "parent": {"type": "data_source_id", "data_source_id": self.data_source_id},
            "pages": [{"properties": properties, "content": content}]})
        pages = answer.get("pages")
        page_id = normalize_id(pages[0].get("id")) if isinstance(pages, list) and pages and isinstance(pages[0], dict) else None
        if not page_id:
            raise _unknown(CREATE_PAGES, "names no page")
        return page_id

    def _write(self, tool, args):
        """The answer of a write that Notion has carried out when it answers."""
        return _answer(tool, self.call(tool, dict(args, allow_async=False)))


def _answer(tool, text):
    """The JSON object that a tool answered when it was done."""
    try:
        answer = json.loads(text)
    except ValueError:
        raise _unknown(tool, "is no JSON") from None
    if not isinstance(answer, dict):
        raise _unknown(tool, "is no JSON object")
    if answer.get("async_task"):
        raise _unknown(tool, "is a task that still runs")
    return answer


def _is(column, kind, value):
    return {"type": "property", "property": column, "propertyType": kind, "operator": "string_is",
            "value": {"type": "exact", "value": value}}


def _unknown(tool, what):
    return Failure("unknown", f"the answer of {tool} {what}, so it is unknown whether Notion has the page; a later run looks")
