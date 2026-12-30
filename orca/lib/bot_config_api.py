#!/usr/bin/env python3
"""JSON CLI backend for inspecting and safely editing Orca bot worker model and automation configs.

    bot_config_api.py snapshot [--bots-root DIR] [--orca-cmd CMD] [--skip-catalog] [--framed]
    bot_config_api.py preview  [--bots-root DIR] [--payload-file FILE | --payload-b64 B64] [--skip-catalog] [--framed]
    bot_config_api.py save     [--bots-root DIR] [--orca-cmd CMD] [--payload-file FILE | --payload-b64 B64] [--skip-catalog] [--framed]

snapshot returns every config with its SHA-256, the models it resolves to, and the model catalogs of `orca agent
models`. preview checks a payload and returns a unified diff. save checks it, replaces the file atomically, and
returns a new snapshot. The payload comes from --payload-file, --payload-b64, or stdin, and its `target.kind` is
one of these (paths are under --bots-root):

    global_worker_models      _orca/worker-models.yaml                        agents
    bot_worker_models         <botDir>/config/worker-models.yaml              agents, optional deleteWhenEmpty
    automation_worker_models  <botDir>/config/automations/<automation>.yaml   workerModels
    automation_settings       <botDir>/config/automations/<automation>.yaml   patch, keyed by dotted setting

Every payload also carries `expectedSha256`, null for a file that should not exist. When the file on disk differs, the
answer is `ok: false` with `code: "conflict"`. A save that changes the file compares it again under a lock, so of two
such saves that start from the same content only one is written. `code: "busy"` means that another save kept that
lock. A payload or a resulting YAML that fails a check gives `code: "validation_error"`. None of them writes anything.
The two automation_* kinds keep the comments and the keys an edit does not name. The two others rewrite the whole file
from `agents`, so comments, and agents left out, are lost.

--framed prints the JSON gzipped, as Base64 in lines of 76 characters between FRAME_BEGIN and FRAME_END, so it
survives a terminal.

Each automation brings its fields and its config parser in its own settings.py (automation_settings.py).
This file reads the arguments and the payload, has the edit saved, and prints the answer. The rest is in
the modules beside it whose names start with bot_config_.
Python standard library only.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import sys
from typing import Any, Optional

_LIB_DIR = os.path.dirname(os.path.realpath(__file__))
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

from bot_config_edit import prepare_edit  # noqa: E402
from bot_config_errors import BROKEN_TEXT, ApiError  # noqa: E402
from bot_config_files import delete_file, write_file  # noqa: E402
from bot_config_snapshot import build_snapshot  # noqa: E402

FRAME_BEGIN = "<<<ORCA_BOT_CONFIG_BEGIN>>>"
FRAME_END = "<<<ORCA_BOT_CONFIG_END>>>"


def _emit(payload: dict[str, Any], *, framed: bool) -> None:
    if framed:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        compressed = gzip.compress(raw, compresslevel=6, mtime=0)
        encoded = base64.encodebytes(compressed).decode("ascii")
        print(FRAME_BEGIN)
        print(encoded, end="")
        print(FRAME_END)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _resolve_bots_root(arg_value: Optional[str]) -> str:
    raw = arg_value or os.environ.get("ORCA_BOTS_ROOT") or os.path.join(os.path.expanduser("~"), ".orca", "bots")
    return os.path.realpath(os.path.abspath(raw))


def _resolve_orca_cmd(arg_value: Optional[str]) -> str:
    return arg_value or os.environ.get("ORCA_CLI_COMMAND") or "orca"


def _load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.payload_file and args.payload_b64:
        raise ApiError("validation_error", "pass at most one of --payload-file and --payload-b64")
    if args.payload_file:
        try:
            with open(args.payload_file, encoding="utf-8") as f:
                raw_text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise ApiError("validation_error", f"cannot read --payload-file: {e}") from None
    elif args.payload_b64 is not None:
        try:
            raw_text = base64.b64decode(args.payload_b64.encode("ascii"), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as e:
            raise ApiError("validation_error", f"invalid --payload-b64: {e}") from None
    else:
        raw_text = sys.stdin.read()
    try:
        payload = json.loads(raw_text)
    except ValueError as e:
        raise ApiError("validation_error", f"invalid JSON payload: {e}") from None
    try:
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # half of a surrogate pair, which JSON can carry and no file can
        raise ApiError("validation_error", BROKEN_TEXT) from None
    if not isinstance(payload, dict):
        raise ApiError("validation_error", "payload must be a JSON object")
    return payload


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bot_config_api.py",
        description="JSON CLI backend for Orca bot worker model configs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snapshot", help="Read bot worker model configs, effective values, and catalog.")
    p_snap.add_argument("--bots-root", default=None, metavar="DIR")
    p_snap.add_argument("--orca-cmd", default=None, metavar="CMD")
    p_snap.add_argument("--skip-catalog", action="store_true")
    p_snap.add_argument("--framed", action="store_true")

    for name, help_text in (
        ("preview", "Validate an edit and print the unified diff without writing."),
        ("save", "Validate an edit, atomically save it, and return the updated snapshot."),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--bots-root", default=None, metavar="DIR")
        p.add_argument("--orca-cmd", default=None, metavar="CMD")
        p.add_argument("--payload-file", default=None, metavar="PATH")
        p.add_argument("--payload-b64", default=None, metavar="BASE64")
        p.add_argument("--skip-catalog", action="store_true")
        p.add_argument("--framed", action="store_true")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    framed = bool(args.framed)
    try:
        bots_root = _resolve_bots_root(args.bots_root)
        orca_cmd = _resolve_orca_cmd(args.orca_cmd)

        if args.command == "snapshot":
            result = build_snapshot(bots_root, orca_cmd=orca_cmd, skip_catalog=args.skip_catalog)
            _emit(result, framed=framed)
            return 0

        payload = _load_payload(args)
        target_path, norm_target, action, prev_sha, next_sha, diff, new_text = prepare_edit(bots_root, payload)

        if args.command == "preview":
            _emit({
                "ok": True,
                "action": action,
                "path": target_path,
                "target": norm_target,
                "previousSha256": prev_sha,
                "nextSha256": next_sha,
                "changed": action != "noop",
                "diff": diff,
                "content": new_text,
            }, framed=framed)
            return 0

        if action == "write":
            assert new_text is not None
            write_file(bots_root, target_path, new_text, norm_target["kind"], prev_sha)
        elif action == "delete":
            delete_file(bots_root, target_path, prev_sha)

        snapshot = build_snapshot(bots_root, orca_cmd=orca_cmd, skip_catalog=args.skip_catalog)
        _emit({
            "ok": True,
            "action": action,
            "path": target_path,
            "target": norm_target,
            "previousSha256": prev_sha,
            "sha256": next_sha,
            "changed": action != "noop",
            "deleted": action == "delete",
            "diff": diff,
            "snapshot": snapshot,
        }, framed=framed)
        return 0

    except ApiError as e:
        body: dict[str, Any] = {"ok": False, "code": e.code, "error": e.message}
        body.update(e.extra)
        _emit(body, framed=framed)
        return 1


if __name__ == "__main__":
    sys.exit(main())
