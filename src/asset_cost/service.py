"""Ingestion workflow orchestration.

``IngestionService`` is the single implementation of the pipeline. The Lambda
handler and the CLI are both thin adapters over it, so local runs and deployed
runs exercise identical code.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from asset_cost.athena_client import AthenaQueryClient
from asset_cost.config import AppConfig
from asset_cost.generator import AssetCostGenerator, validate_reporting_period
from asset_cost.models import AssetCostRecord, IngestionRequest, ReportingPeriod
from asset_cost.parquet_writer import ParquetWriter
from asset_cost.s3_client import S3DatasetClient
from asset_cost.schema import DatasetSchema, load_schema
from asset_cost.validator import DatasetValidator

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Structured outcome of one ingestion run."""

    status: str
    year: int
    month: int
    record_count: int
    s3_uri: str | None
    parquet_size_bytes: int
    duration_ms: int
    schema_version: str
    parquet_columns: int
    athena_columns: int
    total_cost: str
    replaced_objects: tuple[str, ...] = ()
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["replaced_objects"] = list(self.replaced_objects)
        return payload


class IngestionService:
    """Generate, validate, serialise and publish one reporting month."""

    def __init__(
        self,
        config: AppConfig,
        *,
        schema: DatasetSchema | None = None,
        s3_client: S3DatasetClient | None = None,
    ) -> None:
        self.config = config
        self.schema = schema or load_schema(config.schema_path)
        self._s3_client = s3_client
        self.writer = ParquetWriter(self.schema)
        self.validator = DatasetValidator(self.schema, expected_currency=config.currency)

    @property
    def s3_client(self) -> S3DatasetClient:
        """Lazily construct the S3 client so dry runs need no credentials."""
        if self._s3_client is None:
            self._s3_client = S3DatasetClient(
                self.config.require_data_bucket(),
                self.schema,
                region_name=self.config.aws_region,
            )
        return self._s3_client

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------
    def generate_records(
        self, request: IngestionRequest
    ) -> tuple[list[AssetCostRecord], ReportingPeriod]:
        """Validate the period, then generate and validate the dataset."""
        period = validate_reporting_period(
            request.year,
            request.month,
            projection_year_start=self.config.projection_year_start,
            projection_year_end=self.config.projection_year_end,
        )
        generator = AssetCostGenerator(
            record_count=request.record_count,
            random_seed=request.random_seed,
            currency=self.config.currency,
        )
        records = generator.generate(period, ingestion_timestamp=dt.datetime.now(dt.UTC))
        self.validator.validate(records, period, expected_record_count=request.record_count)
        return records, period

    def run(self, request: IngestionRequest) -> IngestionResult:
        """Execute the full ingestion workflow for one reporting month."""
        started = time.perf_counter()
        LOGGER.info(
            "ingestion started",
            extra={
                "year": request.year,
                "month": request.month,
                "record_count": request.record_count,
                "random_seed": request.random_seed,
                "dry_run": request.dry_run,
            },
        )

        records, period = self.generate_records(request)
        data = self.writer.write_bytes(records)
        self.writer.assert_matches_schema(data)

        total_cost = sum((record.total_cost for record in records), Decimal("0.00"))

        s3_uri: str | None = None
        replaced: tuple[str, ...] = ()
        if request.dry_run:
            LOGGER.info("dry run: skipping upload", extra={"bytes": len(data)})
        else:
            upload = self.s3_client.put_monthly_snapshot(period.year, period.month, data)
            s3_uri = upload.s3_uri
            replaced = upload.replaced_objects

        duration_ms = int((time.perf_counter() - started) * 1000)
        result = IngestionResult(
            status="SUCCEEDED",
            year=period.year,
            month=period.month,
            record_count=len(records),
            s3_uri=s3_uri,
            parquet_size_bytes=len(data),
            duration_ms=duration_ms,
            schema_version=self.schema.schema_version,
            parquet_columns=len(self.schema.columns),
            athena_columns=len(self.schema.queryable_column_names),
            total_cost=str(total_cost),
            replaced_objects=replaced,
            dry_run=request.dry_run,
        )
        LOGGER.info("ingestion finished", extra=result.to_dict())
        return result

    # ------------------------------------------------------------------
    # Query side
    # ------------------------------------------------------------------
    def athena_client(self) -> AthenaQueryClient:
        """Build an Athena client configured for this deployment."""
        return AthenaQueryClient(
            workgroup=self.config.athena_workgroup,
            database=self.config.glue_database,
            output_location=None,  # the workgroup enforces the result location
            region_name=self.config.aws_region,
            timeout_seconds=self.config.athena_timeout_seconds,
            poll_interval_seconds=self.config.athena_poll_interval_seconds,
        )
