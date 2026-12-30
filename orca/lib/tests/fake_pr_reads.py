"""What the fake gh of an Automation answers when one pull request, or the statuses of one commit, are read over REST:

  - `gh api /repos/<owner>/<repo>/pulls/<number>`
  - `gh api /repos/<owner>/<repo>/commits/<sha>/status?per_page=100`

They come from the search nodes in "prs" of the fixture, which are open, and in "closed", which no search finds.
"""
import json
import re
import sys


def nodes(fx):
    return [*fx["prs"], *fx.get("closed", [])]


def answer(fx, argv):
    """The exit code, or None when it is another call."""
    pull = re.fullmatch(r"/repos/([^/]+/[^/]+)/pulls/(\d+)", argv[-1])
    status = re.fullmatch(r"/repos/([^/]+/[^/]+)/commits/(\w+)/status\?per_page=100", argv[-1])
    if len(argv) != 2 or not (pull or status):
        return None
    repo, wanted = (pull or status).groups()
    found = [n for n in nodes(fx) if n["repository"]["nameWithOwner"] == repo
             and (str(n["number"]) if pull else n["headRefOid"].lower()) == wanted]
    if not found:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        return 1
    if pull:
        print(json.dumps({"state": "closed" if found[0] in fx.get("closed", []) else "open"}))
        return 0
    contexts = (found[0]["commits"]["nodes"][-1]["commit"]["statusCheckRollup"] or {"contexts": {"nodes": []}})["contexts"]
    print(json.dumps({"statuses": [
        {"context": c["context"], "state": c["state"].lower(), "description": c.get("description"), "target_url": c["targetUrl"]}
        for c in contexts["nodes"] if c["__typename"] == "StatusContext"]}))
    return 0
