"""The one error of Bot Config's backend, and its answers in Japanese, which the panel shows as they are."""
from __future__ import annotations

from typing import Any, Optional

BROKEN_TEXT = "保存できない壊れた文字が入っています。その文字を消して、入力し直してください"
OTHER_SAVE_HANGS = "ほかの保存が終わらないため、保存しませんでした。少し待ってから、もう一度保存してください"


class ApiError(Exception):
    def __init__(self, code: str, message: str, extra: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra or {}
