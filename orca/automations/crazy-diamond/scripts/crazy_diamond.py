"""The config of crazy-diamond, <home>/config/automations/crazy-diamond.yaml, and the worker model it leads to.

Every script takes --home DIR (the bot home, default: the current directory). Importing this module puts orca/lib on
sys.path. Python standard library only.
"""
from __future__ import annotations

import dataclasses
import os
import re
import sys

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "..", "..", "lib")))
from commit_status import parse_name  # noqa: E402
from pr_authors import DEFAULT_AUTHORS, parse_authors  # noqa: E402
from report_to import ReportTo, parse as parse_report_to  # noqa: E402
from worker_model import (  # noqa: E402
    ALLOWED_ENTRY_KEYS,
    BOT_JSON_REL,
    ModelSpec,
    WorkerModelError,
    format_worker_start_args,
    parse_fallbacks,
    parse_min_remaining_percent,
    resolve_agent,
    resolve_worker_model,
    validate_fallback_fields,
)
from yaml_subset import YamlError, parse_yaml  # noqa: E402

CONFIG_REL = os.path.join("config", "automations", "crazy-diamond.yaml")
DEFAULT_STATE_DIR = os.path.join("state", "crazy-diamond")
DEFAULT_MAX_PARALLEL_WORKERS = 4
DEFAULT_ROUND_LIMITS = {
    "conflict": 10,
    "ci_failed": 10,
    "comment_machine": 5,
    "comment_human": 10,
    "verifier": 2,
    "total": 20,
}

OVERRIDE_BUCKET_PREFIX = "comment.override:"

KINDS = ("conflict", "ci_failed", "comment", "verifier")
FIX, TRIAGE_FIX = "fix", "triage_fix"
NOTIFY, IGNORE = "notify", "ignore"
DEFAULT_ACTIONS = {"conflict": FIX, "ci_failed": FIX, "comment": TRIAGE_FIX, "verifier": TRIAGE_FIX}
# What becomes of a commit whose verification has suggestions and nothing that blocks the merge
ISSUE = "issue"
ONLY_SUGGESTIONS = (FIX, ISSUE)
OPEN_ISSUES = "open_issues"  # the action of the event about the suggestions left on a merged PR; no config names it
DEFAULT_ONLY_SUGGESTIONS = FIX
SKILL_PREFIX = "skill:"
SKILL_ACTION_RE = SKILL_PREFIX + r"[A-Za-z0-9_.:-]+"

DEFAULT_PUBLISH_COMMIT_STATUS = False
DEFAULT_COMMIT_STATUS = "crazy-diamond"

# How a worker answers a comment, by author class (machine: a GitHub Bot account; human: anyone else).
# Most cautious first: a reply that covers several findings follows the first kind among them.
WONT_FIX, ALLOWED = "wont_fix", "wont_fix_allowed"
REPLY_KINDS = ("needs_owner", WONT_FIX, ALLOWED, "fixed", "agree")
REPLY_VALUES = ("post", "draft", "react", "none")
ALLOWED_VALUES = REPLY_VALUES[:2]  # what wont_fix_allowed can be set to; unset, it takes the wont_fix beside it
MACHINE, HUMAN = "machine", "human"
DEFAULT_REPLIES = {
    MACHINE: dict({k: "draft" for k in REPLY_KINDS}, agree="none"),
    HUMAN: dict({k: "draft" for k in REPLY_KINDS}, agree="react"),
}
LOGIN_RE = r"[A-Za-z0-9-]+(\[bot\])?"
TEAM_RE = r"([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)"


class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Config:
    repositories: tuple
    exclude_labels: tuple
    exclude_branches: tuple  # fnmatch globs on the head branch
    exclude_drafts: bool
    comment_authors: tuple   # normalized logins; empty = everyone but the viewer
    actions: dict            # kind -> action
    max_parallel_workers: int
    state_dir: str
    replies: "Replies"
    worker_models: "WorkerModels"
    round_limits: "RoundLimits"
    verifier_artifacts_dir: str | None = None
    verifier_artifacts_dir_rel: str | None = None
    only_suggestions: str = DEFAULT_ONLY_SUGGESTIONS
    report_to: ReportTo = ReportTo()  # where the verification-triage goes
    publish_commit_status: bool = DEFAULT_PUBLISH_COMMIT_STATUS
    commit_status: str = DEFAULT_COMMIT_STATUS  # the name GitHub shows
    authors: tuple = DEFAULT_AUTHORS
    ci_reruns: dict = dataclasses.field(default_factory=dict)  # repository -> CiReruns; one that is left out reruns nothing

    def counts(self, me, comment):
        """Whether a comment (model.Comment) is one for a worker. me is the normalized login of the viewer. Who wrote the PR
        plays no part in it."""
        author = norm_login(comment.author)
        return (author != me and (not self.comment_authors or author in self.comment_authors)
                and self.replies.classes[MACHINE if comment.machine else HUMAN].wants(comment.text))


@dataclasses.dataclass(frozen=True)
class CiReruns:
    """Which failures of a GitHub Actions run no change of a PR can have caused (ci_reruns.py)."""
    setup_steps: tuple   # fnmatch globs on the name of a step that only prepares the machine
    summary_jobs: tuple  # fnmatch globs on the name of a job that only repeats the results of others


@dataclasses.dataclass(frozen=True)
class RoundLimits:
    conflict: int = DEFAULT_ROUND_LIMITS["conflict"]
    ci_failed: int = DEFAULT_ROUND_LIMITS["ci_failed"]
    comment_machine: int = DEFAULT_ROUND_LIMITS["comment_machine"]
    comment_human: int = DEFAULT_ROUND_LIMITS["comment_human"]
    comment_overrides: dict = dataclasses.field(default_factory=dict)
    verifier: int = DEFAULT_ROUND_LIMITS["verifier"]
    total: int = DEFAULT_ROUND_LIMITS["total"]

    def limit_for(self, bucket):
        if bucket == "conflict":
            return self.conflict
        if bucket == "ci_failed":
            return self.ci_failed
        if bucket == "comment.machine":
            return self.comment_machine
        if bucket == "comment.human":
            return self.comment_human
        if bucket == "verifier":
            return self.verifier
        if bucket == "total":
            return self.total
        if isinstance(bucket, str) and bucket.startswith(OVERRIDE_BUCKET_PREFIX):
            return self.comment_overrides.get(bucket[len(OVERRIDE_BUCKET_PREFIX):])
        return None


@dataclasses.dataclass(frozen=True)
class WorkerModels:
    default: dict[str, ModelSpec]
    by_event: dict[str, dict[str, ModelSpec]]

    def override_for(self, agent, event_kinds):
        fallback = self.default.get(agent)
        if not event_kinds:
            return fallback
        choices = {self.by_event.get(kind, {}).get(agent, fallback) for kind in event_kinds}
        return next(iter(choices)) if len(choices) == 1 else fallback


@dataclasses.dataclass(frozen=True)
class ReplyClass:
    include: tuple  # substrings; a comment counts only when its text holds one. Empty: every comment
    exclude: tuple  # substrings; a comment whose text holds one never counts
    kinds: dict     # reply kind -> post | draft | react | none

    def wants(self, text):
        return ((not self.include or any(s in text for s in self.include))
                and not any(s in text for s in self.exclude))


@dataclasses.dataclass(frozen=True)
class Replies:
    classes: dict    # MACHINE | HUMAN -> ReplyClass
    overrides: tuple  # (who, {kind: value}) in config order; who is a normalized login or org/team

    def teams_to_check(self, login):
        """The org/team overrides that come before the first one naming this login."""
        teams = []
        for who, _ in self.overrides:
            if who == login:
                break
            if "/" in who:
                teams.append(who)
        return tuple(teams)

    def policy(self, author_class, login, teams=frozenset()):
        """{kind: value} for one comment author; teams holds the org/team entries the author belongs to."""
        kinds = dict(self.classes[author_class].kinds)
        for who, values in self.overrides:
            if who == login or who in teams:
                kinds.update(values)
                break
        return kinds


_KNOWN = {"repositories", "ci_reruns", "exclude", "comment_authors", "actions", "max_parallel_workers", "state_dir",
          "replies", "worker_models", "round_limits", "verifier_artifacts_dir", "only_suggestions", "report_to", "notion",
          "publish_commit_status", "commit_status", "authors"}
REPO_RE = r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"


def norm_login(login):
    """Lowercased, with a trailing [bot] dropped."""
    login = (login or "ghost").lower()
    return login[:-5] if login.endswith("[bot]") else login


def fixed_actions(kind):
    """The actions a kind takes besides skill:<name>."""
    return (DEFAULT_ACTIONS[kind], NOTIFY, IGNORE)


def parse_config(data, home):
    """Builds a Config from parsed YAML, or raises ConfigError naming every problem."""
    problems = [f"{key}: unknown key" for key in data if key not in _KNOWN]

    def strings(value, name):
        if value is None:
            return ()
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            problems.append(f"{name}: must be a list of names")
            return ()
        return tuple(value)

    def mapping(name, keys):
        value = data.get(name)
        if value is None:
            return {}
        if not isinstance(value, dict):
            problems.append(f"{name}: must be a mapping")
            return {}
        problems.extend(f"{name}.{key}: unknown key" for key in value if key not in keys)
        return value

    repos = strings(data.get("repositories"), "repositories")
    if not repos:
        problems.append("repositories: list at least one OWNER/REPO")
    problems.extend(f"repositories: not OWNER/REPO: {r}" for r in repos
                    if not re.fullmatch(REPO_RE, r))

    exclude = mapping("exclude", ("labels", "branches", "drafts"))
    drafts = exclude.get("drafts") or "false"
    if drafts not in ("true", "false"):
        problems.append(f"exclude.drafts: must be true or false, not {drafts}")

    actions = dict(DEFAULT_ACTIONS)
    configured = mapping("actions", KINDS)
    for kind in (k for k in KINDS if k in configured):
        action = configured[kind]
        if action in fixed_actions(kind) or (isinstance(action, str) and re.fullmatch(SKILL_ACTION_RE, action)):
            actions[kind] = action
        else:
            problems.append(f"actions.{kind}: {action} is not one of {', '.join(fixed_actions(kind))}, or {SKILL_PREFIX}<name>")

    max_workers = data.get("max_parallel_workers") or str(DEFAULT_MAX_PARALLEL_WORKERS)
    if not isinstance(max_workers, str) or not max_workers.isdigit() or int(max_workers) < 1:
        problems.append(f"max_parallel_workers: must be a whole number of 1 or more, not {max_workers}")
        max_workers = str(DEFAULT_MAX_PARALLEL_WORKERS)

    state_dir = data.get("state_dir") or DEFAULT_STATE_DIR
    if not isinstance(state_dir, str):
        problems.append("state_dir: must be a path")
        state_dir = DEFAULT_STATE_DIR

    replies = parse_replies(data.get("replies"), problems)
    worker_models = parse_worker_models(data.get("worker_models"), problems)
    round_limits = parse_round_limits(data.get("round_limits"), problems)
    verifier_dir, verifier_dir_rel = parse_verifier_artifacts_dir(data.get("verifier_artifacts_dir"), home, problems)

    def boolean(name, default):
        value = data.get(name, default)
        if isinstance(value, bool):
            return value
        if value not in ("true", "false"):
            problems.append(f"{name}: must be true or false, not {value!r}")
        return value == "true"

    only_suggestions = data.get("only_suggestions", DEFAULT_ONLY_SUGGESTIONS)
    if only_suggestions not in ONLY_SUGGESTIONS:
        problems.append(f"only_suggestions: must be one of {', '.join(ONLY_SUGGESTIONS)}, not {only_suggestions!r}")
    report_to = parse_report_to(data, problems)
    publish_commit_status = boolean("publish_commit_status", DEFAULT_PUBLISH_COMMIT_STATUS)
    commit_status = parse_name(data.get("commit_status", DEFAULT_COMMIT_STATUS), problems)
    authors = parse_authors(data.get("authors"), problems)
    ci_reruns = parse_ci_reruns(data.get("ci_reruns"), repos, problems)

    if problems:
        raise ConfigError("; ".join(problems))
    return Config(
        repositories=repos,
        exclude_labels=strings(exclude.get("labels"), "exclude.labels"),
        exclude_branches=strings(exclude.get("branches"), "exclude.branches"),
        exclude_drafts=drafts == "true",
        comment_authors=tuple(norm_login(a) for a in strings(data.get("comment_authors"), "comment_authors")),
        actions=actions,
        max_parallel_workers=int(max_workers),
        state_dir=os.path.join(home, state_dir),
        replies=replies,
        worker_models=worker_models,
        round_limits=round_limits,
        verifier_artifacts_dir=verifier_dir,
        verifier_artifacts_dir_rel=verifier_dir_rel,
        only_suggestions=only_suggestions,
        report_to=report_to,
        publish_commit_status=publish_commit_status,
        commit_status=commit_status,
        authors=authors,
        ci_reruns=ci_reruns,
    )


def parse_ci_reruns(value, repositories, problems):
    """{repository: CiReruns} of the ci_reruns section; appends to problems what is wrong with it."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append("ci_reruns: must be a mapping")
        return {}
    keys, found = tuple(f.name for f in dataclasses.fields(CiReruns)), {}
    for repo, section in value.items():
        name, section = f"ci_reruns.{repo}", {} if section is None else section
        if repo not in repositories:
            problems.append(f"{name}: not one of repositories")
        if not isinstance(section, dict):
            problems.append(f"{name}: must be a mapping")
            continue
        problems.extend(f"{name}.{key}: unknown key" for key in section if key not in keys)
        lists = {key: section.get(key) or [] for key in keys}
        for key, names in lists.items():
            if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
                problems.append(f"{name}.{key}: must be a list of names")
                lists[key] = []
        found[repo] = CiReruns(**{key: tuple(names) for key, names in lists.items()})
    return found


def parse_verifier_artifacts_dir(raw, home, problems):
    """Validates optional verifier_artifacts_dir relative to bot home."""
    if raw is None:
        return None, None
    if not isinstance(raw, str) or not raw.strip():
        problems.append(f"verifier_artifacts_dir: must be a non-empty path relative to bot home, not {raw!r}")
        return None, None
    text = raw.strip()
    if "\x00" in text:
        problems.append(f"verifier_artifacts_dir: must not contain NUL bytes, not {raw!r}")
        return None, None
    if os.path.isabs(text):
        problems.append(f"verifier_artifacts_dir: must be relative to bot home, not {raw}")
        return None, None
    parts = [p for p in re.split(r"[/\\]+", text) if p]
    if ".." in parts:
        problems.append(f"verifier_artifacts_dir: must stay inside bot home, not {raw}")
        return None, None
    norm_rel = os.path.normpath(text)
    if norm_rel in (".", "..") or norm_rel.startswith(f"..{os.sep}"):
        problems.append(f"verifier_artifacts_dir: must stay inside bot home, not {raw}")
        return None, None
    joined = os.path.join(home, norm_rel)
    home_real = os.path.realpath(home)
    joined_real = os.path.realpath(joined)
    if os.path.commonpath([home_real, joined_real]) != home_real or joined_real == home_real:
        problems.append(f"verifier_artifacts_dir: must stay inside bot home, not {raw}")
        return None, None
    return joined, norm_rel


def parse_round_limits(value, problems):
    """The round_limits section; appends to problems what is wrong with it."""
    if value is None:
        return RoundLimits()
    if not isinstance(value, dict):
        problems.append("round_limits: must be a mapping")
        return RoundLimits()
    allowed = ("conflict", "ci_failed", "comment", "verifier", "total")
    problems.extend(f"round_limits.{key}: unknown key" for key in value if key not in allowed)

    def positive_int(raw, name, default):
        if isinstance(raw, bool):
            problems.append(f"{name}: must be a whole number of 1 or more, not {raw}")
            return default
        if isinstance(raw, int):
            if raw >= 1:
                return raw
            problems.append(f"{name}: must be a whole number of 1 or more, not {raw}")
            return default
        if isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw) and int(raw) >= 1:
            return int(raw)
        problems.append(f"{name}: must be a whole number of 1 or more, not {raw!r}")
        return default

    conflict = (positive_int(value["conflict"], "round_limits.conflict", DEFAULT_ROUND_LIMITS["conflict"])
                if "conflict" in value else DEFAULT_ROUND_LIMITS["conflict"])
    ci_failed = (positive_int(value["ci_failed"], "round_limits.ci_failed", DEFAULT_ROUND_LIMITS["ci_failed"])
                 if "ci_failed" in value else DEFAULT_ROUND_LIMITS["ci_failed"])
    verifier = (positive_int(value["verifier"], "round_limits.verifier", DEFAULT_ROUND_LIMITS["verifier"])
                if "verifier" in value else DEFAULT_ROUND_LIMITS["verifier"])
    total = (positive_int(value["total"], "round_limits.total", DEFAULT_ROUND_LIMITS["total"])
             if "total" in value else DEFAULT_ROUND_LIMITS["total"])

    raw_comment = value.get("comment")
    comment_sec = {}
    if raw_comment is not None:
        if not isinstance(raw_comment, dict):
            problems.append("round_limits.comment: must be a mapping")
        else:
            problems.extend(
                f"round_limits.comment.{key}: unknown key"
                for key in raw_comment
                if key not in ("machine", "human", "overrides")
            )
            comment_sec = raw_comment

    comment_machine = (
        positive_int(comment_sec["machine"], "round_limits.comment.machine", DEFAULT_ROUND_LIMITS["comment_machine"])
        if "machine" in comment_sec else DEFAULT_ROUND_LIMITS["comment_machine"]
    )
    comment_human = (
        positive_int(comment_sec["human"], "round_limits.comment.human", DEFAULT_ROUND_LIMITS["comment_human"])
        if "human" in comment_sec else DEFAULT_ROUND_LIMITS["comment_human"]
    )

    comment_overrides = {}
    raw_overrides = comment_sec.get("overrides")
    if raw_overrides is not None:
        if not isinstance(raw_overrides, dict):
            problems.append("round_limits.comment.overrides: must be a mapping")
        else:
            seen_logins = {}
            for raw_login, raw_limit in raw_overrides.items():
                where = f"round_limits.comment.overrides.{raw_login}"
                if not isinstance(raw_login, str) or not re.fullmatch(LOGIN_RE, raw_login):
                    problems.append(f"{where}: not a valid GitHub login")
                    continue
                login = norm_login(raw_login)
                if login in seen_logins:
                    problems.append(f"{where}: duplicate override for {login} (conflicts with {seen_logins[login]})")
                    continue
                seen_logins[login] = raw_login
                comment_overrides[login] = positive_int(raw_limit, where, 1)

    return RoundLimits(
        conflict=conflict,
        ci_failed=ci_failed,
        comment_machine=comment_machine,
        comment_human=comment_human,
        comment_overrides=comment_overrides,
        verifier=verifier,
        total=total,
    )


def parse_worker_models(value, problems):
    if value is None:
        return WorkerModels(default={}, by_event={})
    if not isinstance(value, dict):
        problems.append("worker_models: must be a mapping")
        return WorkerModels(default={}, by_event={})
    problems.extend(
        f"worker_models.{key}: unknown key; allowed keys are default, by_event"
        for key in value
        if key not in ("default", "by_event")
    )

    def parse_agents(raw, name):
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            problems.append(f"{name}: must be a mapping")
            return {}
        specs = {}
        for agent, entry in raw.items():
            where = f"{name}.{agent}"
            if not isinstance(agent, str) or not agent or any(ch.isspace() for ch in agent):
                problems.append(f"{where}: agent must be a non-empty string with no whitespace")
                continue
            if not isinstance(entry, dict):
                problems.append(f"{where}: must be a mapping")
                continue
            problems.extend(
                f"{where}.{key}: unknown key; allowed keys are {', '.join(ALLOWED_ENTRY_KEYS)}"
                for key in entry
                if key not in ALLOWED_ENTRY_KEYS
            )
            ok = True
            model = entry.get("model")
            if "model" not in entry:
                problems.append(f"{where}: missing required key 'model'")
                ok = False
            elif not isinstance(model, str) or not model.strip():
                problems.append(f"{where}.model: must be a non-empty string")
                ok = False
            effort = None
            if "effort" in entry:
                raw_effort = entry["effort"]
                if not isinstance(raw_effort, str) or not raw_effort.strip():
                    problems.append(f"{where}.effort: must be a non-empty string")
                    ok = False
                else:
                    effort = raw_effort
            fallbacks = ()
            if "fallbacks" in entry:
                try:
                    fallbacks = parse_fallbacks(entry["fallbacks"], f"{where}.fallbacks")
                except WorkerModelError as e:
                    problems.append(str(e))
                    ok = False
            min_remaining_percent = None
            if "min_remaining_percent" in entry:
                try:
                    min_remaining_percent = parse_min_remaining_percent(
                        entry["min_remaining_percent"],
                        f"{where}.min_remaining_percent",
                        allow_numeric_str=True,
                    )
                except WorkerModelError as e:
                    problems.append(str(e))
                    ok = False
            if ok:
                try:
                    validate_fallback_fields(agent, model, fallbacks, min_remaining_percent, where)
                except WorkerModelError as e:
                    problems.append(str(e))
                    continue
                specs[agent] = ModelSpec(
                    model=model,
                    effort=effort,
                    fallbacks=fallbacks,
                    min_remaining_percent=min_remaining_percent,
                )
        return specs

    default = parse_agents(value.get("default"), "worker_models.default")

    raw_by_event = value.get("by_event")
    by_event = {}
    if raw_by_event is not None:
        if not isinstance(raw_by_event, dict):
            problems.append("worker_models.by_event: must be a mapping")
        else:
            for event, raw_agents in raw_by_event.items():
                if event not in KINDS:
                    problems.append(
                        f"worker_models.by_event.{event}: unknown event; allowed events are {', '.join(KINDS)}"
                    )
                    continue
                by_event[event] = parse_agents(raw_agents, f"worker_models.by_event.{event}")

    return WorkerModels(default=default, by_event=by_event)


def resolve_worker_launch(cfg, bot_home, event_kinds=(), agent=None, check_quota=True):
    """Returns worker_model and worker_start_args for a worker launch, or {} when no agent is known."""
    if agent is None and not os.path.lexists(os.path.join(bot_home, BOT_JSON_REL)):
        return {}
    try:
        resolved_agent = resolve_agent(agent, bot_home)
        override = cfg.worker_models.override_for(resolved_agent, event_kinds)
        resolved = resolve_worker_model(
            resolved_agent,
            bot_home=bot_home,
            bots_root=os.environ.get("ORCA_BOTS_ROOT") or None,
            override=override,
            check_quota=check_quota,
        )
    except WorkerModelError as e:
        raise ConfigError(str(e)) from None
    return {
        "worker_model": resolved.to_dict(),
        "worker_start_args": format_worker_start_args(resolved),
    }


def read_quota(cfg, home, agent=None):
    """Resolves the launch of every event kind, so that a resolve under the lock finds the quota already read: agy takes
    seconds, and a precheck with a time limit waits for the same lock."""
    for kinds in ((), *((kind,) for kind in KINDS)):
        resolve_worker_launch(cfg, home, kinds, agent=agent)


def parse_replies(value, problems):
    """The replies section; appends to problems what is wrong with it."""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        problems.append("replies: must be a mapping")
        value = {}
    problems.extend(f"replies.{key}: unknown key" for key in value if key not in (MACHINE, HUMAN, "overrides"))

    def kinds(section, name, extra=()):
        out = {}
        for key, v in section.items():
            if key in extra:
                continue
            if key not in REPLY_KINDS:
                problems.append(f"{name}.{key}: unknown key; reply kinds are {', '.join(REPLY_KINDS)}")
            elif v not in (values := ALLOWED_VALUES if key == ALLOWED else REPLY_VALUES):
                problems.append(f"{name}.{key}: {v} is not one of {', '.join(values)}")
            else:
                out[key] = v
        return {ALLOWED: out[WONT_FIX], **out} if WONT_FIX in out else out

    def section(v, name):
        if v is None:
            return {}
        if not isinstance(v, dict):
            problems.append(f"{name}: must be a mapping")
            return {}
        return v

    def texts(v, name):
        if v is None:
            return ()
        if not isinstance(v, list) or not all(isinstance(t, str) and t for t in v):
            problems.append(f"{name}: must be a list of texts")
            return ()
        return tuple(v)

    classes = {}
    for cls in (MACHINE, HUMAN):
        name = f"replies.{cls}"
        sec = section(value.get(cls), name)
        classes[cls] = ReplyClass(include=texts(sec.get("include"), f"{name}.include"),
                                  exclude=texts(sec.get("exclude"), f"{name}.exclude"),
                                  kinds=dict(DEFAULT_REPLIES[cls], **kinds(sec, name, ("include", "exclude"))))

    overrides = []
    for who, values in section(value.get("overrides"), "replies.overrides").items():
        name = f"replies.overrides.{who}"
        if not (re.fullmatch(LOGIN_RE, who) or re.fullmatch(TEAM_RE, who)):
            problems.append(f"{name}: not a login or an org/team")
        values = kinds(section(values, name), name)
        if not values:
            problems.append(f"{name}: set at least one reply kind")
        overrides.append((norm_login(who) if "/" not in who else who.lower(), values))
    return Replies(classes=classes, overrides=tuple(overrides))


def load_config(home):
    path = os.path.join(home, CONFIG_REL)
    try:
        with open(path, encoding="utf-8") as f:
            data = parse_yaml(f.read())
    except FileNotFoundError:
        raise ConfigError(f"{path} is missing; copy config.example.yaml there") from None
    except YamlError as e:
        raise ConfigError(f"{path}: {e}") from None
    try:
        return parse_config(data, home)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


def resolve_state_dir(home):
    """The configured state dir, or the default one when the config cannot be read."""
    try:
        return load_config(home).state_dir
    except ConfigError:
        return os.path.join(home, DEFAULT_STATE_DIR)
