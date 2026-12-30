"""The files under the bots root: the check that a path stays inside, also through a symlink, the read, and the only
place where Bot Config's backend writes and deletes a config. It does so only while the file is the one the edit
started from, and one save at a time.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import stat
import tempfile
import time
from collections.abc import Iterator
from typing import Optional

from bot_config_errors import OTHER_SAVE_HANGS, ApiError

LOCK_WAIT_SECONDS = 10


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


def read_unchanged(path: str, expected_sha: Optional[str]) -> Optional[bytes]:
    """The content of the file, or None without one. Raises when it is not the content with this SHA-256."""
    _, raw_bytes, read_err = read_file_bytes(path)
    if read_err is not None:
        raise ApiError("validation_error", read_err)
    current_sha = sha256_bytes(raw_bytes) if raw_bytes is not None else None
    if current_sha != expected_sha:
        raise ApiError(
            "conflict",
            "file changed on disk since snapshot was loaded",
            {"expectedSha256": expected_sha, "currentSha256": current_sha, "path": path},
        )
    return raw_bytes


@contextlib.contextmanager
def _locked_unchanged(real_root: str, path: str, expected_sha: Optional[str]) -> Iterator[None]:
    """Keeps every other save out from the check of the file to the end of the block.

    The lock is on the folder itself, so it leaves no file behind, and the system frees it when the process dies.
    """
    fd = os.open(real_root, os.O_RDONLY)
    try:
        stop_at = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= stop_at:
                    raise ApiError("busy", OTHER_SAVE_HANGS) from None
                time.sleep(0.02)
        read_unchanged(path, expected_sha)
        yield
    finally:
        os.close(fd)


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


def write_file(real_root: str, target_path: str, text: str, label: str, expected_sha: Optional[str]) -> None:
    parent = os.path.dirname(target_path)
    os.makedirs(parent, exist_ok=True)
    ensure_within_root(real_root, parent, label)
    with _locked_unchanged(real_root, target_path, expected_sha):
        _atomic_write_text(target_path, text)


def delete_file(real_root: str, target_path: str, expected_sha: Optional[str]) -> None:
    with _locked_unchanged(real_root, target_path, expected_sha):
        os.remove(target_path)
        _fsync_dir(os.path.dirname(target_path))
