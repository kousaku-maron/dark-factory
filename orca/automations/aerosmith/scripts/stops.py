"""Why a precheck stops, and the exit code of each reason."""

STOP_CODES = {"config": 10, "account": 11, "schema": 12, "baseline": 14, "jev_key": 15, "edited_column": 16}
ADAPTER_CODE = 13


class Stop(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.code = STOP_CODES.get(kind, ADAPTER_CODE)
        self.message = message
