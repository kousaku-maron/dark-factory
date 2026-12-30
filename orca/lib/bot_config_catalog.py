"""The models each agent offers, from `orca agent models`, in the form the panel shows."""
from __future__ import annotations

import json
import subprocess
from typing import Any

from bot_config_worker_models import NO_EFFORT_AGENTS

DEFAULT_CATALOG_AGENTS = ("claude", "antigravity", "codex")
CATALOG_TIMEOUT_SECONDS = 20


def _normalize_catalog_models(agent: str, raw_models: list[Any]) -> tuple[bool, list[dict[str, Any]]]:
    supports_effort = agent not in NO_EFFORT_AGENTS
    models: list[dict[str, Any]] = []
    for raw in raw_models:
        if not isinstance(raw, dict):
            continue
        model_id = raw.get("id")
        if not isinstance(model_id, str) or not model_id:
            continue
        label = raw.get("label") if isinstance(raw.get("label"), str) and raw["label"] else model_id
        is_default = bool(raw.get("isDefault"))
        default_effort = raw.get("defaultEffort") if isinstance(raw.get("defaultEffort"), str) else None
        raw_efforts = raw.get("efforts") if isinstance(raw.get("efforts"), list) else []
        efforts = [
            {"value": e["value"], "label": e["label"] if isinstance(e.get("label"), str) and e["label"] else e["value"]}
            for e in raw_efforts
            if isinstance(e, dict) and isinstance(e.get("value"), str) and e["value"]
        ]
        if supports_effort:
            models.append({
                "id": model_id,
                "label": label,
                "isDefault": is_default,
                "efforts": efforts,
                "defaultEffort": default_effort,
            })
        elif efforts:
            for eff in efforts:
                models.append({
                    "id": f"{model_id}-{eff['value']}",
                    "label": f"{label} ({eff['label']})",
                    "isDefault": bool(is_default and eff["value"] == default_effort),
                    "efforts": [],
                    "defaultEffort": None,
                })
        else:
            models.append({
                "id": model_id,
                "label": label,
                "isDefault": is_default,
                "efforts": [],
                "defaultEffort": None,
            })
    return supports_effort, models


def fetch_agent_catalog(orca_cmd: str, agent: str) -> dict[str, Any]:
    cmd = [orca_cmd, "agent", "models", "--agent", agent, "--json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=CATALOG_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "error": f"failed to run {orca_cmd!r}: {e}"}
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return {"ok": False, "error": detail or f"{orca_cmd} exited {proc.returncode}"}
    try:
        envelope = json.loads(proc.stdout)
    except ValueError as e:
        return {"ok": False, "error": f"invalid JSON from {orca_cmd}: {e}"}
    if not isinstance(envelope, dict) or envelope.get("ok") is not True:
        err = envelope.get("error") if isinstance(envelope, dict) else None
        return {"ok": False, "error": str(err or f"unexpected response from {orca_cmd}")}
    result = envelope.get("result")
    raw_models = result.get("models") if isinstance(result, dict) else None
    if not isinstance(raw_models, list):
        return {"ok": False, "error": f"missing result.models from {orca_cmd}"}
    supports_effort, models = _normalize_catalog_models(agent, raw_models)
    return {
        "ok": True,
        "supportsEffort": supports_effort,
        "models": models,
    }
