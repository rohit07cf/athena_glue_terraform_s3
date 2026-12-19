"""Application specific exception hierarchy.

Keeping a single, shallow exception tree makes it straightforward for the Lambda
handler and the CLI to translate failures into structured responses and exit
codes without leaking boto3 or PyArrow internals to callers.
"""

from __future__ import annotations


class AssetCostError(Exception):
    """Base class for every error raised by this application."""


class ConfigurationError(AssetCostError):
    """Raised when required configuration is missing or invalid."""


class SchemaError(AssetCostError):
    """Raised when the canonical schema cannot be loaded or mapped."""


class ValidationError(AssetCostError):
    """Raised when generated data violates structural or business rules."""

    def __init__(self, message: str, issues: list[str] | None = None) -> None:
        self.issues = issues or []
        if self.issues:
            detail = "; ".join(self.issues[:10])
            suffix = "" if len(self.issues) <= 10 else f" (+{len(self.issues) - 10} more)"
            message = f"{message}: {detail}{suffix}"
        super().__init__(message)


class ReportingPeriodError(ValidationError):
    """Raised when a reporting year/month is outside the supported range."""


class StorageError(AssetCostError):
    """Raised when an S3 operation fails."""


class AthenaQueryError(AssetCostError):
    """Raised when an Athena query fails, is cancelled, or times out."""

    def __init__(
        self,
        message: str,
        *,
        query_execution_id: str | None = None,
        state: str | None = None,
    ) -> None:
        self.query_execution_id = query_execution_id
        self.state = state
        super().__init__(message)
