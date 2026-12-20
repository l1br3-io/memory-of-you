"""Errors: the one convention every module's errors follow."""


class MoyError(Exception):
    """An error the owner can act on: a stable code, a safe message, a hint."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
