"""Structured JSON logging.

Lambda writes stdout straight to CloudWatch Logs, so emitting one JSON object
per line makes the logs queryable with CloudWatch Logs Insights without any
further parsing configuration.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

#: ``LogRecord`` attributes that are not application context.
_RESERVED = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class JsonFormatter(logging.Formatter):
    """Render log records as single-line JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = os.environ.get("AWS_REQUEST_ID")
        if request_id:
            payload["aws_request_id"] = request_id
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Install the JSON formatter on the root logger, exactly once."""
    root = logging.getLogger()
    root.setLevel(level.upper())

    # Lambda pre-installs a handler on the root logger; reuse it rather than
    # adding a second one, which would duplicate every line in CloudWatch.
    if root.handlers:
        for handler in root.handlers:
            handler.setFormatter(JsonFormatter())
    else:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)

    # Boto's wire logging is extremely verbose and of no diagnostic value here.
    logging.getLogger("botocore").setLevel(max(logging.WARNING, root.level))
    logging.getLogger("boto3").setLevel(max(logging.WARNING, root.level))
    logging.getLogger("urllib3").setLevel(max(logging.WARNING, root.level))
