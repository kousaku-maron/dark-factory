"""The one place that writes what this station saves in its memory folder.

`with locked(folder) as writer` is the only way to get a writer, so nothing is written without memory.lock. Read what a
write depends on inside the same block. Python standard library only.
"""
from __future__ import annotations

import contextlib
import os

from locked_files import LOCK_SECONDS, Writer, holding  # jobs.py puts its folder on sys.path


def memory_path(folder):
    return os.path.join(folder, "memory.json")


@contextlib.contextmanager
def locked(folder):
    """Holds memory.lock and gives the writer. Do nothing in the block that waits for a network or another process."""
    with holding(os.path.join(folder, "memory.lock"), _Writer(folder), LOCK_SECONDS) as writer:
        yield writer


class _Writer(Writer):
    """One method per saved file. Each replaces the whole file."""

    def __init__(self, folder):
        self._folder = folder

    def write_memory(self, memory):
        self._put(memory_path(self._folder), memory)
