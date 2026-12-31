"""A Notion ticket as aerosmith reads it: its properties, its edit time, the fingerprint of its body, and whether the
config picks it. No I/O. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import datetime
import hashlib
import re

import aerosmith  # noqa: F401  (puts orca/lib on sys.path)
from notion_codex import normalize_id, normalize_user, property_values


@dataclasses.dataclass(frozen=True)
class Ticket:
    id: str
    url: str
    title: str
    status: str
    assignees: tuple
    properties: dict = dataclasses.field(default_factory=dict)  # the include/exclude properties only
    edited_at: str = ""  # the last_edited_time column, normalized by edit_time; "" when unread
    urls: tuple = ()     # the values of the url_properties

    def to_dict(self):
        return {"id": self.id, "url": self.url, "title": self.title, "status": self.status,
                "assignees": list(self.assignees), "properties": self.properties,
                "edited_at": self.edited_at, "urls": list(self.urls)}

    @classmethod
    def from_dict(cls, d):
        return cls(id=normalize_id(d["id"]), url=d.get("url", ""), title=d.get("title", ""),
                   status=d.get("status", ""),
                   assignees=tuple(sorted(normalize_user(a) for a in d.get("assignees", []))),
                   properties={k: property_values(v) for k, v in (d.get("properties") or {}).items()},
                   edited_at=edit_time(d.get("edited_at")),
                   urls=tuple(u for v in (d.get("urls") or []) for u in property_values(v)))


def edit_time(value):
    """A Notion edit time as UTC ISO 8601 with milliseconds, so that two readings of one edit compare equal
    whichever tool gave them; "" when empty or unreadable."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        t = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    t = t.astimezone(datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def own_sections_removed(body, headings):
    """The body without the sections aerosmith appended: each `## <heading>` line it wrote and what follows,
    up to the next heading of level 1 or 2."""
    own = {" ".join(h.split()) for h in headings}
    out, skipping = [], False
    for line in (body or "").splitlines():
        m = re.match(r"^(#{1,2})\s+(.*)$", line.strip())
        if m:
            skipping = len(m.group(1)) == 2 and " ".join(m.group(2).split()) in own
        if not skipping:
            out.append(line)
    return "\n".join(out)


def fingerprint(body, headings, urls):
    """What a change to a ticket is judged by: its body without aerosmith's own sections, and its URL properties.
    A status or assignee edit leaves it as it was."""
    text = "\n".join(line.rstrip() for line in own_sections_removed(body, headings).strip().splitlines())
    return hashlib.sha256((text + "\n--\n" + "\n".join(sorted(urls))).encode("utf-8")).hexdigest()


def filter_properties(cfg):
    """The property names the include/exclude filters read."""
    return sorted(set(cfg.include) | set(cfg.exclude))


def is_wanted(cfg, ticket):
    """Assigned to the configured assignee, if there is one, not in an excluded status, and passing include/exclude."""
    assignee = cfg.assignee_user_id.replace("-", "")
    if assignee and assignee not in {a.replace("-", "") for a in ticket.assignees}:
        return False
    if ticket.status in cfg.exclude_statuses:
        return False

    def hit(name, listed):
        values = ticket.properties.get(name, [])
        return any(v in listed for v in values) or (not values and "" in listed)

    return (all(hit(name, listed) for name, listed in cfg.include.items())
            and not any(hit(name, listed) for name, listed in cfg.exclude.items()))
