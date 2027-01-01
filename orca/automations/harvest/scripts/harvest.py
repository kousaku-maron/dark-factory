"""Shared parts of harvest: config, state files, the gh runner, the tracker adapter runner, and URL parsing.

Python standard library only. Every script takes --home DIR (the bot home, default: the current
directory) and reads <home>/config/automations/harvest.yaml.
"""
import dataclasses
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "..", "..", "lib")))
from yaml_subset import YamlError, parse_yaml  # noqa: E402

CONFIG_REL = os.path.join("config", "automations", "harvest.yaml")
DEFAULT_STATE_DIR = os.path.join("state", "harvest")
# Where the tickets are (tracker.adapter): a bundled adapter's name, or the path of an executable that answers the same ops.
NOTION, GITHUB_ISSUES = "notion-codex", "github-issues"
BUNDLED_ADAPTERS = {NOTION: "notion_adapter.py", GITHUB_ISSUES: "github_adapter.py"}

TICKET_STATES = ("no_pr", "draft", "open_pr", "landed", "all_closed")

# Drift kinds, the field each belongs to, and the default action.
KINDS = {
    "ticket_missing": ("existence", "notify"),
    "merged_without_ticket": ("existence", "notify"),
    "issue_missing": ("existence", "ignore"),
    "ticket_gone": ("existence", "notify"),
    "status_mismatch": ("status", "notify"),
    "all_prs_closed": ("status", "notify"),
    "issue_left_open": ("status", "notify"),
    "pr_link_missing": ("link", "notify"),
    "link_ai_unconfirmed": ("link", "notify"),
    "link_conflict": ("link", "notify"),
}
NOTIFY, AI_ONLY, IGNORE = "notify", "ai_only", "ignore"
ACTIONS = (NOTIFY, IGNORE)
AI_KINDS = ("ticket_missing", "merged_without_ticket")  # the agent looks for the item's ticket
# Status drift harvest can fix by writing status_map[<ticket state>].set_to to the ticket.
FIXABLE = ("status_mismatch", "all_prs_closed")
# Why a fixable drift is there, decided against the status the last run saw (model.fix_cause).
GITHUB_MOVED, OWNER_CHANGED, OTHER_CHANGED, UNKNOWN_CAUSE = "github_moved", "owner_changed", "other_changed", "unknown"
FIX_CAUSES = (GITHUB_MOVED, OWNER_CHANGED, OTHER_CHANGED)
# Only an ignored setter (ignored_setters) edited the ticket: harvest writes nothing and tells no one.
IGNORED_SETTER = "ignored_setter"
AUTO, ASK = "auto", "ask"
FIX_MODES = (AUTO, ASK)
MASTERS = {"existence": ("github", "tracker"), "status": ("github_pr",), "link": ("github",)}
DEFAULT_MASTERS = {"existence": "github", "status": "github_pr", "link": "github"}
LATER_KEYS = ("create", "holds", "digest")


def actions_of(kind):
    """The actions a drift kind takes, the one that tells the most first. Under ai_only the agent looks for the ticket,
    and the owner is not told when it finds none."""
    return (NOTIFY, AI_ONLY, IGNORE) if kind in AI_KINDS else ACTIONS


def default_action(kind, adapter):
    """A PR with no issue is no drift to tell the owner about, unlike one with no ticket."""
    return AI_ONLY if adapter == GITHUB_ISSUES and kind in AI_KINDS else KINDS[kind][1]


# When a hook runs: after the owner picks its option on a drift; after the hook whose `then` names it succeeded
# and the owner picked its option on that hook's draft; after harvest's own status writes, on its own; or when
# a drift of its kinds is new, on its own.
ANSWER, AFTER_HOOK, AFTER_WRITE, DETECT = "answer", "after_hook", "after_write", "detect"
HOOK_WHENS = (ANSWER, AFTER_HOOK, AFTER_WRITE, DETECT)
# A detect hook acts without asking, so not on status drift (fix_status and after_write own it), nor on an AI link
# the owner has not confirmed.
DETECT_KINDS = tuple(k for k in KINDS if k not in FIXABLE and k != "link_ai_unconfirmed")
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+")

AUTH_MARKS = ("gh auth login", "HTTP 401", "Bad credentials")  # read on stderr only: stdout carries bodies

GITHUB_URL = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(?:issues|pull)/(\d+)")
NOTION_VIEW = re.compile(r"view://[0-9a-fA-F-]{32,36}|https://\S+[?&]v=[0-9a-fA-F-]{32,36}\S*")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
ISSUE_ID = re.compile(rf"({REPO_RE.pattern})#(\d+)")


# ---------------------------------------------------------------- config

class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Repo:
    name: str          # OWNER/REPO
    issues: str        # search qualifiers for issues in scope; "" reads no issues
    prs: str           # search qualifiers for PRs in scope; "" reads no PRs
    exclude_prs: frozenset
    window_days: int   # closed issues and closed or merged PRs this recent are still read


@dataclasses.dataclass(frozen=True)
class StatusRule:
    allowed: tuple
    set_to: str


# The statuses of a GitHub issue as a ticket, open or why it is closed, and what status_map has for the states it leaves out.
ISSUE_OPEN, ISSUE_COMPLETED = "open", "completed"
ISSUE_STATUSES = (ISSUE_OPEN, ISSUE_COMPLETED, "not_planned", "duplicate")
ISSUE_STATUS_MAP = {"draft": StatusRule((ISSUE_OPEN,), ""), "open_pr": StatusRule((ISSUE_OPEN,), ""),
                    "landed": StatusRule(ISSUE_STATUSES[1:], ISSUE_COMPLETED)}


@dataclasses.dataclass(frozen=True)
class Hook:
    """A bot home skill the agent runs for a drift once the owner picks `option` (ledger.py answer), for the
    status writes of a run (AFTER_WRITE), or for a new drift on its own (DETECT)."""
    name: str
    when: str          # ANSWER | AFTER_HOOK | AFTER_WRITE | DETECT
    kinds: tuple       # ANSWER: the drift kinds it is offered for; AFTER_WRITE: the kinds of the writes it is told;
                       # DETECT: the drift kinds it runs for
    option: str        # the --option the agent offers the owner; "" for AFTER_WRITE and DETECT
    skill: str         # <home>/skills/<skill>/SKILL.md
    args: dict         # passed through to the skill
    then: str          # "" or the name of an AFTER_HOOK hook, offered after this one succeeds
    ask_hint: str = ""  # how the agent recommends this option to the owner; "" for AFTER_WRITE and DETECT


@dataclasses.dataclass(frozen=True)
class IgnoredSetter:
    """Someone whose status edits harvest stays silent about, for the drift its filters match."""
    label: str
    user: str            # user_id()
    kinds: tuple         # a subset of FIXABLE
    ticket_states: tuple  # () matches any
    statuses: tuple      # () matches any; the ticket's status now

    def matches(self, kind, ticket_state, status):
        return (kind in self.kinds and (not self.ticket_states or ticket_state in self.ticket_states)
                and (not self.statuses or status in self.statuses))


@dataclasses.dataclass(frozen=True)
class Config:
    repositories: tuple       # Repo
    landed_bases: tuple       # compiled regexes
    follow_parent_pr: bool
    adapter: str              # one of BUNDLED_ADAPTERS, or an executable's path
    codex_home: str
    link_name: str
    workspace_name: str
    title_property: str
    status_property: str
    url_properties: tuple
    view_url: str             # the saved view whose rows are the tickets in scope
    append_links: bool        # write the owner's links into the ticket bodies that lack their URLs
    masters: dict             # field -> master
    status_map: dict          # ticket_state -> StatusRule
    untracked_statuses: tuple
    actions: dict             # kind -> notify | ignore
    fix_status: dict          # FIX_CAUSES -> auto | ask
    ask_from: str             # YYYY-MM-DD or ""
    state_dir: str
    hooks: dict               # name -> Hook
    ignored_setters: tuple    # IgnoredSetter
    path: str = ""            # the file load_config read it from

    @property
    def issue_tickets(self):
        """Whether the tickets are GitHub issues. Then only PRs are items, and a PR belongs to every issue it closes."""
        return self.adapter == GITHUB_ISSUES

    def repo(self, name):
        return next((r for r in self.repositories if r.name.lower() == name.lower()), None)


_KNOWN = {
    "": {"repositories", "landed_bases", "follow_parent_pr", "tracker", "masters", "status_map",
         "untracked_statuses", "actions", "fix_status", "ask_from", "state_dir", "hooks", "ignored_setters"},
    "tracker": {"adapter", "codex", "title_property", "status_property", "url_properties", "scope", "append_links"},
    "tracker.codex": {"home", "link_name", "workspace_name"},
    "tracker.scope": {"view_url"},
}


def parse_config(data, home):
    """Builds a Config from parsed YAML, or raises ConfigError naming every problem."""
    problems = []

    def section(path):
        value = data
        for part in path.split(".") if path else ():
            value = value.get(part) if isinstance(value, dict) else None
        if value is None:
            return {}
        if not isinstance(value, dict):
            problems.append(f"{path}: must be a mapping")
            return {}
        return value

    for path, keys in _KNOWN.items():
        for key in section(path):
            dotted = f"{path + '.' if path else ''}{key}"
            if not path and key in LATER_KEYS:
                problems.append(f"{key}: not available in this version; remove it")
            elif key not in keys:
                problems.append(f"{dotted}: unknown key")

    def text(path, key, required=False, default=""):
        value = section(path).get(key)
        dotted = f"{path + '.' if path else ''}{key}"
        if value is None or value == "":
            if required:
                problems.append(f"{dotted}: missing")
            return default
        if not isinstance(value, str):
            problems.append(f"{dotted}: must be a string")
            return default
        return value

    def strings(value, dotted):
        if value is None:
            return ()
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            problems.append(f"{dotted}: must be a list of strings")
            return ()
        return tuple(value)

    def boolean(key, default, path=""):
        value = text(path, key, default=default)
        if value not in ("true", "false"):
            problems.append(f"{path + '.' if path else ''}{key}: must be true or false, not {value}")
        return value == "true"

    repos = []
    raw_repos = data.get("repositories")
    if not isinstance(raw_repos, dict) or not raw_repos:
        problems.append("repositories: name at least one OWNER/REPO as a key")
        raw_repos = {}
    for name, entry in raw_repos.items():
        where = f"repositories.{name}"
        if not REPO_RE.fullmatch(name):
            problems.append(f"repositories: not OWNER/REPO: {name}")
        entry = entry or {}
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be a mapping")
            continue
        problems.extend(f"{where}.{k}: unknown key" for k in entry
                        if k not in ("issues", "prs", "exclude_prs", "window_days"))
        excluded = strings(entry.get("exclude_prs"), f"{where}.exclude_prs")
        problems.extend(f"{where}.exclude_prs: not a PR number: {n}" for n in excluded if not n.isdigit())
        window = entry.get("window_days") or "14"
        if not isinstance(window, str) or not window.isdigit():
            problems.append(f"{where}.window_days: must be a whole number, not {window}")
            window = "14"
        issues, prs = entry.get("issues"), entry.get("prs")
        for key, value in (("issues", issues), ("prs", prs)):
            if value is not None and not isinstance(value, str):
                problems.append(f"{where}.{key}: must be a string of search qualifiers")
        repos.append(Repo(name=name, issues=issues if isinstance(issues, str) else "assignee:@me",
                          prs=prs if isinstance(prs, str) else "author:@me",
                          exclude_prs=frozenset(int(n) for n in excluded if n.isdigit()), window_days=int(window)))

    landed = []
    for pattern in strings(data.get("landed_bases"), "landed_bases") or ("^main$",):
        try:
            landed.append(re.compile(pattern))
        except re.error as e:
            problems.append(f"landed_bases: {pattern!r} is not a regex: {e}")

    masters = dict(DEFAULT_MASTERS)
    for field, value in section("masters").items():
        if field not in MASTERS:
            problems.append(f"masters.{field}: unknown field (existence, status, link)")
        elif value not in MASTERS[field]:
            problems.append(f"masters.{field}: {value} is not one of {', '.join(MASTERS[field])}")
        else:
            masters[field] = value

    if "tracker" not in data:
        problems.append(f"tracker.adapter: missing; say where the tickets are: {', '.join(BUNDLED_ADAPTERS)}, or the path of "
                        "an adapter")
    adapter = text("tracker", "adapter", default=NOTION)
    if adapter not in BUNDLED_ADAPTERS and "/" not in adapter:
        problems.append(f"tracker.adapter: {adapter} is not one of {', '.join(BUNDLED_ADAPTERS)}, nor a path with a /")
    issue_tickets = adapter == GITHUB_ISSUES
    if issue_tickets and repos and not any(r.issues for r in repos):
        problems.append('repositories: with tracker.adapter github-issues, issues says which issues are the tickets; name '
                        'them in at least one repository ("is:issue" is every issue)')

    status_map = dict(ISSUE_STATUS_MAP) if issue_tickets else {}
    for state, rule in section("status_map").items():
        where = f"status_map.{state}"
        if state not in TICKET_STATES:
            problems.append(f"{where}: unknown ticket state (one of {', '.join(TICKET_STATES)})")
            continue
        if not isinstance(rule, dict):
            problems.append(f"{where}: must be a mapping with allowed and set_to")
            continue
        problems.extend(f"{where}.{k}: unknown key" for k in rule if k not in ("allowed", "set_to"))
        allowed = strings(rule.get("allowed"), f"{where}.allowed")
        if not allowed:
            problems.append(f"{where}.allowed: list at least one status")
        set_to = rule.get("set_to") or ""
        if set_to and set_to not in allowed:
            problems.append(f"{where}.set_to: {set_to!r} is not in its allowed list")
        status_map[state] = StatusRule(allowed=allowed, set_to=set_to)

    actions = {kind: default_action(kind, adapter) for kind in KINDS}
    for kind, action in section("actions").items():
        if kind not in KINDS:
            problems.append(f"actions.{kind}: unknown kind (one of {', '.join(KINDS)})")
        elif action in actions_of(kind):
            actions[kind] = action
        elif action in (AUTO, ASK):
            problems.append(f"actions.{kind}: {action} is not an action; fix_status chooses auto or ask for status drift")
        else:
            problems.append(f"actions.{kind}: {action} is not one of {', '.join(actions_of(kind))}")

    fix_status = {cause: ASK for cause in FIX_CAUSES}
    for cause, mode in section("fix_status").items():
        if cause not in FIX_CAUSES:
            problems.append(f"fix_status.{cause}: unknown cause (one of {', '.join(FIX_CAUSES)})")
        elif mode not in FIX_MODES:
            problems.append(f"fix_status.{cause}: {mode} is not one of {', '.join(FIX_MODES)}")
        else:
            fix_status[cause] = mode

    ask_from = text("", "ask_from")
    if ask_from and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ask_from):
        problems.append(f"ask_from: must be YYYY-MM-DD, not {ask_from}")

    # an issue has its own title and state, and repositories.<repo>.issues is its scope: the other tracker keys do nothing
    needed = "tracker" in data and not issue_tickets
    view_url = text("tracker.scope", "view_url", required=needed)
    if adapter == NOTION:
        text("tracker.codex", "link_name", required=needed)
        if view_url and not NOTION_VIEW.fullmatch(view_url):
            problems.append(f"tracker.scope.view_url: not a Notion view URL (view://... or a URL with ?v=): {view_url}")

    hooks = parse_hooks(section("hooks"), home, problems)
    ignored = parse_ignored_setters(section("ignored_setters"), problems)

    cfg = Config(
        repositories=tuple(repos),
        landed_bases=tuple(landed),
        follow_parent_pr=boolean("follow_parent_pr", "true"),
        adapter=adapter,
        codex_home=text("tracker.codex", "home"),
        link_name="" if issue_tickets else text("tracker.codex", "link_name"),
        workspace_name=text("tracker.codex", "workspace_name"),
        title_property="title" if issue_tickets else text("tracker", "title_property", required=needed),
        status_property="state" if issue_tickets else text("tracker", "status_property", required=needed),
        url_properties=() if issue_tickets else strings(section("tracker").get("url_properties"),
                                                        "tracker.url_properties"),
        view_url=view_url,
        append_links=boolean("append_links", "false", "tracker"),
        masters=masters,
        status_map=status_map,
        untracked_statuses=strings(data.get("untracked_statuses"), "untracked_statuses"),
        actions=actions,
        fix_status=fix_status,
        ask_from=ask_from,
        state_dir=os.path.join(home, text("", "state_dir", default=DEFAULT_STATE_DIR)),
        hooks=hooks,
        ignored_setters=ignored,
    )
    if problems:
        raise ConfigError("; ".join(problems))
    return cfg


def _entry(where, entry, keys, problems):
    """A hook's or an ignored setter's mapping, with a problem for each key it does not know."""
    if not isinstance(entry, dict):
        problems.append(f"{where}: must be a mapping")
        return {}
    problems.extend(f"{where}.{k}: unknown key" for k in entry if k not in keys)
    return entry


def _strings(entry, key, where, problems, allowed=None):
    value = entry.get(key)
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        problems.append(f"{where}.{key}: must be a list of strings")
        return ()
    if allowed is not None:
        problems.extend(f"{where}.{key}: {v} is not one of {', '.join(allowed)}" for v in value if v not in allowed)
    return tuple(value)


def parse_hooks(raw, home, problems):
    """{name: Hook}. Each hook's skill folder must be in the home; a `then` names an after_hook hook, with no cycle."""
    hooks = {}
    for name, entry in raw.items():
        where = f"hooks.{name}"
        entry = _entry(where, entry, ("when", "kinds", "option", "skill", "args", "then", "ask_hint"), problems)
        if not NAME_RE.fullmatch(name):
            problems.append(f"{where}: a hook name is letters, digits, '_', '.', and '-'")
        when = entry.get("when")
        if when not in HOOK_WHENS:
            problems.append(f"{where}.when: {when} is not one of {', '.join(HOOK_WHENS)}")
        allowed = {AFTER_WRITE: FIXABLE, DETECT: DETECT_KINDS}.get(when, tuple(KINDS))
        kinds = _strings(entry, "kinds", where, problems, allowed=allowed)
        if when == AFTER_WRITE:
            kinds = kinds or FIXABLE
        if when in (AFTER_WRITE, DETECT) and "option" in entry:
            problems.append(f"{where}.option: an {when} hook runs on its own; it has no option")
        if when in (AFTER_WRITE, DETECT) and "ask_hint" in entry:
            problems.append(f"{where}.ask_hint: an {when} hook runs on its own; it offers no option")
        if when in (ANSWER, DETECT) and not kinds:
            problems.append(f"{where}.kinds: list at least one drift kind")
        if when == AFTER_HOOK and "kinds" in entry:
            problems.append(f"{where}.kinds: an after_hook hook runs after another hook, not for drift kinds")
        texts = {}
        for key in ("option", "skill", "then", "ask_hint"):
            value = entry.get(key) or ""
            if not isinstance(value, str):
                problems.append(f"{where}.{key}: must be a string")
                value = ""
            if not value and (key == "skill" or (key == "option" and when not in (AFTER_WRITE, DETECT))):
                problems.append(f"{where}.{key}: missing")
            texts[key] = value
        skill = texts["skill"]
        if skill and not NAME_RE.fullmatch(skill):
            problems.append(f"{where}.skill: a skill folder name is letters, digits, '_', '.', and '-'")
        elif skill and not os.path.isfile(os.path.join(home, "skills", skill, "SKILL.md")):
            problems.append(f"{where}.skill: {os.path.join(home, 'skills', skill, 'SKILL.md')} does not exist")
        args = entry.get("args") or {}
        if not isinstance(args, dict) or not all(
                isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))
                for v in args.values()):
            problems.append(f"{where}.args: must be a mapping of strings or lists of strings")
            args = {}
        hooks[name] = Hook(name=name, when=when, kinds=kinds, option=texts["option"], skill=skill, args=args,
                           then=texts["then"], ask_hint=texts["ask_hint"])
    for hook in hooks.values():
        if hook.then and (hook.then not in hooks or hooks[hook.then].when != AFTER_HOOK):
            problems.append(f"hooks.{hook.name}.then: {hook.then} is not an after_hook hook")
            continue
        seen, step = {hook.name}, hook
        while step.then in hooks:
            step = hooks[step.then]
            if step.name in seen:
                problems.append(f"hooks.{hook.name}.then: the chain comes back to {step.name}")
                break
            seen.add(step.name)
    return hooks


def parse_ignored_setters(raw, problems):
    out = []
    for label, entry in raw.items():
        where = f"ignored_setters.{label}"
        entry = _entry(where, entry, ("user", "kinds", "ticket_states", "statuses"), problems)
        user = entry.get("user")
        if not isinstance(user, str) or not user_id(user):
            problems.append(f"{where}.user: missing")
            user = ""
        out.append(IgnoredSetter(
            label=label, user=user_id(user),
            kinds=_strings(entry, "kinds", where, problems, allowed=FIXABLE) or FIXABLE,
            ticket_states=_strings(entry, "ticket_states", where, problems, allowed=TICKET_STATES),
            statuses=_strings(entry, "statuses", where, problems)))
    return tuple(out)


def load_config(home, path=None):
    """The config at `path`, by default <home>/config/automations/harvest.yaml. Paths in it are relative to the home."""
    path = path or os.path.join(home, CONFIG_REL)
    try:
        with open(path, encoding="utf-8") as f:
            data = parse_yaml(f.read())
    except FileNotFoundError:
        raise ConfigError(f"{path} is missing; copy config.example.yaml there") from None
    except YamlError as e:
        raise ConfigError(f"{path}: {e}") from None
    try:
        return dataclasses.replace(parse_config(data, home), path=path)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


def resolve_state_dir(home):
    """The configured state dir, or the default one when the config cannot be read."""
    try:
        return load_config(home).state_dir
    except ConfigError:
        return os.path.join(home, DEFAULT_STATE_DIR)


# ---------------------------------------------------------------- keys and URLs

def item_key(repo, number):
    return f"{repo}#{number}"


def parse_item_ref(text):
    """OWNER/REPO#N from `OWNER/REPO#N` or a GitHub issue or PR URL, or None."""
    m = GITHUB_URL.match(text.strip())
    if m:
        return item_key(f"{m.group(1)}/{m.group(2)}", int(m.group(3)))
    m = ISSUE_ID.fullmatch(text.strip())
    return item_key(m.group(1), int(m.group(2))) if m else None


def github_keys(texts):
    """Lowercased OWNER/REPO#N of every GitHub issue or PR URL in the texts."""
    return {item_key(f"{o}/{r}", int(n)).lower() for t in texts for o, r, n in GITHUB_URL.findall(t or "")}


def user_id(value):
    """A tracker user's id without case, and a Notion one without user:// and dashes, so get-self, a version history
    author, and ignored_setters compare. A GitHub login keeps its dashes: a-b and ab are two people."""
    text = str(value or "").replace("user://", "").lower()
    compact = text.replace("-", "")
    return compact if re.fullmatch(r"[0-9a-f]{32}", compact) else text


def hook_run_id(hook, *parts):
    """A hook run's id: from (drift key, occurrence) for an answer or a detect hook, from the parent run for an
    after_hook one, from the writing run's read time for an after_write one. The same answer gives the same id; a
    drift that went away and came back has another occurrence."""
    return "h" + hashlib.sha1("|".join((hook,) + parts).encode()).hexdigest()[:12]


ANSWERED, STARTED, DONE = "answered", "started", "done"  # a hook run's phase in decisions.json


def hook_phase(run):
    return DONE if run.get("done_at") else STARTED if run.get("started_at") else ANSWERED


def normalize_ticket_id(value):
    """Ticket ids compare without case or dashes. The dashes of an issue's OWNER/REPO#N are part of a name."""
    text = str(value).lower()
    return text if ISSUE_ID.fullmatch(text) else text.replace("-", "")


def ticket_ref(text):
    """A ticket id from an id or a URL: an issue's OWNER/REPO#N, the last 32-hex run when there is one (Notion), else the
    text."""
    issue = parse_item_ref(text)
    if issue:
        return normalize_ticket_id(issue)
    runs = re.findall(r"[0-9a-f]{32}", text.replace("-", "").lower())
    return runs[-1] if runs else normalize_ticket_id(text.strip())


# ---------------------------------------------------------------- state files

class State:
    FILES = ("decisions", "observed", "seen", "pending", "untold", "processing", "stop", "last-run")

    def __init__(self, state_dir):
        self.dir = state_dir
        for name in self.FILES:
            setattr(self, name.replace("-", "_"), os.path.join(state_dir, f"{name}.json"))
        self.snapshot = os.path.join(state_dir, "snapshot.jsonl")  # precheck.py --shadow
        self.lock = os.path.join(state_dir, "state.lock")
        self.precheck_lock = os.path.join(state_dir, "precheck.lock")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


# ---------------------------------------------------------------- gh

class GhError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind  # auth | api | config
        self.message = message


def classify(code, out, err, repo_aliases=None, missing_ok=False):
    """The `data` of a `gh api graphql` run, or raises GhError. repo_aliases maps an alias to the
    OWNER/REPO it checks; missing_ok returns data whose only errors are NOT_FOUND."""
    if code == 4 or (code != 0 and any(mark in err for mark in AUTH_MARKS)):
        raise GhError("auth", "gh is not logged in; run `gh auth login`")
    try:
        body = json.loads(out)
    except ValueError:
        body = None
    if isinstance(body, dict):
        errors, data = body.get("errors") or [], body.get("data") or {}
        not_found = [e for e in errors if e.get("type") == "NOT_FOUND"]
        missing = [repo_aliases[e["path"][0]] for e in not_found
                   if repo_aliases and (e.get("path") or [None])[0] in repo_aliases and data.get(e["path"][0]) is None]
        if missing:
            raise GhError("config", f"repository not found or no access: {', '.join(missing)}")
        if (not errors and code == 0) or (missing_ok and data and len(not_found) == len(errors)):
            return data
        if errors:
            raise GhError("api", f"GitHub GraphQL error: {errors[0].get('message', errors[0])}")
    lines = (err or out or "").strip().splitlines()
    raise GhError("api", f"gh exited {code}: {lines[-1] if lines else 'no JSON output'}")


def graphql(query, variables=None, repo_aliases=None, missing_ok=False):
    gh = shutil.which("gh")
    if not gh:
        raise GhError("api", "gh is not on PATH; install the GitHub CLI")
    cmd = [gh, "api", "graphql", "-f", f"query={query}"]
    for key, value in (variables or {}).items():
        cmd += ["-f", f"{key}={value}"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError("api", f"cannot run gh: {e}") from None
    return classify(p.returncode, p.stdout, p.stderr, repo_aliases, missing_ok)


# ---------------------------------------------------------------- tracker adapter

# set_status error kinds that say the tracker took no write: refused before it sent one, or the tracker rejected it
NOTHING_WRITTEN = ("refused", "write")


class AdapterError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


def adapter_command(home, cfg):
    if cfg.adapter in BUNDLED_ADAPTERS:
        return [sys.executable, os.path.join(SCRIPTS_DIR, BUNDLED_ADAPTERS[cfg.adapter])]
    return [os.path.join(home, os.path.expanduser(cfg.adapter))]


def run_adapter(home, cfg, op, payload=None):
    """Runs `<adapter> --home DIR <op>` with JSON on stdin; returns its JSON or raises AdapterError. A bundled adapter also
    gets --config with the file cfg is from, which a dry run may have in place of the home's."""
    config = ["--config", cfg.path] if cfg.adapter in BUNDLED_ADAPTERS else []
    cmd = adapter_command(home, cfg) + ["--home", home, *config, op]
    try:
        p = subprocess.run(cmd, input=json.dumps(payload or {}), capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AdapterError("adapter", f"cannot run {cmd[0]}: {e}") from None
    try:
        out = json.loads(p.stdout or "null")
    except ValueError:
        out = None
    if p.returncode == 0 and isinstance(out, dict) and "error" not in out:
        return out
    err = out.get("error") if isinstance(out, dict) else None
    if isinstance(err, dict):
        raise AdapterError(err.get("kind", "adapter"), err.get("message", ""))
    detail = (p.stderr or p.stdout or "").strip().splitlines()
    raise AdapterError("adapter", f"{op} exited {p.returncode}: {detail[-1] if detail else 'no output'}")


# ---------------------------------------------------------------- CLI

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


def config_arg(rest):
    """Splits a leading --config FILE out of what home_arg left; returns (path or None, rest)."""
    return (rest[1], rest[2:]) if rest[:1] == ["--config"] and len(rest) > 1 else (None, rest)


def usage_exit(message):
    print(message, file=sys.stderr)
    return 2
