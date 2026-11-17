import io
import json
import logging

from app.core.config import Settings
from app.core.logging_filters import REDACTED, redact_log_event, redact_text, redact_value
from app.core.logging_setup import configure_logging, get_logger


def test_nested_sensitive_fields_are_redacted_case_insensitively() -> None:
    result = redact_value(
        {
            "Authorization": "Bearer top-secret",
            "nested": {
                "api-Key": "key-secret",
                "access_token": "token-secret",
                "Database-URL": "postgresql://u:p@host/db",
                "safe": "visible",
            },
        }
    )
    assert result["Authorization"] == REDACTED
    assert result["nested"]["api-Key"] == REDACTED
    assert result["nested"]["access_token"] == REDACTED
    assert result["nested"]["Database-URL"] == REDACTED
    assert result["nested"]["safe"] == "visible"


def test_urls_query_credentials_and_bearer_values_are_redacted() -> None:
    samples = [
        "postgresql://user:password@host/db",
        "https://alice:secret@example.test/private",
        "https://service.test/path?token=abc123&password=hunter2",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.signature",
        "dsn=postgresql://u:p@localhost/ops",
    ]
    for sample in samples:
        filtered = redact_text(sample)
        assert not any(
            secret in filtered
            for secret in ("user:password", "alice:secret", "abc123", "hunter2", "eyJhbGci", "u:p@")
        )


def test_final_structured_log_output_is_valid_json_and_contains_no_secrets(
    capfd,
) -> None:
    configure_logging(Settings(app_env="test"))
    handler = next(
        item
        for item in logging.getLogger().handlers
        if getattr(item, "_opspilot_json_handler", False)
    )
    output_stream = io.StringIO()
    original_stream = handler.stream
    handler.setStream(output_stream)
    get_logger("opspilot.test").warning(
        "redaction.integration",
        headers={"Authorization": "Bearer auth-leak", "Cookie": "sid=cookie-leak"},
        credentials={"password": "password-leak", "api_key": "api-key-leak"},
        url="postgresql://dbuser:db-password@db.internal/ops?token=query-token",
        message="refresh_token=inline-token",
    )
    output = output_stream.getvalue()
    handler.setStream(original_stream)
    record = json.loads(output.strip().splitlines()[-1])
    assert record["event"] == "redaction.integration"
    assert record["level"] == "warning"
    assert record["service"] == "opspilot"
    assert record["environment"] == "test"
    for secret in (
        "auth-leak",
        "cookie-leak",
        "password-leak",
        "api-key-leak",
        "dbuser",
        "db-password",
        "query-token",
        "inline-token",
    ):
        assert secret not in output


def test_stdlib_logging_is_rendered_as_json_and_handler_is_not_duplicated(capfd) -> None:
    settings = Settings(app_env="test")
    configure_logging(settings)
    root = logging.getLogger()
    marked_before = sum(
        bool(getattr(handler, "_opspilot_json_handler", False)) for handler in root.handlers
    )
    configure_logging(settings)
    marked_after = sum(
        bool(getattr(handler, "_opspilot_json_handler", False)) for handler in root.handlers
    )
    handler = next(item for item in root.handlers if getattr(item, "_opspilot_json_handler", False))
    output_stream = io.StringIO()
    original_stream = handler.stream
    handler.setStream(output_stream)
    logging.getLogger("third_party.example").warning("third party password=hidden-value")
    output = output_stream.getvalue()
    handler.setStream(original_stream)
    record = json.loads(output.strip().splitlines()[-1])
    assert marked_before == marked_after == 1
    assert record["logger"] == "third_party.example"
    assert "hidden-value" not in output


def test_stdlib_parameterized_messages_are_redacted_in_final_json() -> None:
    configure_logging(Settings(app_env="test"))
    handler = next(
        item
        for item in logging.getLogger().handlers
        if getattr(item, "_opspilot_json_handler", False)
    )
    output_stream = io.StringIO()
    original_stream = handler.stream
    handler.setStream(output_stream)
    try:
        logging.getLogger("opspilot.parameterized").warning("password=%s", "parameter-password")
        logging.getLogger("opspilot.parameterized").error(
            "Authorization: Bearer %s", "parameter-token"
        )
        logging.getLogger("opspilot.parameterized").info(
            "database_url=%s", "postgresql://db_user:parameter-db-password@db.internal/ops"
        )
    finally:
        handler.setStream(original_stream)

    output = output_stream.getvalue()
    records = [json.loads(line) for line in output.splitlines() if line.strip()]
    assert len(records) == 3
    assert [record["level"] for record in records] == ["warning", "error", "info"]
    assert all(record["logger"] == "opspilot.parameterized" for record in records)
    assert all(record["event"] for record in records)
    for secret in ("parameter-password", "parameter-token", "parameter-db-password", "db_user"):
        assert secret not in output
    assert "password=[REDACTED]" in output
    assert "Bearer [REDACTED]" in output


def test_sensitive_processor_handles_structlog_exception_payload() -> None:
    result = redact_log_event(None, "", {"payload": {"dsn": "postgresql://me:secret@host/db"}})
    assert json.dumps(result) == '{"payload": {"dsn": "[REDACTED]"}}'


def test_camel_case_secret_fields_and_arbitrary_object_repr_are_safe() -> None:
    class SecretObject:
        def __repr__(self) -> str:
            return "object-secret-value"

    result = redact_value({"clientSecret": "client-secret-value", "opaque": SecretObject()})
    assert result["clientSecret"] == REDACTED
    assert result["opaque"] == "<SecretObject>"
    assert "object-secret-value" not in json.dumps(result)
