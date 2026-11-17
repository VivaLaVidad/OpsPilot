import asyncio
import io
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from app.core.config import Settings
from app.core.logging_context import get_request_id, reset_request_id, set_request_id
from app.core.logging_setup import get_logger
from app.core.middleware import RequestContextMiddleware
from app.main import create_app
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient


def make_app() -> FastAPI:
    app = create_app(Settings(app_env="test", database_url="sqlite://"))

    @app.get("/probe")
    async def probe(request: Request, marker: str = "") -> dict[str, str | None]:
        await asyncio.sleep(0.02)
        request_id = get_request_id()
        get_logger("opspilot.probe").info("probe.observed", marker=marker)
        return {"request_id": request_id, "state_request_id": request.state.request_id}

    @app.get("/stream")
    async def stream():
        async def content():
            yield (get_request_id() or "missing").encode()

        return StreamingResponse(content(), media_type="text/plain")

    @app.get("/typed")
    async def typed(value: int = Query(...)) -> dict[str, int]:
        return {"value": value}

    @app.get("/crash")
    async def crash():
        raise RuntimeError("password=crash-secret api_key=crash-key")

    @app.get("/public-error")
    async def public_error():
        raise HTTPException(status_code=404, detail="dsn=postgresql://user:secret@host/db")

    return app


def test_request_id_is_generated_and_valid_client_id_is_preserved() -> None:
    app = make_app()
    with TestClient(app) as client:
        generated = client.get("/probe")
        preserved = client.get("/probe", headers={"X-Request-ID": "resume_123-abc"})
    assert re.fullmatch(r"[0-9a-f-]{36}", generated.headers["X-Request-ID"])
    assert generated.json()["request_id"] == generated.headers["X-Request-ID"]
    assert preserved.headers["X-Request-ID"] == "resume_123-abc"
    assert preserved.json()["request_id"] == "resume_123-abc"


def test_invalid_long_or_non_ascii_request_ids_are_replaced() -> None:
    async def get_id(value: bytes) -> str:
        observed: list[str | None] = []

        async def inner(scope, _receive, send):
            observed.append(scope["state"]["request_id"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message):
            return None

        await RequestContextMiddleware(inner)(
            {"type": "http", "method": "GET", "path": "/", "headers": [(b"x-request-id", value)]},
            receive,
            send,
        )
        return observed[0] or ""

    invalid_values = [b"bad\r\nheader", b"z" * 129, b"bad id", b"\xffunsafe"]
    generated = [asyncio.run(get_id(value)) for value in invalid_values]
    assert all(re.fullmatch(r"[0-9a-f-]{36}", value) for value in generated)
    assert len(set(generated)) == len(invalid_values)


def test_error_responses_keep_request_id_header_and_body_aligned() -> None:
    app = make_app()
    with TestClient(app, raise_server_exceptions=False) as client:
        not_found = client.get("/missing", headers={"X-Request-ID": "known404"})
        invalid = client.get("/typed?value=not-an-int", headers={"X-Request-ID": "known422"})
        crash = client.get("/crash", headers={"X-Request-ID": "known500"})
    for response, expected_status, expected_id in (
        (not_found, 404, "known404"),
        (invalid, 422, "known422"),
        (crash, 500, "known500"),
    ):
        assert response.status_code == expected_status
        assert response.headers["X-Request-ID"] == expected_id
        assert response.json()["request_id"] == expected_id
    assert "crash-secret" not in crash.text


def test_server_exception_is_logged_with_request_id_but_credentials_are_filtered() -> None:
    handler = next(
        item
        for item in logging.getLogger().handlers
        if getattr(item, "_opspilot_json_handler", False)
    )
    output_stream = io.StringIO()
    original_stream = handler.stream
    handler.setStream(output_stream)
    with TestClient(make_app(), raise_server_exceptions=False) as client:
        response = client.get(
            "/crash?access_token=query-secret", headers={"X-Request-ID": "exception-9"}
        )
    output = output_stream.getvalue()
    handler.setStream(original_stream)
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "exception-9"
    assert "crash-secret" not in response.text
    assert "crash-key" not in response.text
    assert "crash-secret" not in output
    assert "crash-key" not in output
    assert "query-secret" not in output
    records = [json.loads(line) for line in output.splitlines() if line.strip()]
    exception_record = next(
        record for record in records if record.get("event") == "http.exception.unhandled"
    )
    assert exception_record["request_id"] == "exception-9"
    assert exception_record["exception_type"] == "RuntimeError"
    assert "Traceback" in exception_record["exception"]


def test_streaming_response_retains_request_context_and_request_id_header() -> None:
    with TestClient(make_app()) as client:
        response = client.get("/stream", headers={"X-Request-ID": "stream-77"})
    assert response.text == "stream-77"
    assert response.headers["X-Request-ID"] == "stream-77"


def test_stream_response_completion_restores_previous_context_and_next_request_is_isolated() -> (
    None
):
    observed: list[str | None] = []

    async def stream_body():
        observed.append(get_request_id())
        yield b"chunk"

    response = StreamingResponse(stream_body())
    middleware = RequestContextMiddleware(response)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message):
        return None

    async def run() -> None:
        outer = set_request_id("outer-context")
        await middleware(
            {
                "type": "http",
                "method": "GET",
                "path": "/stream",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "headers": [(b"x-request-id", b"stream-complete")],
            },
            receive,
            send,
        )
        assert get_request_id() == "outer-context"
        reset_request_id(outer)
        assert get_request_id() is None

        next_response = StreamingResponse(stream_body())
        await RequestContextMiddleware(next_response)(
            {
                "type": "http",
                "method": "GET",
                "path": "/next",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "headers": [],
            },
            receive,
            send,
        )
        assert get_request_id() is None

    asyncio.run(run())
    assert observed[0] == "stream-complete"
    assert observed[1] is not None and observed[1] != "stream-complete"


def test_stream_generator_exception_restores_context() -> None:
    async def stream_body():
        assert get_request_id() == "stream-error"
        yield b"first"
        raise RuntimeError("stream failed")

    response = StreamingResponse(stream_body())
    middleware = RequestContextMiddleware(response)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message):
        return None

    async def run() -> None:
        try:
            await middleware(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/stream-error",
                    "asgi": {"version": "3.0", "spec_version": "2.4"},
                    "headers": [(b"x-request-id", b"stream-error")],
                },
                receive,
                send,
            )
        except RuntimeError as exc:
            assert str(exc) == "stream failed"
        else:
            raise AssertionError("stream generator exception should propagate")
        assert get_request_id() is None

    asyncio.run(run())


def test_cancelled_asgi_request_resets_context_and_allows_followup_request() -> None:
    async def run() -> None:
        async def blocking_app(_scope, _receive, _send):
            current = asyncio.current_task()
            assert current is not None
            asyncio.get_running_loop().call_soon(current.cancel)
            await asyncio.Event().wait()

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message):
            return None

        try:
            await RequestContextMiddleware(blocking_app)(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/cancel",
                    "headers": [(b"x-request-id", b"cancelled-id")],
                },
                receive,
                send,
            )
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("cancelled request should propagate cancellation")
        assert get_request_id() is None

        observed: list[str | None] = []

        async def followup_app(_scope, _receive, _send):
            observed.append(get_request_id())

        await RequestContextMiddleware(followup_app)(
            {"type": "http", "method": "GET", "path": "/next", "headers": []},
            receive,
            send,
        )
        assert get_request_id() is None
        assert observed and observed[0] is not None and observed[0] != "cancelled-id"

    asyncio.run(run())


def test_concurrent_requests_have_isolated_context_and_structured_logs(capfd) -> None:
    app = make_app()
    handler = next(
        item
        for item in logging.getLogger().handlers
        if getattr(item, "_opspilot_json_handler", False)
    )
    output_stream = io.StringIO()
    original_stream = handler.stream
    handler.setStream(output_stream)
    with TestClient(app) as client:

        def send(request_id: str) -> tuple[str, str]:
            response = client.get(
                "/probe",
                params={"marker": request_id},
                headers={"X-Request-ID": request_id},
            )
            return response.headers["X-Request-ID"], response.json()["request_id"] or ""

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(send, ["parallel-A", "parallel-B"]))
    assert results == [("parallel-A", "parallel-A"), ("parallel-B", "parallel-B")]
    output = output_stream.getvalue()
    handler.setStream(original_stream)
    assert "?marker=" not in output
    lines = [line for line in output.splitlines() if line.strip()]
    records = [json.loads(line) for line in lines]
    observed = {
        record["request_id"]: record["marker"]
        for record in records
        if record.get("event") == "probe.observed"
    }
    assert observed == {"parallel-A": "parallel-A", "parallel-B": "parallel-B"}


def test_context_is_reset_after_requests() -> None:
    app = make_app()
    with TestClient(app) as client:
        client.get("/probe", headers={"X-Request-ID": "reset-me"})
    assert get_request_id() is None


def test_logging_failure_does_not_fail_http_request(monkeypatch) -> None:
    class BrokenLogger:
        def __getattr__(self, _name):
            def fail(*_args, **_kwargs):
                raise RuntimeError("logger unavailable")

            return fail

    import app.core.middleware as middleware_module

    monkeypatch.setattr(middleware_module, "logger", BrokenLogger())
    with TestClient(make_app()) as client:
        response = client.get("/probe", headers={"X-Request-ID": "logger-down"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "logger-down"
