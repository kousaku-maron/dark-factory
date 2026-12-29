"""The config of moody-blues, <home>/config/automations/moody-blues.yaml, and the worker model it leads to.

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
import reviews  # noqa: E402
from commit_status import parse_name  # noqa: E402
from pr_authors import DEFAULT_AUTHORS, parse_authors  # noqa: E402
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

CONFIG_REL = os.path.join("config", "automations", "moody-blues.yaml")

REVIEWS = reviews.names()  # moody-blues brings their prompts
PSTACK_CHECKS = {
    "pstack_interrogate": "interrogate",
    "pstack_blast_radius": "blast-radius",
    "pstack_thermos": "thermos",
}
CHECK_TO_SKILL = {name.replace("-", "_"): name for name in REVIEWS} | PSTACK_CHECKS
CHECKS = tuple(CHECK_TO_SKILL)
VALID_SKILLS = tuple(CHECK_TO_SKILL.values())
DEFAULT_CHECKS = {check: check == "codex_review" for check in CHECKS}
DEFAULT_REQUIRE_CI_GREEN = True
DEFAULT_MAX_PARALLEL_WORKERS = 4
DEFAULT_STATE_DIR = "state/moody-blues"
DEFAULT_ARTIFACTS_DIR = "state/verifications"
ORIGINALS_DIR = "state/verification-originals"  # what each review printed; relative to the bot home
DEFAULT_PUBLISH_PR_ARTIFACT = False
DEFAULT_PUBLISH_COMMIT_STATUS = False
DEFAULT_COMMIT_STATUS = "moody-blues"

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_KNOWN = {
    "repositories",
    "authors",
    "path_globs",
    "exclude",
    "checks",
    "require_ci_green",
    "max_parallel_workers",
    "state_dir",
    "artifacts_dir",
    "publish_pr_artifact",
    "publish_commit_status",
    "commit_status",
    "worker_models",
    "crazy_diamond_outlook",
}


class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Config:
    repositories: tuple
    path_globs: tuple
    exclude_labels: tuple
    exclude_branches: tuple
    exclude_drafts: bool
    checks: dict
    require_ci_green: bool
    max_parallel_workers: int
    state_dir: str
    artifacts_dir: str
    originals_dir: str
    worker_models: dict[str, ModelSpec]
    publish_pr_artifact: bool = DEFAULT_PUBLISH_PR_ARTIFACT
    publish_commit_status: bool = DEFAULT_PUBLISH_COMMIT_STATUS
    commit_status: str = DEFAULT_COMMIT_STATUS  # the name GitHub shows
    authors: tuple = DEFAULT_AUTHORS
    crazy_diamond_outlook: str | None = None  # None: no crazy-diamond works on these PRs

    def enabled_skills(self):
        return tuple(CHECK_TO_SKILL[k] for k in CHECKS if self.checks.get(k))

    def pstack_skills(self):
        """The enabled skills that the worker's Coding Agent needs installed."""
        return tuple(skill for skill in self.enabled_skills() if skill in PSTACK_CHECKS.values())


def is_valid_repo(repo):
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        return False
    owner, name = repo.split("/", 1)
    return owner not in (".", "..") and name not in (".", "..")


def _parse_bool(value, name, problems):
    if isinstance(value, bool):
        return value
    if value in ("true", "false"):
        return value == "true"
    problems.append(f"{name}: must be true or false, not {value!r}")
    return False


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


def parse_crazy_diamond_outlook(raw, home, problems):
    """The path of crazy-diamond's outlook.json, or None when it is not set."""
    if raw is None:
        return None
    path = raw.strip() if isinstance(raw, str) else ""
    if not path or "\x00" in path or os.path.isabs(path) or ".." in re.split(r"[/\\]", path):
        problems.append(f"crazy_diamond_outlook: must be a path relative to the bot home without '..', not {raw!r}")
        return None
    return os.path.join(home, path)


def parse_config(data, home):
    """Builds a Config from parsed YAML, or raises ConfigError naming every problem."""
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")
    problems = [f"{key}: unknown key" for key in data if key not in _KNOWN]

    def strings(value, name, *, allow_empty=True):
        if value is None:
            return ()
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            problems.append(f"{name}: must be a list of non-empty strings")
            return ()
        if not allow_empty and not value:
            problems.append(f"{name}: must be a non-empty list")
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
    problems.extend(f"repositories: not OWNER/REPO: {r}" for r in repos if not is_valid_repo(r))

    authors = parse_authors(data.get("authors"), problems)

    if "path_globs" not in data or data.get("path_globs") is None:
        path_globs = ()
    else:
        path_globs = strings(data.get("path_globs"), "path_globs", allow_empty=False)
        if not path_globs and isinstance(data.get("path_globs"), list) and len(data.get("path_globs")) == 0:
            pass  # error already added by allow_empty=False

    exclude = mapping("exclude", ("labels", "branches", "drafts"))
    exclude_labels = strings(exclude.get("labels"), "exclude.labels")
    exclude_branches = strings(exclude.get("branches"), "exclude.branches")
    if "drafts" in exclude and exclude["drafts"] is not None:
        exclude_drafts = _parse_bool(exclude["drafts"], "exclude.drafts", problems)
    else:
        exclude_drafts = False

    if "checks" not in data:
        checks = dict(DEFAULT_CHECKS)
    else:
        raw_checks = data.get("checks")
        if not isinstance(raw_checks, dict) or not raw_checks:
            problems.append("checks: must be a non-empty mapping")
            checks = dict(DEFAULT_CHECKS)
        else:
            problems.extend(f"checks.{key}: unknown key" for key in raw_checks if key not in CHECKS)
            checks = {k: False for k in CHECKS}
            for key, value in raw_checks.items():
                if key in CHECKS:
                    checks[key] = _parse_bool(value, f"checks.{key}", problems)
            if not any(checks.values()):
                problems.append("checks: enable at least one check")

    if "require_ci_green" not in data:
        require_ci_green = DEFAULT_REQUIRE_CI_GREEN
    else:
        require_ci_green = _parse_bool(data["require_ci_green"], "require_ci_green", problems)

    if "max_parallel_workers" not in data or data.get("max_parallel_workers") is None:
        max_workers = DEFAULT_MAX_PARALLEL_WORKERS
    else:
        raw_workers = data["max_parallel_workers"]
        if isinstance(raw_workers, bool):
            problems.append(f"max_parallel_workers: must be an integer of 1 or more, not {raw_workers!r}")
            max_workers = DEFAULT_MAX_PARALLEL_WORKERS
        elif isinstance(raw_workers, int) and raw_workers >= 1:
            max_workers = raw_workers
        elif isinstance(raw_workers, str) and raw_workers.isdigit() and int(raw_workers) >= 1:
            max_workers = int(raw_workers)
        else:
            problems.append(f"max_parallel_workers: must be an integer of 1 or more, not {raw_workers!r}")
            max_workers = DEFAULT_MAX_PARALLEL_WORKERS

    if "state_dir" not in data or data.get("state_dir") is None:
        state_dir = DEFAULT_STATE_DIR
    else:
        raw_state = data["state_dir"]
        if not isinstance(raw_state, str) or not raw_state.strip():
            problems.append("state_dir: must be a non-empty path")
            state_dir = DEFAULT_STATE_DIR
        else:
            state_dir = raw_state

    if "artifacts_dir" not in data or data.get("artifacts_dir") is None:
        artifacts_dir = DEFAULT_ARTIFACTS_DIR
    else:
        raw_artifacts = data["artifacts_dir"]
        if not isinstance(raw_artifacts, str) or not raw_artifacts.strip():
            problems.append("artifacts_dir: must be a non-empty path")
            artifacts_dir = DEFAULT_ARTIFACTS_DIR
        else:
            artifacts_dir = raw_artifacts

    if "publish_pr_artifact" not in data:
        publish_pr_artifact = DEFAULT_PUBLISH_PR_ARTIFACT
    else:
        publish_pr_artifact = _parse_bool(data["publish_pr_artifact"], "publish_pr_artifact", problems)

    if "publish_commit_status" not in data:
        publish_commit_status = DEFAULT_PUBLISH_COMMIT_STATUS
    else:
        publish_commit_status = _parse_bool(data["publish_commit_status"], "publish_commit_status", problems)

    commit_status = parse_name(data.get("commit_status", DEFAULT_COMMIT_STATUS), problems)

    worker_models = parse_worker_models(data.get("worker_models"), problems)
    crazy_diamond_outlook = parse_crazy_diamond_outlook(data.get("crazy_diamond_outlook"), home, problems)

    if problems:
        raise ConfigError("; ".join(problems))
    return Config(
        repositories=repos,
        path_globs=path_globs,
        exclude_labels=exclude_labels,
        exclude_branches=exclude_branches,
        exclude_drafts=exclude_drafts,
        checks=checks,
        require_ci_green=require_ci_green,
        max_parallel_workers=max_workers,
        state_dir=os.path.join(home, state_dir),
        artifacts_dir=os.path.join(home, artifacts_dir),
        originals_dir=os.path.join(home, ORIGINALS_DIR),
        worker_models=worker_models,
        publish_pr_artifact=publish_pr_artifact,
        publish_commit_status=publish_commit_status,
        commit_status=commit_status,
        authors=authors,
        crazy_diamond_outlook=crazy_diamond_outlook,
    )


def resolve_worker_launch(cfg, bot_home, agent=None, check_quota=True):
    """Returns worker_model and worker_start_args for a worker launch, or {} when no agent is known."""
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
            check_quota=check_quota,
        )
    except WorkerModelError as e:
        raise ConfigError(str(e)) from None
    return {
        "worker_model": resolved.to_dict(),
        "worker_start_args": format_worker_start_args(resolved),
    }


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


def resolve_artifacts_dir(home):
    """The configured artifacts dir, or the default one when the config cannot be read."""
    try:
        return load_config(home).artifacts_dir
    except ConfigError:
        return os.path.join(home, DEFAULT_ARTIFACTS_DIR)


def resolve_publish_pr_artifact(home):
    """Whether PR Artifact publishing is enabled, or False when the config cannot be read."""
    try:
        return load_config(home).publish_pr_artifact
    except ConfigError as e:
        if os.path.exists(os.path.join(home, CONFIG_REL)):
            print(f"warning: disabling PR artifact publish due to config error: {e}", file=sys.stderr)
        return DEFAULT_PUBLISH_PR_ARTIFACT
