"""Which pstack skills the Coding Agent of the workers has installed. Python standard library only."""
from __future__ import annotations

import os

SKILL_AGENTS = ("claude", "antigravity", "codex")


def resolve_skills_home(skills_home=None):
    """Returns the root directory used to search for installed Coding Agent skills."""
    if skills_home:
        return os.path.abspath(skills_home)
    env_root = os.environ.get("MOODY_BLUES_SKILLS_HOME")
    if env_root:
        return os.path.abspath(env_root)
    return os.path.abspath(os.environ.get("HOME") or os.path.expanduser("~"))


def _claude_plugin_skill_found(plugins_root, skill):
    """True when a pstack plugin directory under ~/.claude/plugins contains skills/<skill>/SKILL.md."""
    if not os.path.isdir(plugins_root):
        return False
    for dirpath, dirnames, _filenames in os.walk(plugins_root):
        dirnames.sort()
        rel = os.path.relpath(dirpath, plugins_root)
        parts = [] if rel == "." else rel.split(os.sep)
        if any("pstack" in part.lower() for part in parts):
            candidate = os.path.join(dirpath, "skills", skill, "SKILL.md")
            if os.path.isfile(candidate):
                return True
    return False


def skill_search_patterns(agent, skills_home):
    """Display patterns searched for one Coding Agent's pstack skills."""
    if agent == "claude":
        return [
            os.path.join(skills_home, ".claude", "plugins", "**", "*pstack*", "skills", "<skill>", "SKILL.md"),
            os.path.join(skills_home, ".claude", "skills", "<skill>", "SKILL.md"),
        ]
    if agent == "antigravity":
        return [
            os.path.join(skills_home, ".gemini", "config", "plugins", "pstack", "skills", "<skill>", "SKILL.md"),
            os.path.join(skills_home, ".gemini", "skills", "<skill>", "SKILL.md"),
        ]
    if agent == "codex":
        return [
            os.path.join(skills_home, ".codex", "skills", "<skill>", "SKILL.md"),
            os.path.join(skills_home, ".agents", "skills", "<skill>", "SKILL.md"),
        ]
    return []


def is_skill_installed(agent, skill, skills_home):
    """True when <skill>/SKILL.md exists in the target Coding Agent's environment."""
    if agent == "claude":
        plugins_root = os.path.join(skills_home, ".claude", "plugins")
        direct = os.path.join(skills_home, ".claude", "skills", skill, "SKILL.md")
        return _claude_plugin_skill_found(plugins_root, skill) or os.path.isfile(direct)
    if agent == "antigravity":
        plugin_path = os.path.join(skills_home, ".gemini", "config", "plugins", "pstack", "skills", skill, "SKILL.md")
        direct = os.path.join(skills_home, ".gemini", "skills", skill, "SKILL.md")
        return os.path.isfile(plugin_path) or os.path.isfile(direct)
    if agent == "codex":
        codex_path = os.path.join(skills_home, ".codex", "skills", skill, "SKILL.md")
        agents_path = os.path.join(skills_home, ".agents", "skills", skill, "SKILL.md")
        return os.path.isfile(codex_path) or os.path.isfile(agents_path)
    return True


def find_missing_skills(agent, skills, skills_home):
    """Returns (missing_skills, searched_patterns) for a supported agent, or ([], []) otherwise."""
    if agent not in SKILL_AGENTS:
        return [], []
    searched = skill_search_patterns(agent, skills_home)
    missing = [skill for skill in skills if not is_skill_installed(agent, skill, skills_home)]
    return missing, searched
