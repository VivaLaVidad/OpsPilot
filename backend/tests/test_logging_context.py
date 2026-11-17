import asyncio

from app.core.logging_context import get_request_id, reset_request_id, set_request_id
from app.core.middleware import RequestContextMiddleware


def test_request_context_can_be_reset_to_previous_value() -> None:
    outer = set_request_id("outer")
    inner = set_request_id("inner")
    assert get_request_id() == "inner"
    reset_request_id(inner)
    assert get_request_id() == "outer"
    reset_request_id(outer)
    assert get_request_id() is None


def test_request_context_is_available_during_asgi_call_and_reset_afterward() -> None:
    seen: list[str | None] = []

    async def app(scope, receive, send) -> None:
        seen.append(get_request_id())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def run() -> None:
        middleware = RequestContextMiddleware(app)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message):
            return None

        await middleware(
            {"type": "http", "method": "GET", "path": "/", "headers": []}, receive, send
        )
        assert get_request_id() is None

    asyncio.run(run())
    assert seen and seen[0] is not None


def test_non_http_asgi_scope_does_not_create_request_context() -> None:
    seen: list[str | None] = []

    async def app(_scope, _receive, _send) -> None:
        seen.append(get_request_id())

    async def run() -> None:
        await RequestContextMiddleware(app)({"type": "lifespan"}, None, None)

    asyncio.run(run())
    assert seen == [None]
