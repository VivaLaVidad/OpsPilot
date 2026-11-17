"""Idempotent structlog and standard-library logging configuration."""

import logging
import sys
from collections.abc import MutableMapping
from threading import Lock
from typing import Any, cast

import structlog
from structlog.contextvars import merge_contextvars
from structlog.processors import TimeStamper
from structlog.stdlib import BoundLogger, LoggerFactory, ProcessorFormatter, filter_by_level

from app.core.config import Settings
from app.core.logging_context import get_request_id
from app.core.logging_filters import redact_log_event

_CONFIG_LOCK = Lock()
_HANDLER_MARKER = "_opspilot_json_handler"


def add_request_context(
    _: Any, __: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    request_id = get_request_id()
    if request_id is not None or "request_id" not in event_dict:
        event_dict["request_id"] = request_id
    return event_dict


def add_service_context(settings: Settings) -> Any:
    def processor(
        _: Any, __: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        event_dict["service"] = "opspilot"
        event_dict["environment"] = settings.app_env
        return event_dict

    return processor


def configure_logging(settings: Settings) -> None:
    """Configure one JSON handler without duplicating handlers across App factories."""
    with _CONFIG_LOCK:
        root_logger = logging.getLogger()
        handler = next(
            (item for item in root_logger.handlers if getattr(item, _HANDLER_MARKER, False)),
            None,
        )
        shared_processors = [
            merge_contextvars,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            TimeStamper(fmt="iso", utc=True, key="timestamp"),
            add_service_context(settings),
            add_request_context,
        ]
        formatter = ProcessorFormatter(
            foreign_pre_chain=[*shared_processors, structlog.processors.format_exc_info],
            processors=[
                ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                redact_log_event,
                structlog.processors.JSONRenderer(ensure_ascii=False, default=str),
            ],
        )
        if handler is None:
            handler = logging.StreamHandler(sys.stdout)
            setattr(handler, _HANDLER_MARKER, True)
            handler.setFormatter(formatter)
            root_logger.addHandler(handler)
        else:
            handler.setFormatter(formatter)
        root_logger.setLevel(settings.log_level.upper())

        structlog.configure(
            processors=[
                filter_by_level,
                merge_contextvars,
                structlog.stdlib.add_logger_name,
                structlog.stdlib.add_log_level,
                TimeStamper(fmt="iso", utc=True, key="timestamp"),
                add_service_context(settings),
                add_request_context,
                ProcessorFormatter.wrap_for_formatter,
            ],
            logger_factory=LoggerFactory(),
            wrapper_class=BoundLogger,
            cache_logger_on_first_use=True,
        )


def get_logger(name: str = "opspilot") -> BoundLogger:
    return cast(BoundLogger, structlog.get_logger(name))
