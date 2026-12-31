"""The config of sticky-fingers, <bot home>/config/automations/sticky-fingers.yaml, and where it keeps its state. Python
standard library only.
"""
import dataclasses
import datetime
import json
import os
import re
import sys

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "..", "..", "lib")))
from yaml_subset import YamlError, parse_yaml  # noqa: E402

CONFIG_REL = os.path.join("config", "automations", "sticky-fingers.yaml")
STATE_REL = os.path.join("state", "sticky-fingers")
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
MERGE_METHODS = ("merge", "squash", "rebase")
DEFAULT_WAIT_MINUTES = 10


class ConfigError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Config:
    repositories: tuple
    wait_minutes: int
    merge_method: str


class State:
    """The files in <bot home>/state/sticky-fingers/."""

    def __init__(self, home):
        self.dir = os.path.join(home, STATE_REL)
        self.lock = os.path.join(self.dir, "state.lock")
        self.outside_lock = os.path.join(self.dir, "outside.lock")
        self.ledger = os.path.join(self.dir, "ledger.json")
        self.pending = os.path.join(self.dir, "pending.json")
        self.processing = os.path.join(self.dir, "processing.json")
        self.stop = os.path.join(self.dir, "stop.json")


def parse_config(data, _home):
    """Builds a Config from parsed YAML, or raises ConfigError naming every problem."""
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")
    known = [f.name for f in dataclasses.fields(Config)]
    problems = [f"{key}: unknown key" for key in data if key not in known]
    repos = data.get("repositories")
    if not isinstance(repos, list) or not repos:
        problems.append("repositories: must be a non-empty list of OWNER/REPO")
        repos = []
    problems += [f"repositories: {r!r} is not OWNER/REPO" for r in repos
                 if not isinstance(r, str) or not REPO_RE.fullmatch(r)]
    wait = str(data.get("wait_minutes", DEFAULT_WAIT_MINUTES))
    if not re.fullmatch(r"[0-9]{1,5}", wait):
        problems.append(f"wait_minutes: must be a whole number of 0 or more, not {wait}")
    method = data.get("merge_method", MERGE_METHODS[0])
    if method not in MERGE_METHODS:
        problems.append(f"merge_method: must be one of {', '.join(MERGE_METHODS)}, not {method}")
    if problems:
        raise ConfigError("; ".join(problems))
    return Config(tuple(dict.fromkeys(repos)), int(wait), method)


def load_config(home):
    path = os.path.join(home, CONFIG_REL)
    try:
        with open(path, encoding="utf-8") as f:
            return parse_config(parse_yaml(f.read()), home)
    except FileNotFoundError:
        raise ConfigError(f"{path} is missing; copy config.example.yaml there") from None
    except (YamlError, ConfigError) as e:
        raise ConfigError(f"{path}: {e}") from None


def home_arg(argv):
    """(the bot home, the other arguments)"""
    if argv[:1] == ["--home"] and len(argv) > 1:
        return os.path.abspath(argv[1]), argv[2:]
    return os.getcwd(), argv


def read_json(path):
    """What the file holds, or None when it is not there."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
