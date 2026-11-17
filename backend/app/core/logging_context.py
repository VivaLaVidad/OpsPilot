"""HTTP request context shared with synchronous and asynchronous log calls."""

from contextvars import ContextVar, Token

request_id_var: ContextVar[str | None] = ContextVar("opspilot_request_id", default=None)


def get_request_id() -> str | None:
    """Get the request ID in the current execution context, if any."""
    return request_id_var.get()


def set_request_id(request_id: str) -> Token[str | None]:
    """Bind a request ID and return the token required to restore prior context."""
    return request_id_var.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the ContextVar value that existed before the request."""
    request_id_var.reset(token)
