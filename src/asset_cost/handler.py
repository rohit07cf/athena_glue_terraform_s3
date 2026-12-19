"""AWS Lambda entry point.

The handler is deliberately thin: validate the event, delegate to
:class:`~asset_cost.service.IngestionService`, and translate the outcome into a
structured JSON response. Expected failures become a ``FAILED`` response with a
machine-readable ``error_type``; unexpected ones are re-raised so Lambda marks
the invocation as an error and the retry/DLQ behaviour applies.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from asset_cost.config import AppConfig
from asset_cost.errors import (
    AssetCostError,
    ConfigurationError,
    ReportingPeriodError,
    StorageError,
    ValidationError,
)
from asset_cost.logging_config import configure_logging
from asset_cost.models import IngestionRequest
from asset_cost.service import IngestionService

LOGGER = logging.getLogger(__name__)

_CONFIG = AppConfig.from_env()
configure_logging(_CONFIG.log_level)

#: Errors that represent a bad request or a known operational failure rather
#: than a bug, mapped to the ``error_type`` surfaced in the response.
_HANDLED_ERRORS: tuple[type[Exception], ...] = (
    PydanticValidationError,
    ReportingPeriodError,
    ValidationError,
    ConfigurationError,
    StorageError,
    AssetCostError,
)


def parse_event(event: dict[str, Any] | None) -> IngestionRequest:
    """Validate the invocation payload.

    Defaults for ``record_count`` and ``random_seed`` come from configuration so
    that a bare ``{"year": 2026, "month": 12}`` event behaves identically to the
    documented full payload.
    """
    payload = dict(event or {})
    payload.setdefault("record_count", _CONFIG.record_count)
    payload.setdefault("random_seed", _CONFIG.random_seed)
    return IngestionRequest.model_validate(payload)


def lambda_handler(event: dict[str, Any] | None, context: Any = None) -> dict[str, Any]:
    """Ingest one reporting month of mock asset cost data."""
    aws_request_id = getattr(context, "aws_request_id", None)
    try:
        request = parse_event(event)
    except _HANDLED_ERRORS as exc:
        LOGGER.error("invalid invocation payload", extra={"error": str(exc)}, exc_info=True)
        return _failure(exc, aws_request_id=aws_request_id, event=event)

    try:
        service = IngestionService(_CONFIG)
        result = service.run(request)
    except _HANDLED_ERRORS as exc:
        LOGGER.error("ingestion failed", extra={"error": str(exc)}, exc_info=True)
        return _failure(
            exc, aws_request_id=aws_request_id, event=event, year=request.year, month=request.month
        )

    response = result.to_dict()
    if aws_request_id:
        response["aws_request_id"] = aws_request_id
    return response


def _failure(
    exc: Exception,
    *,
    aws_request_id: str | None,
    event: dict[str, Any] | None,
    year: int | None = None,
    month: int | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "status": "FAILED",
        "error_type": type(exc).__name__,
        "error": str(exc),
        "year": year if year is not None else (event or {}).get("year"),
        "month": month if month is not None else (event or {}).get("month"),
    }
    if isinstance(exc, ValidationError) and exc.issues:
        response["issues"] = exc.issues[:10]
    if aws_request_id:
        response["aws_request_id"] = aws_request_id
    return response
