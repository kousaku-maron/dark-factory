"""One edit from the panel, checked and turned into the next text of its file, with the diff. It saves nothing."""
from __future__ import annotations

import difflib
import os
import re
import tempfile
from typing import Any, Optional

from automation_settings import AutomationSettingsSpec, SettingsError
from bot_config_automations import AUTOMATIONS_REL, AUTOMATION_SETTINGS_SPECS, AUTOMATION_SPECS, AutomationSpec
from bot_config_errors import ApiError
from bot_config_files import ensure_within_root, read_file_bytes, sha256_bytes
from bot_config_settings import patch_automation_settings, validate_settings_patch
from bot_config_worker_models import parse_agent_specs_payload
from bot_config_yaml import patch_automation_worker_models, render_worker_models_file
from worker_model import (
    BOT_CONFIG_REL,
    BOT_JSON_REL,
    GLOBAL_CONFIG_REL,
    ModelSpec,
    WorkerModelError,
    load_worker_models,
)
from yaml_subset import YamlError, parse_yaml

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_safe_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ApiError("validation_error", f"{label}: must be a non-empty string")
    if value in (".", "..") or "/" in value or "\\" in value or "\x00" in value:
        raise ApiError("validation_error", f"{label}: invalid path segment {value!r}")
    return value


def _parse_expected_sha(payload: dict[str, Any]) -> Optional[str]:
    if "expectedSha256" not in payload:
        raise ApiError("validation_error", "payload is missing required key 'expectedSha256'")
    val = payload["expectedSha256"]
    if val is None:
        return None
    if not isinstance(val, str) or not _SHA256_RE.fullmatch(val):
        raise ApiError("validation_error", "expectedSha256 must be a 64-character lowercase hex SHA-256 or null")
    return val


def _resolve_target_path(
    real_root: str,
    target: Any,
) -> tuple[str, dict[str, str], Optional[AutomationSpec], Optional[AutomationSettingsSpec]]:
    if not isinstance(target, dict):
        raise ApiError("validation_error", "payload.target must be an object")
    kind = target.get("kind")
    if kind == "global_worker_models":
        path = ensure_within_root(real_root, os.path.join(real_root, GLOBAL_CONFIG_REL), "global_worker_models")
        return path, {"kind": kind}, None, None

    if kind == "bot_worker_models":
        bot_dir = _validate_safe_name(target.get("botDir"), "target.botDir")
        if bot_dir == "_orca":
            raise ApiError("validation_error", "target.botDir: '_orca' is reserved")
        bot_path = ensure_within_root(real_root, os.path.join(real_root, bot_dir), "target.botDir")
        if not os.path.isdir(bot_path):
            raise ApiError("validation_error", f"bot directory does not exist: {bot_dir}")
        if not os.path.lexists(os.path.join(bot_path, BOT_JSON_REL)):
            raise ApiError("validation_error", f"bot.json does not exist in: {bot_dir}")
        path = ensure_within_root(real_root, os.path.join(bot_path, BOT_CONFIG_REL), "bot_worker_models")
        return path, {"kind": kind, "botDir": bot_dir}, None, None

    if kind == "automation_worker_models":
        bot_dir = _validate_safe_name(target.get("botDir"), "target.botDir")
        if bot_dir == "_orca":
            raise ApiError("validation_error", "target.botDir: '_orca' is reserved")
        auto_name = _validate_safe_name(target.get("automation"), "target.automation")
        spec = AUTOMATION_SPECS.get(auto_name)
        if spec is None:
            raise ApiError(
                "validation_error",
                f"target.automation: {auto_name!r} does not support worker_models editing "
                f"(supported: {', '.join(sorted(AUTOMATION_SPECS))})",
            )
        bot_path = ensure_within_root(real_root, os.path.join(real_root, bot_dir), "target.botDir")
        if not os.path.isdir(bot_path):
            raise ApiError("validation_error", f"bot directory does not exist: {bot_dir}")
        auto_path = ensure_within_root(
            real_root,
            os.path.join(bot_path, AUTOMATIONS_REL, f"{auto_name}.yaml"),
            "automation_worker_models",
        )
        return auto_path, {"kind": kind, "botDir": bot_dir, "automation": auto_name}, spec, None

    if kind == "automation_settings":
        bot_dir = _validate_safe_name(target.get("botDir"), "target.botDir")
        if bot_dir == "_orca":
            raise ApiError("validation_error", "target.botDir: '_orca' is reserved")
        auto_name = _validate_safe_name(target.get("automation"), "target.automation")
        settings_spec = AUTOMATION_SETTINGS_SPECS.get(auto_name)
        if settings_spec is None:
            raise ApiError(
                "validation_error",
                f"target.automation: {auto_name!r} does not support settings editing "
                f"(supported: {', '.join(sorted(AUTOMATION_SETTINGS_SPECS))})",
            )
        bot_path = ensure_within_root(real_root, os.path.join(real_root, bot_dir), "target.botDir")
        if not os.path.isdir(bot_path):
            raise ApiError("validation_error", f"bot directory does not exist: {bot_dir}")
        auto_path = ensure_within_root(
            real_root,
            os.path.join(bot_path, AUTOMATIONS_REL, f"{auto_name}.yaml"),
            "automation_settings",
        )
        return auto_path, {"kind": kind, "botDir": bot_dir, "automation": auto_name}, None, settings_spec

    raise ApiError("validation_error", f"target.kind: unsupported kind {kind!r}")


def _validate_worker_models_file_text(text: str, label: str) -> None:
    if not text.strip():
        return
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = os.path.join(tmpdir, "worker-models.yaml")
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            load_worker_models(tmp_path)
        except WorkerModelError as e:
            msg = str(e).replace(tmp_path, label)
            raise ApiError("validation_error", msg) from None


def _validate_automation_file_text(text: str, spec: AutomationSpec, label: str) -> None:
    try:
        parsed = parse_yaml(text)
    except YamlError as e:
        raise ApiError("validation_error", f"{label}: {e}") from None
    spec.parse_raw(parsed.get("worker_models"))


def _make_diff(old_text: Optional[str], new_text: Optional[str], display_path: str) -> str:
    from_file = "/dev/null" if old_text is None else f"a/{display_path}"
    to_file = "/dev/null" if new_text is None else f"b/{display_path}"
    old_lines = [] if old_text is None else old_text.splitlines(keepends=True)
    new_lines = [] if new_text is None else new_text.splitlines(keepends=True)
    return "".join(difflib.unified_diff(old_lines, new_lines, fromfile=from_file, tofile=to_file))


def prepare_edit(
    real_root: str,
    payload: dict[str, Any],
) -> tuple[str, dict[str, str], str, Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Validates payload, checks optimistic lock, generates and validates next content.

    Returns (target_path, normalized_target, action, prev_sha, next_sha, diff, new_text).
    """
    expected_sha = _parse_expected_sha(payload)
    target_path, norm_target, auto_spec, settings_spec = _resolve_target_path(real_root, payload.get("target"))

    exists, raw_bytes, read_err = read_file_bytes(target_path)
    if read_err is not None:
        raise ApiError("validation_error", read_err)
    prev_sha = sha256_bytes(raw_bytes) if exists and raw_bytes is not None else None

    if prev_sha != expected_sha:
        raise ApiError(
            "conflict",
            "file changed on disk since snapshot was loaded",
            {"expectedSha256": expected_sha, "currentSha256": prev_sha, "path": target_path},
        )

    old_text: Optional[str] = None
    if exists and raw_bytes is not None:
        try:
            old_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ApiError("validation_error", f"{target_path}: cannot decode UTF-8: {e}") from None

    kind = norm_target["kind"]
    rel_display = os.path.relpath(target_path, real_root)

    if kind in ("global_worker_models", "bot_worker_models"):
        if "agents" not in payload:
            raise ApiError("validation_error", "payload is missing required key 'agents'")
        specs = parse_agent_specs_payload(payload["agents"], "agents")
        delete_when_empty = payload.get("deleteWhenEmpty", False)
        if not isinstance(delete_when_empty, bool):
            raise ApiError("validation_error", "deleteWhenEmpty must be a boolean")
        if not specs and kind == "bot_worker_models" and delete_when_empty:
            new_text: Optional[str] = None
        else:
            new_text = render_worker_models_file(specs)
            _validate_worker_models_file_text(new_text, target_path)
    elif kind == "automation_settings":
        assert settings_spec is not None
        if not exists or old_text is None:
            raise ApiError("validation_error", f"automation config does not exist: {target_path}")
        try:
            parse_yaml(old_text)
        except YamlError as e:
            raise ApiError("validation_error", f"{target_path}: {e}") from None
        patch = validate_settings_patch(settings_spec, payload.get("patch"))
        new_text = patch_automation_settings(old_text, settings_spec, patch)
        bot_path = ensure_within_root(real_root, os.path.join(real_root, norm_target["botDir"]), "target.botDir")
        try:
            settings_spec.read_config(new_text, bot_path, target_path)
        except SettingsError as e:
            raise ApiError("validation_error", str(e)) from None
    else:
        assert auto_spec is not None
        if not exists or old_text is None:
            raise ApiError("validation_error", f"automation config does not exist: {target_path}")
        raw_wm = payload.get("workerModels")
        if raw_wm is None:
            default_specs: dict[str, ModelSpec] = {}
            by_event_specs: dict[str, dict[str, ModelSpec]] = {}
        elif not isinstance(raw_wm, dict):
            raise ApiError("validation_error", "workerModels must be an object or null")
        else:
            allowed_keys = ("default", "by_event") if auto_spec.supports_by_event else ("default",)
            unknown = sorted(k for k in raw_wm if k not in allowed_keys)
            if unknown:
                raise ApiError(
                    "validation_error",
                    f"workerModels: unknown keys {unknown}; allowed keys are {list(allowed_keys)}",
                )
            default_specs = parse_agent_specs_payload(raw_wm.get("default"), "workerModels.default")
            by_event_specs = {}
            raw_by_event = raw_wm.get("by_event")
            if raw_by_event is not None:
                if not isinstance(raw_by_event, dict):
                    raise ApiError("validation_error", "workerModels.by_event must be a mapping")
                for event_name, raw_agents in raw_by_event.items():
                    if event_name not in auto_spec.supported_events:
                        raise ApiError(
                            "validation_error",
                            f"workerModels.by_event.{event_name}: unknown event; "
                            f"allowed events are {list(auto_spec.supported_events)}",
                        )
                    parsed_ev = parse_agent_specs_payload(raw_agents, f"workerModels.by_event.{event_name}")
                    if parsed_ev:
                        by_event_specs[event_name] = parsed_ev
        new_text = patch_automation_worker_models(old_text, default_specs, by_event_specs)
        _validate_automation_file_text(new_text, auto_spec, target_path)

    next_sha = sha256_bytes(new_text.encode("utf-8")) if new_text is not None else None
    if new_text is None:
        action = "delete" if exists else "noop"
    elif exists and new_text == old_text:
        action = "noop"
    else:
        action = "write"
    diff = _make_diff(old_text, new_text if action != "delete" else None, rel_display)
    return target_path, norm_target, action, prev_sha, next_sha, diff, new_text
