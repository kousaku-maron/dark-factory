"""Shared parts of aerosmith: the config and the command line. Importing it puts orca/lib on sys.path.

Python standard library only. Every script takes --home DIR (the bot home, default: the current
directory) and reads <home>/config/automations/aerosmith.yaml.
"""
from __future__ import annotations
import dataclasses
import os
import re
import sys
import urllib.parse

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "..", "..", "lib"))
sys.path.insert(0, LIB_DIR)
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
from pr_authors import AUTHOR_PATTERN, DEFAULT_AUTHORS, parse_authors  # noqa: E402
from yaml_subset import YamlError, parse_yaml  # noqa: E402

CONFIG_REL = os.path.join("config", "automations", "aerosmith.yaml")
DEFAULT_STATE_DIR = os.path.join("state", "aerosmith")

# Where the work comes from: the owner's tickets on Notion, or the open issues of `repository` itself.
SOURCES = (NOTION, GITHUB) = ("notion", "github")
NOTION_ONLY = ("codex", "notion", "jev", "adapter")  # the top-level keys that source: github does not use

DEFAULT_MAX_PARALLEL_WORKERS = 2
# How a task added to a ticket joins the ticket's bundle whose PR is open or whose worker runs, by the PR's state
# (a running bundle with no PR yet counts as draft): auto joins it, ask asks the owner on the ticket's item.
AUTO, ASK = "auto", "ask"
MERGE_STATES = ("draft", "review", "approved")
# With source: github a bundle's PR is never a draft, so its state does not tell that the owner has begun to review it.
DEFAULT_MERGE = {NOTION: {"draft": AUTO, "review": ASK, "approved": ASK}, GITHUB: dict.fromkeys(MERGE_STATES, AUTO)}

# What a label makes the bot do: fix reproduces twice and fixes, improve records before and after and
# changes, skip only records the ticket (no item, nothing written to Notion), repair fixes what a command
# shows (no images, nothing written to Notion).
FIX, IMPROVE, SKIP, REPAIR = "fix", "improve", "skip", "repair"
ACTIONS = (FIX, IMPROVE, SKIP, REPAIR)
DEFAULT_LABELS = (
    ("bug", "意図どおりに動かない: エラー、誤った表示や結果、クラッシュ、フリーズ、以前は動いていたのに壊れた（デグレ）、"
            "性能が壊れている", FIX),
    ("improvement", "コードを変更して既存の動作をよくする。速く・軽くすることも含む", IMPROVE),
    ("feature", "まだない機能を新しく追加する", SKIP),
    ("verification", "コードを変えることが目的でないもの: 検証、計測、調査、手作業や運用の作業、設定や構成の変更、"
                     "データの修正、調整・連絡", SKIP),
)
# Only source: github has it by default, because each label is one more choice for the agent and Jev.
MAINTENANCE_LABEL = ("maintenance", "画面に出ない不具合を直す: テストや CI の失敗、スクリプト、ビルド、形式モデルとコードのずれ", REPAIR)
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODEL = "jev-1.14.0"
JEV_KEY_FILE = "~/.config/typesafe/api-key"
JEV_TIMEOUT_SECONDS = 15


# ---------------------------------------------------------------- config

class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Label:
    name: str
    description: str  # what Jev and the agent read to pick this label
    action: str       # one of ACTIONS


@dataclasses.dataclass(frozen=True)
class Jev:
    enabled: bool
    api_key_file: str  # expanded path; the key itself is read only when a request is sent
    url: str
    model: str
    timeout: float


@dataclasses.dataclass(frozen=True)
class Config:
    source: str  # one of SOURCES. With GITHUB, the fields of codex, notion, jev, and adapter are empty
    issue_authors: tuple  # source: github only: whose issues are taken, as orca/lib/pr_authors.py parses them
    issue_assignee: str  # source: github only: who an issue must be assigned to, or "" for no such rule
    issue_skip_titles: tuple  # source: github only: an issue with exactly one of these titles is not taken
    codex_home: str
    link_name: str
    workspace_name: str
    data_source_id: str
    title_property: str
    status_property: str
    assignee_property: str  # "" without an assignee_user_id
    assignee_user_id: str  # whose tickets are taken, or "" for the tickets of anybody and nobody
    exclude_statuses: tuple
    include: dict  # property name -> tuple of values; a ticket must have one of them ("" = empty)
    exclude: dict  # property name -> tuple of values; a ticket with one of them is skipped
    url_properties: tuple  # properties whose values are read for GitHub issue URLs, besides the body
    repository: str
    state_dir: str
    max_parallel_workers: int
    post_fix_comments: bool  # comment on a PR that got more fixes: the line of each issue's fix
    labels: tuple  # Label, in the configured order
    jev: Jev
    adapter: str
    merge: dict  # PR state (MERGE_STATES) -> AUTO or ASK
    worker_models: dict[str, ModelSpec]

    def label(self, name):
        return next((lab for lab in self.labels if lab.name == name), None)


_KNOWN = {
    "": {"source", "issues", "codex", "notion", "repository", "state_dir", "max_parallel_workers", "labels", "jev", "adapter", "merge",
         "post_fix_comments", "worker_models"},
    "issues": {"authors", "assignee", "skip_titles"},
    "codex": {"home", "link_name", "workspace_name"},
    "notion": {"data_source_id", "title_property", "status_property", "assignee_property",
               "assignee_user_id", "exclude_statuses", "include", "exclude", "url_properties"},
    "jev": {"enabled", "api_key_file", "url", "model", "timeout_seconds"},
    "merge": set(MERGE_STATES),
}


def parse_worker_models(value, problems):
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append("worker_models: must be a mapping")
        return {}
    for key in value:
        if key != "default":
            problems.append(f"worker_models.{key}: unknown key; allowed keys are default")
    default = value.get("default")
    if default is None:
        return {}
    if not isinstance(default, dict):
        problems.append("worker_models.default: must be a mapping")
        return {}
    specs = {}
    for agent, entry in default.items():
        if not isinstance(agent, str) or not agent or any(ch.isspace() for ch in agent):
            problems.append(f"worker_models.default.{agent!r}: agent must be a non-empty string with no whitespace")
            continue
        where = f"worker_models.default.{agent}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be a mapping with model and optional effort")
            continue
        for key in entry:
            if key not in ALLOWED_ENTRY_KEYS:
                problems.append(f"{where}.{key}: unknown key")
        model = entry.get("model")
        if "model" not in entry:
            problems.append(f"{where}.model: missing")
            model_ok = False
        else:
            model_ok = isinstance(model, str) and bool(model.strip())
            if not model_ok:
                problems.append(f"{where}.model: must be a non-empty string")
        effort = None
        effort_ok = True
        if "effort" in entry:
            raw_effort = entry["effort"]
            effort_ok = isinstance(raw_effort, str) and bool(raw_effort.strip())
            if not effort_ok:
                problems.append(f"{where}.effort: must be a non-empty string")
            else:
                effort = raw_effort
        fallbacks = ()
        fallbacks_ok = True
        if "fallbacks" in entry:
            try:
                fallbacks = parse_fallbacks(entry["fallbacks"], f"{where}.fallbacks")
            except WorkerModelError as e:
                problems.append(str(e))
                fallbacks_ok = False
        min_remaining_percent = None
        min_ok = True
        if "min_remaining_percent" in entry:
            try:
                min_remaining_percent = parse_min_remaining_percent(
                    entry["min_remaining_percent"],
                    f"{where}.min_remaining_percent",
                    allow_numeric_str=True,
                )
            except WorkerModelError as e:
                problems.append(str(e))
                min_ok = False
        if model_ok and effort_ok and fallbacks_ok and min_ok:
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


def config_path(home):
    return os.path.join(home, CONFIG_REL)


def parse_config(data, home):
    """Builds a Config from parsed YAML, or raises ConfigError naming every problem."""
    problems = []

    def section(name):
        value = data.get(name)
        if value is None:
            return {}
        if not isinstance(value, dict):
            problems.append(f"{name}: must be a mapping")
            return {}
        return value

    sections = {"": data, "issues": section("issues"), "codex": section("codex"), "notion": section("notion"), "jev": section("jev"),
                "merge": section("merge")}
    for name, keys in _KNOWN.items():
        for key in sections[name]:
            if key not in keys:
                problems.append(f"{name + '.' if name else ''}{key}: unknown key")

    def text(name, key, required=True, default=""):
        value = sections[name].get(key)
        dotted = f"{name + '.' if name else ''}{key}"
        if value is None or value == "":
            if required:
                problems.append(f"{dotted}: missing")
            return default
        if not isinstance(value, str):
            problems.append(f"{dotted}: must be a string")
            return default
        return value

    source = text("", "source", required=False, default=NOTION)
    if source not in SOURCES:
        problems.append(f"source: must be {' or '.join(SOURCES)}, not {source}")
    for key in NOTION_ONLY if source == GITHUB else ("issues",):
        if key in data:
            problems.append(f"{key}: not used with source: {source}; remove it")
    if source == GITHUB and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", str(data.get("repository"))):
        problems.append("repository: must be OWNER/REPO")
    author_problems = []
    issue_authors = parse_authors(sections["issues"].get("authors"), author_problems)
    problems.extend(f"issues.{p}" for p in author_problems)
    issue_assignee = text("issues", "assignee", required=False)
    if issue_assignee and not re.fullmatch(AUTHOR_PATTERN, issue_assignee):
        problems.append('issues.assignee: must be "@me", a GitHub login, or a login with "[bot]", '
                        f"not {issue_assignee!r}")
    skip_titles = sections["issues"].get("skip_titles")
    if skip_titles is None:
        skip_titles = []
    if not isinstance(skip_titles, list) or not all(skip_titles):
        problems.append(f"issues.skip_titles: must be a list of titles, none of them empty, not {skip_titles!r}")
        skip_titles = []
    on_notion = source != GITHUB

    def flag(name, key):
        value = text(name, key, required=False, default="false").lower()
        if value not in ("true", "false"):
            problems.append(f"{name + '.' if name else ''}{key}: must be true or false, not {value}")
        return value == "true"

    def uuid(name, key, required):
        value = text(name, key, required=required)
        if value and not re.fullmatch(r"[0-9a-f]{32}", value.replace("-", "").lower()):
            problems.append(f"{name}.{key}: not a UUID: {value}")
        return value.lower()

    assignee_user_id = uuid("notion", "assignee_user_id", required=False)
    assignee_property = text("notion", "assignee_property", required=bool(assignee_user_id))

    excluded = sections["notion"].get("exclude_statuses") or []
    if not isinstance(excluded, list):
        problems.append("notion.exclude_statuses: must be a list")
        excluded = []
    url_props = sections["notion"].get("url_properties") or []
    if not isinstance(url_props, list):
        problems.append("notion.url_properties: must be a list of property names")
        url_props = []

    def property_values(key):
        raw = sections["notion"].get(key) or {}
        if not isinstance(raw, dict):
            problems.append(f"notion.{key}: must be a mapping of property name to a list of values")
            return {}
        out = {}
        for name, values in raw.items():
            if not isinstance(values, list) or not values:
                problems.append(f"notion.{key}.{name}: must be a non-empty list of values")
                continue
            out[name] = tuple("" if v is None else str(v) for v in values)
        return out

    max_workers = text("", "max_parallel_workers", required=False, default=str(DEFAULT_MAX_PARALLEL_WORKERS))
    if not max_workers.isdigit() or int(max_workers) < 1:
        problems.append(f"max_parallel_workers: must be a whole number of 1 or more, not {max_workers}")
        max_workers = str(DEFAULT_MAX_PARALLEL_WORKERS)

    labels = []
    raw_labels = data.get("labels")
    if raw_labels is None:
        labels = [Label(*entry) for entry in DEFAULT_LABELS + (() if on_notion else (MAINTENANCE_LABEL,))]
    elif not isinstance(raw_labels, dict) or not raw_labels:
        problems.append("labels: must be a mapping of label name to its description and action")
    else:
        for name, entry in raw_labels.items():
            if not isinstance(entry, dict):
                problems.append(f"labels.{name}: must be a mapping with description and action")
                continue
            for key in entry:
                if key not in ("description", "action"):
                    problems.append(f"labels.{name}.{key}: unknown key")
            description, action = entry.get("description"), entry.get("action")
            if not isinstance(description, str) or not description.strip():
                problems.append(f"labels.{name}.description: missing")
            if action not in ACTIONS:
                problems.append(f"labels.{name}.action: {action} is not one of {', '.join(ACTIONS)}")
            labels.append(Label(name, description or "", action))

    timeout = text("jev", "timeout_seconds", required=False, default=str(JEV_TIMEOUT_SECONDS))
    if not timeout.isdigit() or int(timeout) < 1:
        problems.append(f"jev.timeout_seconds: must be a whole number of 1 or more, not {timeout}")
        timeout = str(JEV_TIMEOUT_SECONDS)
    jev_url = text("jev", "url", required=False, default=JEV_URL)
    u = urllib.parse.urlparse(jev_url)
    if not (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))):
        problems.append(f"jev.url: must be https (the API key goes with it), not {jev_url}")
    jev = Jev(enabled=flag("jev", "enabled"),
              api_key_file=os.path.expanduser(text("jev", "api_key_file", required=False, default=JEV_KEY_FILE)),
              url=jev_url,
              model=text("jev", "model", required=False, default=JEV_MODEL),
              timeout=float(timeout))

    merge = {}
    for state in MERGE_STATES:
        value = text("merge", state, required=False, default=DEFAULT_MERGE[NOTION if on_notion else GITHUB][state])
        if value not in (AUTO, ASK):
            problems.append(f"merge.{state}: must be {AUTO} or {ASK}, not {value}")
        merge[state] = value

    cfg = Config(
        source=source,
        issue_authors=issue_authors,
        issue_assignee=issue_assignee,
        issue_skip_titles=tuple(skip_titles),
        codex_home=text("codex", "home", required=False),
        link_name=text("codex", "link_name", required=on_notion),
        workspace_name=text("codex", "workspace_name", required=False),
        data_source_id=uuid("notion", "data_source_id", required=on_notion),
        title_property=text("notion", "title_property", required=on_notion),
        status_property=text("notion", "status_property", required=on_notion),
        assignee_property=assignee_property if assignee_user_id else "",
        assignee_user_id=assignee_user_id,
        exclude_statuses=tuple(str(s) for s in excluded),
        include=property_values("include"),
        exclude=property_values("exclude"),
        url_properties=tuple(str(p) for p in url_props),
        repository=text("", "repository"),
        state_dir=os.path.join(home, text("", "state_dir", required=False, default=DEFAULT_STATE_DIR)),
        max_parallel_workers=int(max_workers),
        post_fix_comments=flag("", "post_fix_comments"),
        labels=tuple(labels),
        jev=jev,
        adapter=text("", "adapter", required=False),
        merge=merge,
        worker_models=parse_worker_models(data.get("worker_models"), problems),
    )
    if problems:
        raise ConfigError("; ".join(problems))
    return cfg


def load_config(home):
    path = config_path(home)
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


def resolve_worker_launch(cfg, bot_home, agent=None):
    """Returns worker_model and worker_start_args for the bot, or {} when no agent is set and bot.json is absent."""
    if agent is None and not os.path.lexists(os.path.join(bot_home, BOT_JSON_REL)):
        return {}
    try:
        resolved_agent = resolve_agent(agent, bot_home)
        override = cfg.worker_models.get(resolved_agent)
        resolved = resolve_worker_model(
            resolved_agent,
            bot_home=bot_home,
            bots_root=os.environ.get("ORCA_BOTS_ROOT") or None,
            override=override,
        )
    except WorkerModelError as e:
        raise ConfigError(str(e)) from None
    return {
        "worker_model": resolved.to_dict(),
        "worker_start_args": format_worker_start_args(resolved),
    }


def resolve_state_dir(home):
    """The configured state dir, or the default one when the config cannot be read."""
    try:
        return load_config(home).state_dir
    except ConfigError:
        return os.path.join(home, DEFAULT_STATE_DIR)


# ---------------------------------------------------------------- command line

def home_arg(argv):
    """Splits --home DIR out of argv; returns (home, rest)."""
    home, rest, it = os.getcwd(), [], iter(argv)
    for a in it:
        if a == "--home":
            home = next(it, None)
            if not home:
                raise SystemExit(usage_exit("--home needs a directory"))
        else:
            rest.append(a)
    return os.path.abspath(home), rest


def agent_arg(argv):
    """Splits --agent ID out of argv; returns (agent, rest)."""
    agent, rest, it = None, [], iter(argv)
    for a in it:
        if a == "--agent":
            val = next(it, None)
            if val is None:
                raise SystemExit(usage_exit("--agent needs an ID"))
            agent = val
        else:
            rest.append(a)
    return agent, rest


def usage_exit(message):
    print(message, file=sys.stderr)
    return 2
