"""The one error of Bot Config's backend."""
from __future__ import annotations

from typing import Any, Optional


class ApiError(Exception):
    def __init__(self, code: str, message: str, extra: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra or {}
