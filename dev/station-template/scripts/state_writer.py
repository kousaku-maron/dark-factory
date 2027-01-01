"""The one place that writes what this station saves in its memory folder.

Each repository has a folder of its own in it, because the base gives the same memory folder to every box in which a bot has
the station, and two repositories may both have a PR 41.

`with locked(call) as writer` is the only way to get a writer, so nothing is written without memory.lock. Read what a
write depends on inside the same block. Python standard library only.
"""
from __future__ import annotations

import contextlib
import os

from locked_files import LOCK_SECONDS, Writer, holding  # jobs.py puts its folder on sys.path


def folder_of(call):
    """Where the files for the repository of the call are. GitHub does not tell upper from lower case in its name."""
    return os.path.join(call.memory, call.repository.lower())


def memory_path(call):
    return os.path.join(folder_of(call), "memory.json")


@contextlib.contextmanager
def locked(call):
    """Holds memory.lock and gives the writer. Do nothing in the block that waits for a network or another process."""
    with holding(os.path.join(folder_of(call), "memory.lock"), _Writer(call), LOCK_SECONDS) as writer:
        yield writer


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file."""

    def __init__(self, call):
        self._call = call

    def write_memory(self, memory):
        self._put(memory_path(self._call), memory)
