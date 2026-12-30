"""The snapshot the panel shows: every bot's config with its SHA-256, the models it resolves to, and the model catalogs.
It only reads.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

from automation_settings import SettingsError
from bot_config_automations import AUTOMATIONS_REL, AUTOMATION_SETTINGS_SPECS, AUTOMATION_SPECS, AutomationSpec
from bot_config_catalog import DEFAULT_CATALOG_AGENTS, fetch_agent_catalog
from bot_config_errors import ApiError
from bot_config_files import is_within_root, read_file_bytes, sha256_bytes
from bot_config_settings import extract_automation_settings
from bot_config_worker_models import spec_to_dict, specs_map_to_dict
from worker_model import (
    BOT_CONFIG_REL,
    BOT_JSON_REL,
    GLOBAL_CONFIG_REL,
    ModelSpec,
    WorkerModelError,
    format_worker_start_args,
    load_worker_models,
    resolve_worker_model,
)
from yaml_subset import YamlError, parse_yaml


def _read_worker_models_state(real_root: str, path: str) -> dict[str, Any]:
    if not is_within_root(real_root, path):
        return {
            "exists": os.path.lexists(path),
            "path": path,
            "sha256": None,
            "raw": "",
            "agents": {},
            "error": f"{path}: path escapes bots root",
        }
    exists, raw_bytes, read_err = read_file_bytes(path)
    if not exists:
        return {
            "exists": False,
            "path": path,
            "sha256": None,
            "raw": "",
            "agents": {},
            "error": None,
        }
    if read_err is not None or raw_bytes is None:
        return {
            "exists": True,
            "path": path,
            "sha256": None,
            "raw": "",
            "agents": {},
            "error": read_err,
        }
    sha = sha256_bytes(raw_bytes)
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as e:
        return {
            "exists": True,
            "path": path,
            "sha256": sha,
            "raw": "",
            "agents": {},
            "error": f"{path}: cannot decode UTF-8: {e}",
        }
    try:
        specs = load_worker_models(path)
    except WorkerModelError as e:
        return {
            "exists": True,
            "path": path,
            "sha256": sha,
            "raw": raw_text,
            "agents": {},
            "error": str(e),
        }
    return {
        "exists": True,
        "path": path,
        "sha256": sha,
        "raw": raw_text,
        "agents": specs_map_to_dict(specs),
        "error": None,
    }


def _winning_spec_dict(
    source: str,
    agent: str,
    global_agents: dict[str, Any],
    bot_agents: dict[str, Any],
    override_spec: Optional[ModelSpec],
) -> Optional[dict[str, Any]]:
    if source == "override":
        return spec_to_dict(override_spec) if override_spec is not None else None
    if source == "bot":
        return bot_agents.get(agent)
    if source == "global":
        return global_agents.get(agent)
    return None


def _resolved_to_effective(resolved: Any, source_spec: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    out = resolved.to_dict()
    out["worker_start_args"] = format_worker_start_args(resolved)
    if source_spec is not None and "fallbacks" in source_spec:
        out["fallbacks"] = list(source_spec["fallbacks"])
        if "minRemainingPercent" in source_spec:
            out["minRemainingPercent"] = source_spec["minRemainingPercent"]
    return out


def _read_bot_json(real_root: str, bot_dir_path: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Returns (name, agent, error)."""
    bot_json_path = os.path.join(bot_dir_path, BOT_JSON_REL)
    if not is_within_root(real_root, bot_json_path):
        return None, None, f"{bot_json_path}: path escapes bots root"
    exists, raw_bytes, read_err = read_file_bytes(bot_json_path)
    if not exists or read_err is not None or raw_bytes is None:
        return None, None, read_err or f"{bot_json_path}: missing bot.json"
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return None, None, f"{bot_json_path}: invalid JSON: {e}"
    if not isinstance(data, dict):
        return None, None, f"{bot_json_path}: expected a JSON object"
    name = data.get("name") if isinstance(data.get("name"), str) and data["name"].strip() else None
    agent = data.get("agent")
    if not isinstance(agent, str) or not agent or any(ch.isspace() for ch in agent):
        return name, None, f"{bot_json_path}: 'agent' must be a non-empty string with no whitespace"
    return name, agent, None


def _read_automation_entry(real_root: str, file_path: str, bot_home: str) -> tuple[dict[str, Any], Optional[Any]]:
    file_name = os.path.basename(file_path)
    name = file_name[:-5]
    spec = AUTOMATION_SPECS.get(name)
    settings_spec = AUTOMATION_SETTINGS_SPECS.get(name)
    entry: dict[str, Any] = {
        "name": name,
        "fileName": file_name,
        "path": file_path,
        "sha256": None,
        "supportsWorkerModels": spec is not None,
        "supportsByEvent": spec.supports_by_event if spec else False,
        "supportedEvents": list(spec.supported_events) if spec else [],
        "workerModels": None,
        "supportsSettings": settings_spec is not None,
        "settings": None,
        "settingsExplicitKeys": None,
        "settingsSchema": [f.to_schema_dict() for f in settings_spec.fields] if settings_spec else None,
        "settingsError": None,
        "error": None,
    }
    if not is_within_root(real_root, file_path):
        entry["error"] = f"{file_path}: path escapes bots root"
        return entry, None
    exists, raw_bytes, read_err = read_file_bytes(file_path)
    if not exists or read_err is not None or raw_bytes is None:
        entry["error"] = read_err or f"{file_path}: file missing"
        return entry, None
    entry["sha256"] = sha256_bytes(raw_bytes)
    if spec is None and settings_spec is None:
        return entry, None
    try:
        text = raw_bytes.decode("utf-8")
        data = parse_yaml(text)
    except (UnicodeDecodeError, YamlError) as e:
        entry["error"] = f"{file_path}: {e}"
        return entry, None
    if settings_spec is not None:
        settings_spec = settings_spec.for_config(data)
        entry["settingsSchema"] = [f.to_schema_dict() for f in settings_spec.fields]
        settings, explicit_keys = extract_automation_settings(data, settings_spec)
        entry["settings"] = settings
        entry["settingsExplicitKeys"] = explicit_keys
        try:
            settings_spec.read_config(text, bot_home, file_path)
        except SettingsError as e:
            entry["settingsError"] = str(e)
    if spec is None:
        return entry, None
    try:
        parsed = spec.parse_raw(data.get("worker_models"))
    except ApiError as e:
        entry["error"] = f"{file_path}: {e.message}"
        return entry, None
    entry["workerModels"] = spec.to_dict(parsed)
    return entry, parsed


def _build_effective_for_bot(
    agent: Optional[str],
    agent_error: Optional[str],
    bot_home: str,
    real_root: str,
    global_agents: dict[str, Any],
    bot_agents: dict[str, Any],
    parsed_automations: dict[str, tuple[AutomationSpec, Any, Optional[str]]],
) -> dict[str, Any]:
    if agent is None:
        err = {"error": agent_error or "missing agent"}
        auto_eff = {name: {"default": err} for name in parsed_automations}
        return {"default": err, "automations": auto_eff}

    try:
        default_resolved = resolve_worker_model(
            agent, bot_home=bot_home, bots_root=real_root, check_quota=False
        )
        default_spec = _winning_spec_dict(default_resolved.source, agent, global_agents, bot_agents, None)
        default_eff = _resolved_to_effective(default_resolved, default_spec)
    except WorkerModelError as e:
        default_eff = {"agent": agent, "error": str(e)}

    auto_eff: dict[str, Any] = {}
    for name, (spec, parsed, parse_error) in parsed_automations.items():
        if parse_error is not None or parsed is None:
            auto_eff[name] = {"default": {"agent": agent, "error": parse_error or "invalid automation config"}}
            continue
        try:
            override_spec = spec.override_for(parsed, agent, None)
            res = resolve_worker_model(
                agent,
                bot_home=bot_home,
                bots_root=real_root,
                override=override_spec,
                check_quota=False,
            )
            win_spec = _winning_spec_dict(res.source, agent, global_agents, bot_agents, override_spec)
            item: dict[str, Any] = {"default": _resolved_to_effective(res, win_spec)}
        except WorkerModelError as e:
            item = {"default": {"agent": agent, "error": str(e)}}
        if spec.supports_by_event:
            by_event: dict[str, Any] = {}
            for ev in spec.supported_events:
                try:
                    ev_override = spec.override_for(parsed, agent, ev)
                    ev_res = resolve_worker_model(
                        agent,
                        bot_home=bot_home,
                        bots_root=real_root,
                        override=ev_override,
                        check_quota=False,
                    )
                    ev_win_spec = _winning_spec_dict(ev_res.source, agent, global_agents, bot_agents, ev_override)
                    by_event[ev] = _resolved_to_effective(ev_res, ev_win_spec)
                except WorkerModelError as e:
                    by_event[ev] = {"agent": agent, "error": str(e)}
            item["by_event"] = by_event
        auto_eff[name] = item

    return {"default": default_eff, "automations": auto_eff}


def build_snapshot(bots_root: str, *, orca_cmd: str, skip_catalog: bool) -> dict[str, Any]:
    real_root = os.path.realpath(bots_root)
    global_path = os.path.join(real_root, GLOBAL_CONFIG_REL)
    global_state = _read_worker_models_state(real_root, global_path)

    bots: list[dict[str, Any]] = []
    catalog_agents: list[str] = list(DEFAULT_CATALOG_AGENTS)

    if os.path.isdir(real_root):
        try:
            entries = sorted(os.listdir(real_root))
        except OSError:
            entries = []
        for entry_name in entries:
            if entry_name == "_orca":
                continue
            bot_dir = os.path.join(real_root, entry_name)
            if not is_within_root(real_root, bot_dir) or not os.path.isdir(bot_dir):
                continue
            if not os.path.lexists(os.path.join(bot_dir, BOT_JSON_REL)):
                continue
            real_bot_dir = os.path.realpath(bot_dir)
            bot_name, agent, agent_error = _read_bot_json(real_root, real_bot_dir)
            if agent and agent not in catalog_agents:
                catalog_agents.append(agent)
            bot_wm = _read_worker_models_state(real_root, os.path.join(real_bot_dir, BOT_CONFIG_REL))

            automations: list[dict[str, Any]] = []
            parsed_automations: dict[str, tuple[AutomationSpec, Any, Optional[str]]] = {}
            auto_dir = os.path.join(real_bot_dir, AUTOMATIONS_REL)
            if is_within_root(real_root, auto_dir) and os.path.isdir(auto_dir):
                try:
                    auto_files = sorted(os.listdir(auto_dir))
                except OSError:
                    auto_files = []
                for fname in auto_files:
                    if not fname.endswith(".yaml"):
                        continue
                    fpath = os.path.join(auto_dir, fname)
                    if os.path.isdir(fpath) and not os.path.islink(fpath):
                        continue
                    auto_entry, parsed = _read_automation_entry(real_root, fpath, real_bot_dir)
                    automations.append(auto_entry)
                    if auto_entry["supportsWorkerModels"]:
                        parsed_automations[auto_entry["name"]] = (
                            AUTOMATION_SPECS[auto_entry["name"]],
                            parsed,
                            auto_entry["error"],
                        )

            effective = _build_effective_for_bot(
                agent,
                agent_error,
                real_bot_dir,
                real_root,
                global_state["agents"],
                bot_wm["agents"],
                parsed_automations,
            )
            bot_record: dict[str, Any] = {
                "dirName": entry_name,
                "name": bot_name or entry_name,
                "agent": agent,
                "workerModels": bot_wm,
                "automations": automations,
                "effective": effective,
            }
            if agent_error is not None:
                bot_record["agentError"] = agent_error
            bots.append(bot_record)

    catalog: dict[str, Any] = {}
    if not skip_catalog:
        for agent in catalog_agents:
            catalog[agent] = fetch_agent_catalog(orca_cmd, agent)

    return {
        "ok": True,
        "botsRoot": real_root,
        "globalWorkerModels": global_state,
        "bots": bots,
        "catalog": catalog,
    }
