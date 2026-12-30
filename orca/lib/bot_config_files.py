"""The files under the bots root: the check that a path stays inside, also through a symlink, the read, and the only
place where Bot Config's backend writes and deletes a config.
"""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from typing import Optional

from bot_config_errors import ApiError


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_within_root(real_root: str, target_path: str) -> bool:
    real_target = os.path.realpath(target_path)
    try:
        return os.path.commonpath([real_root, real_target]) == real_root and real_target != real_root
    except ValueError:
        return False


def ensure_within_root(real_root: str, target_path: str, label: str) -> str:
    if not is_within_root(real_root, target_path):
        raise ApiError("validation_error", f"{label}: path escapes bots root")
    return os.path.realpath(target_path)


def read_file_bytes(path: str) -> tuple[bool, Optional[bytes], Optional[str]]:
    """Returns (exists, raw_bytes_or_none, error_or_none)."""
    try:
        with open(path, "rb") as f:
            return True, f.read(), None
    except FileNotFoundError:
        return False, None, None
    except OSError as e:
        return True, None, f"{path}: cannot read file: {e}"


def _fsync_dir(dir_path: str) -> None:
    try:
        fd = os.open(dir_path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _atomic_write_text(target_path: str, text: str) -> None:
    parent = os.path.dirname(target_path)
    existing_mode: Optional[int] = None
    try:
        existing_mode = stat.S_IMODE(os.stat(target_path).st_mode)
    except FileNotFoundError:
        existing_mode = None
    data = text.encode("utf-8")
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=parent,
            prefix=f".{os.path.basename(target_path)}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if existing_mode is not None:
            os.chmod(tmp_path, existing_mode)
        os.replace(tmp_path, target_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    _fsync_dir(parent)


def write_file(real_root: str, target_path: str, text: str, label: str) -> None:
    parent = os.path.dirname(target_path)
    os.makedirs(parent, exist_ok=True)
    ensure_within_root(real_root, parent, label)
    _atomic_write_text(target_path, text)


def delete_file(target_path: str) -> None:
    os.unlink(target_path)
    _fsync_dir(os.path.dirname(target_path))
