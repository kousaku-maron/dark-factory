"""What a precheck run reads through, gh and the tracker adapter, with their counts, and the Stop that ends the run
when a read or a write fails. Python standard library only.
"""
import re

import harvest
import model

STOP_CODES = {"config": 10, "auth": 11, "api": 12, "account": 13, "schema": 14, "adapter": 15, "internal": 16}
ADAPTER_STOPS = ("account", "schema", "config", "auth", "api")  # an adapter's error kinds that stop a run as themselves


class Stop(Exception):
    def __init__(self, kind, message, adapter_kind=""):
        super().__init__(message)
        self.kind = kind
        self.code = STOP_CODES[kind]
        self.message = message
        self.adapter_kind = adapter_kind  # the error kind the tracker adapter gave, when it failed


class Reader:
    """GitHub and tracker reads for one run, with their counts."""

    def __init__(self, home, cfg):
        self.home, self.cfg = home, cfg
        self.github_calls = self.github_points = self.tracker_calls = 0
        self.notes = []  # what the owner should know about this run: printed, and kept in last-run.json
        self.id_pattern = re.compile(r"(?!)")  # the tracker's ticket URL regex, from `schema`

    def note(self, text):
        print(f"note: {text}")
        self.notes.append(text)

    def graphql(self, query, variables=None, repo_aliases=None, missing_ok=False):
        self.github_calls += 1
        try:
            data = harvest.graphql(query, variables, repo_aliases, missing_ok)
        except harvest.GhError as e:
            raise Stop(e.kind, e.message) from None
        self.github_points += (data.get("rateLimit") or {}).get("cost") or 0
        return data

    def adapter(self, op, payload=None):
        self.tracker_calls += 1
        try:
            return harvest.run_adapter(self.home, self.cfg, op, payload)
        except harvest.AdapterError as e:
            kind = e.kind if e.kind in ADAPTER_STOPS else "adapter"
            raise Stop(kind, f"{op}: {e.message}", e.kind) from None

    def ticket_ids(self, body):
        return [harvest.normalize_ticket_id(m.group("id")) for m in self.id_pattern.finditer(body or "")]

    def item(self, node, in_scope):
        return model.parse_item(node, self.ticket_ids(node.get("body")), in_scope, self.cfg.issue_tickets)
