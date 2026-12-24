from __future__ import annotations

from typing import Any, Optional


class FitError(Exception):
    """An expected error with a stable code. Never put body measurements in `message`."""

    def __init__(self, code: str, message: str, details: Optional[dict[str, Any]] = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class InvalidInput(FitError):
    """The same input would fail again, so the job must not be retried."""
