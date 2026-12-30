"""An automation's settings: read from its parsed config, checked in a patch from the panel, and patched into the text
of its config.
"""
from __future__ import annotations

import re
from typing import Any

from automation_settings import AutomationSettingsSpec, SettingFieldSpec
from bot_config_errors import ApiError
from bot_config_yaml import comment_out_section, set_yaml_path
from yaml_subset import parse_yaml


def _read_yaml_path(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    cur: Any = data
    for segment in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(segment)
    return cur


def _coerce_setting_from_yaml(field: SettingFieldSpec, raw: Any) -> Any:
    if field.field_type == "bool":
        if raw is None or raw == "":
            return bool(field.default)
        text = str(raw).strip().lower()
        if text in ("true", "yes"):
            return True
        if text in ("false", "no"):
            return False
        return str(raw)
    if field.field_type == "number":
        if raw is None or raw == "":
            return field.default
        if isinstance(raw, str) and raw.isdigit():
            return int(raw)
        return raw
    if field.field_type == "enum":
        if raw is None or raw == "":
            return field.default
        return str(raw)
    if field.field_type == "string":
        if raw is None:
            return field.default
        return str(raw)
    if field.field_type == "string_list":
        if raw is None:
            return list(field.default)
        if isinstance(raw, list):
            items = [str(v) for v in raw if v is not None]
            if not items and field.empty_list_as_default:
                return list(field.default)
            return items
        return list(field.default)
    if field.field_type == "int_map":
        if not isinstance(raw, dict):
            return dict(field.default)
        out: dict[str, Any] = {}
        for raw_key, raw_val in raw.items():
            key_str = str(raw_key)
            if field.normalize_key is not None and (not field.key_pattern or re.fullmatch(field.key_pattern, key_str)):
                norm_key = field.normalize_key(key_str)
            else:
                norm_key = key_str
            dest_key = norm_key if norm_key not in out else key_str
            if isinstance(raw_val, str) and raw_val.isdigit():
                out[dest_key] = int(raw_val)
            else:
                out[dest_key] = raw_val
        return out
    return raw


def extract_automation_settings(data: dict[str, Any], spec: AutomationSettingsSpec) -> tuple[dict[str, Any], list[str]]:
    settings: dict[str, Any] = {}
    explicit_keys: list[str] = []
    for field in spec.fields:
        raw = _read_yaml_path(data, field.path())
        section = field.path()[0]
        if raw is None and section in spec.exhaustive_sections and isinstance(data.get(section), dict):
            raw = False
        if raw is not None and raw != "":
            explicit_keys.append(field.key)
        elif field.inherits:
            raw = _read_yaml_path(data, tuple(field.inherits.split(".")))
        settings[field.key] = _coerce_setting_from_yaml(field, raw)
    return settings, explicit_keys


def validate_settings_patch(spec: AutomationSettingsSpec, raw_patch: Any) -> dict[str, Any]:
    if not isinstance(raw_patch, dict) or not raw_patch:
        raise ApiError("validation_error", "patch must be a non-empty object")
    field_map = spec.field_map()
    validated: dict[str, Any] = {}
    for key, value in raw_patch.items():
        field = field_map.get(key)
        if field is None:
            raise ApiError("validation_error", f"patch.{key}: unknown setting key for {spec.name}")
        if field.field_type == "bool":
            if not isinstance(value, bool):
                raise ApiError("validation_error", f"patch.{key}: must be a boolean")
            validated[key] = value
        elif field.field_type == "enum":
            if not isinstance(value, str):
                raise ApiError("validation_error", f"patch.{key}: must be a string")
            unset = value == "" and field.inherits is not None
            if not unset and value not in field.options and not (
                field.extra_pattern and re.fullmatch(field.extra_pattern, value)
            ):
                allowed = ", ".join(field.options)
                extra_note = f" or match {field.extra_pattern}" if field.extra_pattern else ""
                raise ApiError("validation_error", f"patch.{key}: {value!r} must be one of {allowed}{extra_note}")
            validated[key] = value
        elif field.field_type == "number":
            if not isinstance(value, int) or isinstance(value, bool):
                raise ApiError("validation_error", f"patch.{key}: must be an integer")
            if field.min_value is not None and value < field.min_value:
                raise ApiError("validation_error", f"patch.{key}: must be >= {field.min_value}")
            validated[key] = value
        elif field.field_type == "string":
            if not isinstance(value, str):
                raise ApiError("validation_error", f"patch.{key}: must be a string")
            if field.required and not value.strip():
                raise ApiError("validation_error", f"patch.{key}: cannot be empty")
            if value and field.pattern and not re.fullmatch(field.pattern, value):
                raise ApiError("validation_error", f"patch.{key}: {value!r} does not match {field.pattern}")
            validated[key] = value
        elif field.field_type == "string_list":
            if not isinstance(value, list) or not all(isinstance(v, str) and bool(v) for v in value):
                raise ApiError("validation_error", f"patch.{key}: must be a list of non-empty strings")
            if field.required and not value:
                raise ApiError("validation_error", f"patch.{key}: list cannot be empty")
            if field.item_pattern:
                for item in value:
                    if not re.fullmatch(field.item_pattern, item):
                        raise ApiError("validation_error", f"patch.{key}: {item!r} does not match {field.item_pattern}")
            validated[key] = list(value)
        elif field.field_type == "int_map":
            if not isinstance(value, dict):
                raise ApiError("validation_error", f"patch.{key}: must be an object mapping keys to integers")
            normalized_map: dict[str, int] = {}
            seen_keys: dict[str, str] = {}
            for raw_item_key, raw_item_val in value.items():
                where = f"patch.{key}.{raw_item_key}"
                if not isinstance(raw_item_key, str) or not raw_item_key:
                    raise ApiError("validation_error", f"{where}: key must be a non-empty string")
                if field.key_pattern and not re.fullmatch(field.key_pattern, raw_item_key):
                    raise ApiError("validation_error", f"{where}: {raw_item_key!r} does not match {field.key_pattern}")
                norm_key = field.normalize_key(raw_item_key) if field.normalize_key else raw_item_key
                if norm_key in seen_keys:
                    raise ApiError(
                        "validation_error",
                        f"{where}: duplicate key {norm_key!r} (conflicts with {seen_keys[norm_key]!r})",
                    )
                if not isinstance(raw_item_val, int) or isinstance(raw_item_val, bool):
                    raise ApiError("validation_error", f"{where}: must be an integer")
                if field.min_value is not None and raw_item_val < field.min_value:
                    raise ApiError("validation_error", f"{where}: must be >= {field.min_value}")
                seen_keys[norm_key] = raw_item_key
                normalized_map[norm_key] = raw_item_val
            validated[key] = normalized_map
    return validated


def patch_automation_settings(
    original_text: str,
    spec: AutomationSettingsSpec,
    patch: dict[str, Any],
) -> str:
    field_map = spec.field_map()
    data = parse_yaml(original_text)
    for section in spec.exhaustive_sections:
        keys = [field.key for field in spec.fields if field.path()[0] == section]
        if not isinstance(data.get(section), dict) and any(key in patch for key in keys):
            patch = {**{key: field_map[key].default for key in keys}, **patch}
    updated = original_text
    for key, value in patch.items():
        field = field_map[key]
        updated = set_yaml_path(updated, field, value)
        if field.comments_out:
            for section in field.comments_out.get(value, ()):
                updated = comment_out_section(updated, section)
    return updated
