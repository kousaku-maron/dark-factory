"""Reads what turns.decide needs to know, and puts it into the shape of turns.Facts. Python standard library only."""
from __future__ import annotations

import datetime
import json
import os

import artifact_store
import github
import model
import state_files
import turns

# written_at is from the last precheck of crazy-diamond that read GitHub. It runs every minute by default, and a run of its
# agent keeps it away for 75 minutes at most: 15 until the run starts, and 60 from then on.
STALE_AFTER = datetime.timedelta(minutes=90)


def _parse_outlook(text, now):
    """What read_outlook returns for the text of outlook.json. Raises ValueError saying what is wrong with it."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError(f"it is not JSON: {e}") from None

    def refuse_unless(ok, what):
        if not ok:
            raise ValueError(f"it has another shape: {what}")

    def time(value):
        """The value as a time with a zone, or None."""
        try:
            parsed = datetime.datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
        return parsed if parsed.tzinfo else None

    refuse_unless(isinstance(data, dict), "it is no object")
    written_at, prs, decided = (data.get(name) for name in ("written_at", "prs", "decided"))
    refuse_unless(time(written_at), "written_at is no time with a zone")
    refuse_unless(isinstance(prs, dict) and all(
        isinstance(pr, dict) and isinstance(pr.get("head_sha"), str) and isinstance(pr.get("ci"), bool)
        and "work" in pr and isinstance(pr["work"], (str, type(None)))
        and ("work_from" not in pr or time(pr["work_from"])) for pr in prs.values()),
        "prs needs a head_sha, a work, and a ci for each PR, and a time in each work_from")
    refuse_unless(isinstance(decided, dict) and all(
        isinstance(found, dict) and all(isinstance(severity, (str, type(None))) for severity in found.values())
        for found in decided.values()), "decided needs a severity for each finding")
    if abs(now - time(written_at)) > STALE_AFTER:
        raise ValueError(f"the last crazy-diamond precheck that wrote it is from {time(written_at).isoformat()}, "
                         f"over {STALE_AFTER.seconds // 60} minutes away from now")
    return {"state": "read", "written_at": written_at, "prs": {
        key: {"head_sha": pr["head_sha"], "work": pr["work"] or None, "work_from": pr.get("work_from"), "ci": pr["ci"]}
        for key, pr in prs.items()}}, decided


def read_outlook(path, now) -> tuple[turns.Outlook | turns.UnreadableOutlook | None, dict | None]:
    """(the outlook of the facts, {PR key: {fingerprint: severity}} of the findings somebody declined or asked the
    owner about). The second is None when nobody can say. path is None when no crazy-diamond works on these PRs."""
    if path is None:
        return None, {}
    try:
        with open(path, encoding="utf-8") as f:
            return _parse_outlook(f.read(), now)
    except FileNotFoundError:
        why = "it is missing"
    except OSError as e:
        why = f"it cannot be opened: {e.strerror}"
    except ValueError as e:
        why = str(e)
    return {"state": "unreadable", "why": why, "since": now.isoformat(), "reported": False}, None


def _pull_request(cfg, pr, worker) -> turns.PullRequest:
    if worker and worker["state"] == state_files.RUNNING:
        scope = None
    elif model.is_excluded(cfg, pr):
        scope = "excluded"
    elif model.matches_path_globs(cfg, pr.files):
        scope = "wanted"
    else:
        scope = "unknown" if pr.files_total > len(pr.files) else "unwanted"
    return {"key": pr.key, "repo": pr.repo, "number": pr.number, "head_sha": pr.head_sha,
            "head_ref": None if pr.is_fork else pr.head_ref, "base_ref": pr.base_ref, "ci": pr.ci, "scope": scope}


def gather(cfg, prs, *, complete, seen, heads, workers, outlook, now, compare) -> turns.Facts:
    """The facts before the first answer. prs is {key: model.PR}, and seen, heads, and workers are what the state
    files say about each PR. compare: whether this run may carry PRs over."""
    return {
        "now": now.isoformat(),
        "settings": {"require_ci_green": cfg.require_ci_green, "max_parallel_workers": cfg.max_parallel_workers},
        "comparing": "open" if compare else "off",
        "prs": [_pull_request(cfg, pr, workers.get(key)) for key, pr in prs.items()],
        "complete": complete,
        "seen": seen,
        "heads": {key: {**{name: heads[key][name] for name in ("head_sha", "seen_at", "moves", "needs_worker")},
                        "maybe_decided": heads[key].get("maybe_decided")} for key in prs if heads.get(key)},
        "workers": {key: {"state": "running"} if record["state"] == state_files.RUNNING else
                    {name: record[name] for name in ("state", "failures", "failed_at")} for key, record in workers.items()},
        "outlook": outlook,
        "looked": None,
        "compared": [],
        "memory": None,
    }


def look(cfg, prs, wanted: turns.Look) -> turns.Looked:
    artifacts, files = {}, {}
    for key, pr, all_files in ((at["key"], prs[at["key"]], at["files"]) for at in wanted["artifacts"]):
        artifacts[key] = os.path.lexists(_artifact_path(cfg, pr))
        if all_files and not artifacts[key]:
            files[key] = model.matches_path_globs(cfg, github.fetch_pr_files(pr.repo, pr.number))
    return {"artifacts": artifacts, "files": files,
            "findings_saved_at": {key: _findings_saved_at(cfg, prs[key]) for key in wanted["findings_saved_at"]}}


def _artifact_path(cfg, pr):
    return artifact_store.artifact_path(cfg.artifacts_dir, pr.repo, pr.number, pr.head_sha)


def _findings_saved_at(cfg, pr):
    """When the artifact of the PR's head was saved, or None when there is none or it has no finding."""
    path = _artifact_path(cfg, pr)
    try:
        # ctime is set by the rename that made the file visible, and mtime by the last write before it.
        saved_at = datetime.datetime.fromtimestamp(os.stat(path).st_ctime, datetime.timezone.utc)
        artifact = state_files.read_json(path)
    except (OSError, ValueError):
        return None
    return saved_at.isoformat() if isinstance(artifact, dict) and artifact.get("findings") else None
