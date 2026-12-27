"""Makes GitHub match the records of replies.json for one PR: posts, drafts, reactions, and what to do about the owner's
own pending review. Only replies.py calls it, under replies.lock. Python standard library only.
"""
from __future__ import annotations

import dataclasses

import follow_up_item
import reply_github
import reply_ledger
import reply_permission
import state_files
from github import GhError
from reply_ledger import (
    ANSWER_POST, DRAFT, DROPPED, LEAVING, NONE, POST, REACT, SENT, TEXT, THREAD_TYPE, body, goal, has_marker,
    is_final, matches, same_text,
)


class Settler:
    """Makes GitHub match the records of one PR. It saves the ledger after each write and reads the state again after
    each group of them, so that it may be killed anywhere and run again."""

    def __init__(self, state, ledger, repo, number, closed_ok=False, held=()):
        """held has the ids of comments whose replies stay as they are in this run."""
        self.state, self.ledger, self.repo, self.number, self.closed_ok = state, ledger, repo, number, closed_ok
        self.pr = ledger["prs"][f"{repo}#{number}"]
        self.todo = [r for r in self.pr["comments"].values()
                     if not is_final(r) and (not matches(r) or (r["written"] or {}).get("as") == DRAFT
                                             or reply_ledger.to_prove(r))
                     and r["comment"]["id"] not in held]
        self.view = None
        self.edited = set()  # comment ids whose draft the owner changed

    def save(self):
        state_files.write_json(self.state.replies, self.ledger)

    def run(self):
        for record in self.todo:
            record["why"] = None
        try:
            if self.todo:
                self.settle()
        except GhError as e:
            for record in self.todo:
                if not matches(record):
                    record["why"] = f"GitHub: {e.message}"
        for record in self.todo:
            refused = [f["proof"]["refused"]["why"] for f in reply_ledger.to_prove(record)
                       if "proof" in f and f["proof"]["refused"]]
            if refused and not is_final(record):
                record["why"] = record["why"] or f"not posted, because {'; '.join(refused)}"
        self.save()

    def settle(self):
        self.look()
        if self.view.state != "OPEN" and not self.closed_ok:
            for record in self.todo:
                if not matches(record):
                    record["why"] = f"the PR is {self.view.state.lower()}, so nothing was written without the owner's word"
            return
        blocked = self.make_room([r for r in self.todo if in_thread(r) and self.to_post(r)])
        threads = [r for r in self.todo if in_thread(r) and self.to_post(r)]  # as they are after another look
        if not blocked and threads:
            for record in threads:
                self.attempt(record, self.post_in_thread)
            self.look()
            blocked = self.blocker([]) and "a pending review was started while the replies were being posted"
        for record in self.todo:
            if is_final(record) or (record["written"] or {}).get("as") == SENT:
                continue
            wanted = goal(record)
            if wanted == POST and in_thread(record) and blocked:
                self.attempt(record, self.draft)
                record["why"] = record["why"] or f"not posted, because {blocked}"
            elif wanted == DRAFT and in_thread(record):
                self.attempt(record, self.draft)
            elif wanted == DRAFT:
                self.wrote(record, TEXT)
            elif wanted in (REACT, NONE) and (record["written"] or {}).get("as") != DRAFT:
                self.attempt(record, self.react if wanted == REACT else lambda r: self.wrote(r, NONE))
            elif wanted == POST and not in_thread(record):
                self.attempt(record, self.post_conversation)

    @staticmethod
    def to_post(record):
        return goal(record) == POST and not is_final(record) and (record["written"] or {}).get("as") != SENT

    def attempt(self, record, write):
        try:
            write(record)
        except GhError as e:
            record["why"] = f"GitHub: {e.message}"
            self.save()

    def wrote(self, record, how, **facts):
        record["written"] = {"as": how, "at": state_files.now_iso(), **facts}
        self.save()

    # What is there

    def look(self):
        """Reads GitHub, checks each permission again, and corrects each record's `written`."""
        self.view = reply_github.look(self.repo, self.number, [r["comment"]["thread"] for r in self.todo if in_thread(r)])
        self.pr["url"] = self.view.url
        posted = list(self.view.posted)
        if any(not in_thread(r) and (goal(r) == POST or reply_ledger.to_prove(r)) and not is_final(r) for r in self.todo):
            posted += reply_github.conversation(self.repo, self.number, self.view.viewer)
        self.edited = set()
        for record in self.todo:
            self.reconcile(record, posted)  # by the proof of the last run: whether a draft that is gone was to be posted
        self.prove()
        self.save()
        if self.sweep():
            self.prove()
            self.save()

    def prove(self):
        """Checks the permission of each finding that may be posted by it, against GitHub and Orca as they are now. A reply
        that GitHub took keeps the proof it was posted with. Once the owner was asked about a finding, no permission in another
        comment of its thread posts anything, because it may be about the same thing. In the same comment that holds until
        their answer is recorded, because it may be about all of it."""
        asked = [r["comment"] for r in self.pr["comments"].values()
                 if in_thread(r) and any(map(reply_ledger.with_owner, r["findings"]))]
        records = [r for r in self.todo if reply_ledger.to_prove(r) and not is_final(r)
                   and (r["written"] or {}).get("as") != SENT]
        for record in records:
            here = record["comment"]
            if any(c["thread"] == here["thread"] and c["id"] != here["id"] for c in asked) or any(
                    f.get("asked") and not f.get("owner") for f in record["findings"]):
                for finding in reply_ledger.to_prove(record):
                    finding["asked"] = True
        if not records:
            return
        places = reply_github.read_places({r["comment"]["id"]: r["comment"]["thread"] for r in records})
        for record in records:
            place = places[record["comment"]["id"]]
            for finding in reply_ledger.to_prove(record):
                said = reply_permission.quoted_in(finding, place)
                finding["proof"] = {
                    "at": state_files.now_iso(), "quote_url": said.url if said else None,
                    "refused": reply_permission.refusal(finding, place, lambda item: follow_up_item.read_open_item(
                        item, self.repo, self.number, [record["comment"]["url"]]))}

    def reconcile(self, record, posted):
        cid, text, written = record["comment"]["id"], body(record), record["written"] or {}
        draft = self.draft_of(cid)
        there = next((n for n in posted if has_marker(n.body, cid)), None)
        if there:
            record["written"] = {"as": POST, "at": state_files.now_iso(), "id": there.id, "url": there.url}
            record["why"] = None if same_text(there.body, text) else "GitHub has this reply with another text"
        elif draft:
            ours = [t for t in (text, written.get("text"), record.pop("sending", None)) if t and same_text(t, draft.body)]
            if not ours:
                self.edited.add(cid)
                record["why"] = "the owner edited the draft on GitHub, so it stays as they wrote it"
            record["written"] = {"as": DRAFT, "at": written.get("at") or state_files.now_iso(), "id": draft.id,
                                 "url": draft.url, "text": ours[0] if ours else written.get("text") or text,
                                 "review": self.view.pending.id}
        elif written.get("as") == DRAFT and self.view.pending and not self.view.pending.complete:
            record["why"] = "the pending review has more comments than can be read, so its draft was not found"
        elif written.get("as") == DRAFT:
            picked = any(reply_ledger.decision(f) == ANSWER_POST for f in record["findings"])
            rejected = goal(record) != POST or (reply_ledger.to_prove(record) and not picked)
            if rejected:
                for finding in record["findings"]:
                    finding["asked"] = True  # they saw the reply and took it away
            if rejected and same_text(written["text"], text):
                record["written"] = {"as": DROPPED, "at": state_files.now_iso()}
                record["why"] = "the draft was deleted on GitHub, so it was not written again"
            else:
                record["written"] = None  # it is to be posted, or that text is out of date
        elif written.get("as") == SENT:
            record["why"] = "GitHub took this reply and did not show it when it was read back"

    def draft_of(self, cid):
        return next((d for d in (self.view.pending.drafts if self.view.pending else ()) if has_marker(d.body, cid)), None)

    def sweep(self):
        """Deletes the pending review that deleting our own drafts left empty: it would swallow the next reply. Returns
        whether it did."""
        pending = self.view.pending
        if not (pending and pending.complete and not pending.drafts and not pending.body.strip()
                and any((r["written"] or {}).get("as") == LEAVING and r["written"]["review"] == pending.id
                        for r in self.todo)):
            return False
        reply_github.delete_review(pending.id)
        self.view = reply_github.look(self.repo, self.number, [r["comment"]["thread"] for r in self.todo if in_thread(r)])
        return True

    def blocker(self, leaving):
        """Why no reply can be posted in a thread when the drafts of these records are gone, or None."""
        pending = self.view.pending
        if pending is None:
            return None
        if pending.body.strip() or not pending.complete or not pending.drafts:
            return "the owner has a pending review of their own"
        gone = {r["comment"]["id"] for r in leaving} - self.edited
        rest = [d for d in pending.drafts if not any(has_marker(d.body, cid) for cid in gone)]
        if not rest:
            return None
        known = {cid for cid in self.pr["comments"] if cid not in self.edited}
        if all(any(has_marker(d.body, cid) for cid in known) for d in rest):
            return "another drafted reply in the same pending review still has to stay a draft"
        return "the owner's pending review has comments they wrote or edited"

    # Writes

    def make_room(self, threads):
        """Deletes our drafts that must go. Returns why the replies cannot be posted now, or None."""
        unwanted = [r for r in self.todo if in_thread(r) and goal(r) in (REACT, NONE)]
        blocked = self.blocker([*threads, *unwanted])
        leaving = [r for r in (unwanted if blocked else [*unwanted, *threads])
                   if self.draft_of(r["comment"]["id"]) and r["comment"]["id"] not in self.edited]
        if not leaving:
            return blocked
        for record in leaving:
            record["written"] = {**record["written"], "as": LEAVING}
        self.save()  # before the first delete, so that the text and the reason a draft is gone survive a crash
        for record in leaving:
            self.attempt(record, lambda r: reply_github.delete_draft(r["written"]["id"]))
        self.look()
        return self.blocker([])

    def post_in_thread(self, record):
        note = reply_github.post_in_thread(self.repo, self.number, record["comment"]["root"], body(record))
        self.wrote(record, SENT, id=note.id, url=note.url)

    def post_conversation(self, record):
        note = reply_github.post_conversation(self.repo, self.number, body(record))
        self.wrote(record, POST, id=note.id, url=note.url)

    def react(self, record):
        reply_github.react(record["comment"]["id"])
        self.wrote(record, REACT)

    def draft(self, record):
        cid, text = record["comment"]["id"], body(record)
        there = self.draft_of(cid)
        if cid in self.edited or self.view.state != "OPEN":
            return
        if there is None:
            if self.view.pending and not self.view.pending.complete:
                record["why"] = record["why"] or "the pending review has more comments than can be read"
                return
            if self.view.pending is None:
                self.view = dataclasses.replace(self.view, pending=reply_github.start_review(self.view.pr_id))
            self.sending(record, text)
            there = reply_github.add_draft(self.view.pending.id, record["comment"]["thread"], text)
        elif not same_text(there.body, text):
            self.sending(record, text)
            reply_github.update_draft(there.id, text)
        record.pop("sending", None)
        self.wrote(record, DRAFT, id=there.id, url=there.url, text=text, review=self.view.pending.id)

    def sending(self, record, text):
        """Saves the text first: when the answer is lost, the draft on GitHub is still known as ours."""
        record["sending"] = text
        self.save()


def in_thread(record):
    return record["comment"]["type"] == THREAD_TYPE
