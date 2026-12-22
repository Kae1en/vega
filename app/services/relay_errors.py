"""Shared gateway error type (kept separate so format translators can import it)."""

from __future__ import annotations

from fastapi.responses import JSONResponse


class RelayError(Exception):
    def __init__(self, status: int, message: str, code: str = "gateway_error", type_: str = "gateway_error") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.type = type_

    def response(self, dialect: str = "openai") -> JSONResponse:
        from .compat import error_payload

        body, status = error_payload(dialect, self.status, self.message, self.code, self.type)
        return JSONResponse(body, status_code=status)
