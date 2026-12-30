"""Worker models as the panel's JSON has them: written from ModelSpec, and checked and read back into it."""
from __future__ import annotations

from typing import Any, Optional

from bot_config_errors import ApiError
from worker_model import (
    ModelSpec,
    WorkerModelError,
    parse_fallbacks,
    parse_min_remaining_percent,
    validate_fallback_fields,
)

NO_EFFORT_AGENTS = frozenset({"antigravity"})
_PAYLOAD_ENTRY_KEYS = ("model", "effort", "fallbacks", "minRemainingPercent")


def spec_to_dict(spec: ModelSpec) -> dict[str, Any]:
    out: dict[str, Any] = {"model": spec.model, "effort": spec.effort}
    if spec.fallbacks:
        out["fallbacks"] = list(spec.fallbacks)
    if spec.min_remaining_percent is not None:
        out["minRemainingPercent"] = spec.min_remaining_percent
    return out


def specs_map_to_dict(specs: dict[str, ModelSpec]) -> dict[str, dict[str, Any]]:
    return {agent: spec_to_dict(spec) for agent, spec in specs.items()}


def _validate_yaml_agent_id(agent: Any, where: str) -> str:
    if not isinstance(agent, str) or not agent or any(ch.isspace() for ch in agent):
        raise ApiError("validation_error", f"{where}: agent must be a non-empty string with no whitespace")
    if agent[0] in "\"'#:" or ":" in agent:
        raise ApiError("validation_error", f"{where}: agent {agent!r} contains characters unsupported by yaml_subset")
    return agent


def parse_agent_specs_payload(raw_agents: Any, where: str) -> dict[str, ModelSpec]:
    if raw_agents is None:
        return {}
    if not isinstance(raw_agents, dict):
        raise ApiError("validation_error", f"{where}: must be a mapping")
    specs: dict[str, ModelSpec] = {}
    for agent, entry in raw_agents.items():
        agent_where = f"{where}.{agent}"
        _validate_yaml_agent_id(agent, agent_where)
        if not isinstance(entry, dict):
            raise ApiError(
                "validation_error",
                f"{agent_where}: must be a mapping with keys {list(_PAYLOAD_ENTRY_KEYS)}",
            )
        unknown = sorted(k for k in entry if k not in _PAYLOAD_ENTRY_KEYS)
        if unknown:
            raise ApiError(
                "validation_error",
                f"{agent_where}: unknown keys {unknown}; allowed keys are {list(_PAYLOAD_ENTRY_KEYS)}",
            )
        if "model" not in entry:
            raise ApiError("validation_error", f"{agent_where}: missing required key 'model'")
        model = entry["model"]
        if not isinstance(model, str) or not model.strip():
            raise ApiError("validation_error", f"{agent_where}.model: must be a non-empty string")
        effort: Optional[str] = None
        if "effort" in entry and entry["effort"] is not None:
            raw_effort = entry["effort"]
            if not isinstance(raw_effort, str) or not raw_effort.strip():
                raise ApiError("validation_error", f"{agent_where}.effort: must be a non-empty string")
            if agent in NO_EFFORT_AGENTS:
                raise ApiError(
                    "validation_error",
                    f"{agent_where}.effort: agent {agent!r} does not accept --effort; encode effort in model ID instead",
                )
            effort = raw_effort
        fallbacks: tuple[str, ...] = ()
        min_remaining_percent: Optional[int] = None
        try:
            if "fallbacks" in entry and entry["fallbacks"] is not None:
                fallbacks = parse_fallbacks(entry["fallbacks"], f"{agent_where}.fallbacks")
            if "minRemainingPercent" in entry and entry["minRemainingPercent"] is not None:
                min_remaining_percent = parse_min_remaining_percent(
                    entry["minRemainingPercent"],
                    f"{agent_where}.minRemainingPercent",
                    allow_numeric_str=False,
                )
            validate_fallback_fields(agent, model, fallbacks, min_remaining_percent, agent_where)
        except WorkerModelError as e:
            raise ApiError("validation_error", str(e)) from None
        specs[agent] = ModelSpec(
            model=model,
            effort=effort,
            fallbacks=fallbacks,
            min_remaining_percent=min_remaining_percent,
        )
    return specs
