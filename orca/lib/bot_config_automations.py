"""What Bot Config knows of each automation, by name, from the settings.py files that automation_settings.py finds: its
settings and, when it takes worker_models, how to read them.
"""
from __future__ import annotations

import dataclasses
import os
from typing import Any, Callable, Optional

from automation_settings import AutomationSettingsSpec, WorkerModelsSpec, load_automation_settings
from bot_config_errors import ApiError
from bot_config_worker_models import specs_map_to_dict
from worker_model import ModelSpec

AUTOMATIONS_REL = os.path.join("config", "automations")


@dataclasses.dataclass(frozen=True)
class AutomationSpec:
    name: str
    supports_by_event: bool
    supported_events: tuple[str, ...]
    parse_raw: Callable[[Any], Any]
    to_dict: Callable[[Any], dict[str, Any]]
    override_for: Callable[[Any, str, Optional[str]], Optional[ModelSpec]]


def _worker_models_parser(parse_fn: Callable[[Any, list[str]], Any]) -> Callable[[Any], Any]:
    def _parse(value: Any) -> Any:
        problems: list[str] = []
        parsed = parse_fn(value, problems)
        if problems:
            raise ApiError("validation_error", "; ".join(problems))
        return parsed
    return _parse


def _worker_models_spec(name: str, worker_models: WorkerModelsSpec) -> AutomationSpec:
    if not worker_models.events:
        return AutomationSpec(
            name=name,
            supports_by_event=False,
            supported_events=(),
            parse_raw=_worker_models_parser(worker_models.parse),
            to_dict=lambda parsed: {"default": specs_map_to_dict(parsed)},
            override_for=lambda parsed, agent, _event: parsed.get(agent),
        )
    return AutomationSpec(
        name=name,
        supports_by_event=True,
        supported_events=worker_models.events,
        parse_raw=_worker_models_parser(worker_models.parse),
        to_dict=lambda parsed: {
            "default": specs_map_to_dict(parsed.default),
            "by_event": {event: specs_map_to_dict(specs) for event, specs in parsed.by_event.items()},
        },
        override_for=lambda parsed, agent, event: parsed.override_for(agent, (event,) if event else ()),
    )


AUTOMATION_SETTINGS_SPECS: dict[str, AutomationSettingsSpec] = load_automation_settings()
AUTOMATION_SPECS: dict[str, AutomationSpec] = {
    name: _worker_models_spec(name, spec.worker_models)
    for name, spec in AUTOMATION_SETTINGS_SPECS.items()
    if spec.worker_models is not None
}
