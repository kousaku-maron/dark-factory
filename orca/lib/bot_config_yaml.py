"""YAML text of Bot Config: it sets one key, or the whole worker_models block, in the text of an automation's config and
keeps every other line with its comments. It also renders a worker-models.yaml.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from automation_settings import SettingFieldSpec
from bot_config_errors import ApiError
from worker_model import ModelSpec

_SAFE_SCALAR_RE = re.compile(r"^[A-Za-z0-9._/@+-]+$")
_WORKER_MODELS_TOP_KEY_RE = re.compile(r"^worker_models:(?:[ \t]+.*)?$")
_KEY_LINE_RE = re.compile(r"^([^\"'#:][^:]*):(?:[ \t]+(.*))?$")


def _format_scalar(value: str) -> str:
    if _SAFE_SCALAR_RE.fullmatch(value) and not value.startswith("-"):
        return value
    return json.dumps(value, ensure_ascii=False)


def _render_model_spec_lines(agent: str, spec: ModelSpec, indent: str = "") -> list[str]:
    lines = [f"{indent}{agent}:", f"{indent}  model: {_format_scalar(spec.model)}"]
    if spec.effort is not None:
        lines.append(f"{indent}  effort: {_format_scalar(spec.effort)}")
    if spec.fallbacks:
        lines.append(f"{indent}  fallbacks:")
        for fb in spec.fallbacks:
            lines.append(f"{indent}    - {_format_scalar(fb)}")
    if spec.min_remaining_percent is not None:
        lines.append(f"{indent}  min_remaining_percent: {spec.min_remaining_percent}")
    return lines


def _render_agent_entries(agents: dict[str, ModelSpec], indent: str = "") -> list[str]:
    lines: list[str] = []
    for agent in sorted(agents):
        lines.extend(_render_model_spec_lines(agent, agents[agent], indent=indent))
    return lines


def render_worker_models_file(agents: dict[str, ModelSpec]) -> str:
    if not agents:
        return ""
    blocks = ["\n".join(_render_model_spec_lines(agent, agents[agent])) for agent in sorted(agents)]
    return "\n\n".join(blocks) + "\n"


def _render_automation_worker_models_block(
    default_specs: dict[str, ModelSpec],
    by_event_specs: dict[str, dict[str, ModelSpec]],
    newline: str,
) -> list[str]:
    lines = ["worker_models:"]
    if default_specs:
        lines.append("  default:")
        lines.extend(_render_agent_entries(default_specs, indent="    "))
    non_empty_events = {ev: specs for ev, specs in by_event_specs.items() if specs}
    if non_empty_events:
        lines.append("  by_event:")
        for ev in sorted(non_empty_events):
            lines.append(f"    {ev}:")
            lines.extend(_render_agent_entries(non_empty_events[ev], indent="      "))
    return [line + newline for line in lines]


def _find_worker_models_block(lines: list[str]) -> Optional[tuple[int, int]]:
    """Finds (start, end) line slice of top-level `worker_models:` block, excluding trailing blanks/comments."""
    for i, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if _WORKER_MODELS_TOP_KEY_RE.match(stripped):
            end = i + 1
            j = i + 1
            while j < len(lines):
                body = lines[j].rstrip("\r\n")
                if not body.strip():
                    j += 1
                    continue
                if body[0] in (" ", "\t"):
                    end = j + 1
                    j += 1
                    continue
                break
            return i, end
    return None


def _split_line_comment(raw_no_eol: str) -> tuple[str, str]:
    """Splits a line (without EOL) into (body_without_trailing_ws, trailing_ws_and_comment)."""
    quote: Optional[str] = None
    flow = False
    for i, c in enumerate(raw_no_eol):
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'" and (i == 0 or raw_no_eol[i - 1] in " \t:-" or (flow and raw_no_eol[i - 1] in "[,")):
            quote = c
        elif c == "[" and i > 0 and raw_no_eol[i - 1] in " \t":
            flow = True
        elif c == "#" and (i == 0 or raw_no_eol[i - 1] in " \t"):
            body = raw_no_eol[:i].rstrip(" \t")
            return body, raw_no_eol[len(body):]
    body = raw_no_eol.rstrip(" \t")
    return body, raw_no_eol[len(body):]


def _is_blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _line_indent(line: str) -> int:
    body = line.rstrip("\r\n")
    return len(body) - len(body.lstrip(" "))


def _parse_key_line(line: str) -> Optional[tuple[int, str, str, str]]:
    raw = line.rstrip("\r\n")
    body, trailing = _split_line_comment(raw)
    if not body.strip():
        return None
    indent = len(body) - len(body.lstrip(" "))
    content = body[indent:]
    if content == "-" or content.startswith("- ") or content.startswith("\t"):
        return None
    m = _KEY_LINE_RE.match(content)
    if not m:
        return None
    return indent, m.group(1).strip(), (m.group(2) or "").strip(), trailing


def _find_block_children(
    lines: list[str],
    start: int,
    end: int,
    parent_indent: int,
    target_key: str,
) -> tuple[Optional[tuple[int, int, int, str, str]], int, int]:
    """Scans mapping lines [start, end) for `target_key`.

    Returns (found_or_none, child_indent, content_end) where found_or_none is
    (key_idx, val_end, key_indent, rest, trailing_ws_and_comment).
    """
    child_indent: Optional[int] = None
    content_end = start
    found: Optional[tuple[int, int, int, str, str]] = None
    i = start
    while i < end:
        line = lines[i]
        if _is_blank_or_comment(line):
            i += 1
            continue
        ind = _line_indent(line)
        if ind <= parent_indent:
            break
        if child_indent is None:
            child_indent = ind
        if ind > child_indent:
            content_end = i + 1
            i += 1
            continue
        parsed = _parse_key_line(line)
        val_end = i + 1
        j = i + 1
        while j < end:
            if _is_blank_or_comment(lines[j]):
                j += 1
                continue
            if _line_indent(lines[j]) > ind:
                val_end = j + 1
                j += 1
                continue
            break
        content_end = max(content_end, val_end)
        if found is None and parsed is not None and parsed[1] == target_key:
            found = (i, val_end, ind, parsed[2], parsed[3])
        i = j
    return found, (child_indent if child_indent is not None else parent_indent + 2), content_end


def _render_setting_value(field: SettingFieldSpec, value: Any) -> tuple[Optional[str], Optional[list[str]]]:
    if field.field_type == "bool":
        raw = "true" if value else "false"
        return (f'"{raw}"' if field.quote_bool else raw), None
    if field.field_type == "number":
        return (json.dumps(str(value)) if field.quote_number else str(value)), None
    if field.field_type in ("enum", "string"):
        if value == "":
            return '""', None
        if field.quote_string:
            return json.dumps(value, ensure_ascii=False), None
        return _format_scalar(value), None
    if field.field_type == "string_list":
        if not value:
            return "[]", None
        items = [
            json.dumps(item, ensure_ascii=False) if field.quote_string else _format_scalar(item)
            for item in value
        ]
        return None, items
    raise ApiError("validation_error", f"{field.key}: unsupported field type {field.field_type!r}")


def _build_entry_lines(
    key: str,
    indent: int,
    inline_val: Optional[str],
    list_items: Optional[list[str]],
    trailing: str,
    newline: str,
) -> list[str]:
    pad = " " * indent
    if inline_val is not None:
        return [f"{pad}{key}: {inline_val}{trailing}{newline}"]
    out = [f"{pad}{key}:{trailing}{newline}"]
    for item in list_items or []:
        out.append(f"{pad}  - {item}{newline}")
    return out


def _build_map_entry_lines(
    key: str,
    indent: int,
    map_items: list[tuple[str, int]],
    trailing: str,
    newline: str,
) -> list[str]:
    pad = " " * indent
    out = [f"{pad}{key}:{trailing}{newline}"]
    for item_key, item_val in map_items:
        out.append(f"{pad}  {item_key}: {item_val}{newline}")
    return out


def _ensure_trailing_newline(lines: list[str], idx: int, newline: str) -> None:
    if 0 < idx <= len(lines) and not lines[idx - 1].endswith(("\n", "\r\n")):
        lines[idx - 1] = lines[idx - 1] + newline


def set_yaml_path(
    text: str,
    field: SettingFieldSpec,
    value: Any,
) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    path = field.path()
    is_int_map = field.field_type == "int_map"
    map_items: list[tuple[str, int]] = (
        [(k, value[k]) for k in sorted(value)] if is_int_map else []
    )
    inline_val: Optional[str] = None
    list_items: Optional[list[str]] = None
    if not is_int_map:
        inline_val, list_items = _render_setting_value(field, value)
    removes_key = not value and (is_int_map or field.empty_removes_key or field.inherits is not None)

    start, end, parent_indent = 0, len(lines), -1
    depth = 0
    while depth < len(path):
        segment = path[depth]
        found, child_indent, content_end = _find_block_children(lines, start, end, parent_indent, segment)
        is_leaf = depth == len(path) - 1
        if found is None:
            if removes_key:
                return text
            new_lines: list[str] = []
            cur_indent = child_indent
            for missing_key in path[depth:-1]:
                new_lines.append(f"{' ' * cur_indent}{missing_key}:{newline}")
                cur_indent += 2
            if is_int_map:
                new_lines.extend(_build_map_entry_lines(path[-1], cur_indent, map_items, "", newline))
            else:
                new_lines.extend(_build_entry_lines(path[-1], cur_indent, inline_val, list_items, "", newline))

            if depth == 0:
                wm_block = _find_worker_models_block(lines)
                if wm_block is not None:
                    insert_at = wm_block[0]
                    while insert_at > 0 and not lines[insert_at - 1].strip():
                        insert_at -= 1
                    _ensure_trailing_newline(lines, insert_at, newline)
                    prefix = [newline] if insert_at > 0 and lines[insert_at - 1].strip() else []
                    return "".join(lines[:insert_at] + prefix + new_lines + [newline] + lines[wm_block[0]:])
                insert_at = len(lines)
                _ensure_trailing_newline(lines, insert_at, newline)
                prefix = [newline] if insert_at > 0 and lines[insert_at - 1].strip() else []
                return "".join(lines + prefix + new_lines)

            _ensure_trailing_newline(lines, content_end, newline)
            return "".join(lines[:content_end] + new_lines + lines[content_end:])

        key_idx, val_end, key_indent, rest, trailing = found
        if is_leaf:
            if removes_key and field.inherits:
                replacement = [f"{' ' * key_indent}{trailing.strip()}{newline}"] if trailing.strip() else []
            elif removes_key:
                replacement = [f"{' ' * key_indent}{segment}:{trailing}{newline}"] if trailing else []
            elif is_int_map:
                replacement = _build_map_entry_lines(segment, key_indent, map_items, trailing, newline)
            else:
                replacement = _build_entry_lines(segment, key_indent, inline_val, list_items, trailing, newline)
            return "".join(lines[:key_idx] + replacement + lines[val_end:])

        if rest:
            raise ApiError(
                "validation_error",
                f"{'.'.join(path[:depth + 1])}: must be a mapping",
            )
        start, end, parent_indent = key_idx + 1, val_end, key_indent
        depth += 1

    return text


def comment_out_section(text: str, key: str) -> str:
    """The text with the top-level key and all under it as comments, which taking "# " off the lines undoes."""
    lines = text.splitlines(keepends=True)
    found, _, _ = _find_block_children(lines, 0, len(lines), -1, key)
    if found is None:
        return text
    start, end = found[:2]
    return "".join(lines[:start] + [f"# {line}" if line.strip() else line for line in lines[start:end]] + lines[end:])


def patch_automation_worker_models(
    original_text: str,
    default_specs: dict[str, ModelSpec],
    by_event_specs: dict[str, dict[str, ModelSpec]],
) -> str:
    newline = "\r\n" if "\r\n" in original_text else "\n"
    lines = original_text.splitlines(keepends=True)
    has_content = bool(default_specs) or any(by_event_specs.values())
    found = _find_worker_models_block(lines)

    if not has_content:
        if found is None:
            return original_text
        start, end = found
        # Drop trailing blank lines immediately before a deleted EOF block, or collapse double blank lines.
        if end == len(lines):
            while start > 0 and not lines[start - 1].strip():
                start -= 1
            new_lines = lines[:start]
        else:
            if start > 0 and not lines[start - 1].strip() and not lines[end].strip():
                end += 1
            new_lines = lines[:start] + lines[end:]
        return "".join(new_lines)

    block_lines = _render_automation_worker_models_block(default_specs, by_event_specs, newline)
    if found is not None:
        start, end = found
        return "".join(lines[:start] + block_lines + lines[end:])

    if not lines:
        return "".join(block_lines)
    prefix = list(lines)
    if not prefix[-1].endswith(("\n", "\r\n")):
        prefix[-1] = prefix[-1] + newline
    if prefix[-1].strip():
        prefix.append(newline)
    return "".join(prefix + block_lines)
