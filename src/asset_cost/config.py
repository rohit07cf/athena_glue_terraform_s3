"""Application configuration.

All AWS resource names, regions and tuning parameters come from the environment
so that the same image runs unchanged in Lambda, in CI and on a workstation.
Nothing is hardcoded: no bucket names, no account IDs, no credentials.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from asset_cost.errors import ConfigurationError

ENV_PREFIX = "ASSET_COST_"

#: Default reporting-year window. It must stay in sync with the Athena partition
#: projection range configured in Terraform; both are driven by the same
#: variables (``projection_year_start`` / ``projection_year_end``) at deploy time.
DEFAULT_PROJECTION_YEAR_START = 2024
DEFAULT_PROJECTION_YEAR_END = 2030

DEFAULT_RECORD_COUNT = 1000
DEFAULT_RANDOM_SEED = 42
DEFAULT_CURRENCY = "USD"


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(f"{ENV_PREFIX}{name}", default)


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ConfigurationError(f"{ENV_PREFIX}{name} must be an integer, got {raw!r}") from exc


def _default_schema_path() -> Path:
    """Locate the canonical schema document.

    Two layouts are supported: the packaged copy shipped inside the container
    image (``asset_cost/resources/``) and the repository checkout used for local
    development and tests.
    """
    packaged = Path(__file__).resolve().parent / "resources" / "asset_cost_schema.json"
    if packaged.is_file():
        return packaged
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "schemas" / "asset_cost_schema.json"


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Resolved runtime configuration."""

    data_bucket: str | None = None
    results_bucket: str | None = None
    dataset_prefix: str = "datasets/asset_costs"
    glue_database: str = "cost_analytics"
    glue_table: str = "asset_costs"
    athena_workgroup: str = "primary"
    aws_region: str | None = None
    environment: str = "dev"
    log_level: str = "INFO"
    schema_path: Path = field(default_factory=_default_schema_path)
    record_count: int = DEFAULT_RECORD_COUNT
    random_seed: int = DEFAULT_RANDOM_SEED
    currency: str = DEFAULT_CURRENCY
    projection_year_start: int = DEFAULT_PROJECTION_YEAR_START
    projection_year_end: int = DEFAULT_PROJECTION_YEAR_END
    athena_timeout_seconds: int = 300
    athena_poll_interval_seconds: float = 1.0

    @classmethod
    def from_env(cls) -> AppConfig:
        """Build configuration from ``ASSET_COST_*`` environment variables."""
        schema_path_raw = _env("SCHEMA_PATH")
        region = (
            _env("AWS_REGION")
            or os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
        )
        return cls(
            data_bucket=_env("DATA_BUCKET"),
            results_bucket=_env("RESULTS_BUCKET"),
            dataset_prefix=(_env("DATASET_PREFIX") or "datasets/asset_costs").strip("/"),
            glue_database=_env("GLUE_DATABASE") or "cost_analytics",
            glue_table=_env("GLUE_TABLE") or "asset_costs",
            athena_workgroup=_env("ATHENA_WORKGROUP") or "primary",
            aws_region=region,
            environment=_env("ENVIRONMENT") or "dev",
            log_level=(_env("LOG_LEVEL") or "INFO").upper(),
            schema_path=Path(schema_path_raw) if schema_path_raw else _default_schema_path(),
            record_count=_env_int("RECORD_COUNT", DEFAULT_RECORD_COUNT),
            random_seed=_env_int("RANDOM_SEED", DEFAULT_RANDOM_SEED),
            currency=_env("CURRENCY") or DEFAULT_CURRENCY,
            projection_year_start=_env_int("PROJECTION_YEAR_START", DEFAULT_PROJECTION_YEAR_START),
            projection_year_end=_env_int("PROJECTION_YEAR_END", DEFAULT_PROJECTION_YEAR_END),
            athena_timeout_seconds=_env_int("ATHENA_TIMEOUT_SECONDS", 300),
            athena_poll_interval_seconds=float(_env("ATHENA_POLL_INTERVAL_SECONDS") or 1.0),
        )

    def require_data_bucket(self) -> str:
        """Return the dataset bucket name or fail with a clear message."""
        if not self.data_bucket:
            raise ConfigurationError(
                f"{ENV_PREFIX}DATA_BUCKET is required for S3 operations but is not set"
            )
        return self.data_bucket

    def require_results_bucket(self) -> str:
        """Return the Athena results bucket name or fail with a clear message."""
        if not self.results_bucket:
            raise ConfigurationError(
                f"{ENV_PREFIX}RESULTS_BUCKET is required for Athena queries but is not set"
            )
        return self.results_bucket

    @property
    def qualified_table(self) -> str:
        """Fully qualified Athena/Glue table reference."""
        return f"{self.glue_database}.{self.glue_table}"

    @property
    def athena_output_location(self) -> str:
        """S3 URI Athena writes query results to."""
        return f"s3://{self.require_results_bucket()}/athena-results/"
