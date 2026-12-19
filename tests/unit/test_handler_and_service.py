"""Lambda handler, ingestion service and configuration."""

from __future__ import annotations

import importlib
from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

from asset_cost import handler as handler_module
from asset_cost.config import AppConfig
from asset_cost.errors import ConfigurationError, ReportingPeriodError, ValidationError
from asset_cost.models import IngestionRequest
from asset_cost.s3_client import S3DatasetClient
from asset_cost.service import IngestionService

BUCKET = "test-asset-cost-data"


@pytest.fixture
def service(config: AppConfig, schema) -> Iterator[IngestionService]:
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield IngestionService(
            config,
            schema=schema,
            s3_client=S3DatasetClient(BUCKET, schema, region_name="us-east-1"),
        )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------
def test_run_publishes_a_month(service: IngestionService) -> None:
    result = service.run(IngestionRequest(year=2026, month=12, record_count=25))
    assert result.status == "SUCCEEDED"
    assert result.record_count == 25
    assert result.parquet_columns == 26
    assert result.athena_columns == 28
    assert result.parquet_size_bytes > 0
    assert result.duration_ms >= 0
    assert result.s3_uri == (
        f"s3://{BUCKET}/datasets/asset_costs/year=2026/month=12/asset_costs.parquet"
    )


def test_run_is_idempotent_for_a_month(service: IngestionService) -> None:
    request = IngestionRequest(year=2026, month=12, record_count=25)
    service.run(request)
    service.run(request)
    assert len(service.s3_client.list_partition_objects(2026, 12)) == 1


def test_twelve_months_produce_twelve_partitions(service: IngestionService) -> None:
    for month in range(1, 13):
        service.run(IngestionRequest(year=2026, month=month, record_count=10))
    partitions = service.s3_client.list_populated_partitions()
    assert len(partitions) == 12
    assert partitions[0] == ("2026", "01")
    assert partitions[-1] == ("2026", "12")


def test_a_dry_run_writes_nothing(service: IngestionService) -> None:
    result = service.run(IngestionRequest(year=2026, month=12, record_count=10, dry_run=True))
    assert result.s3_uri is None
    assert result.dry_run is True
    assert result.parquet_size_bytes > 0
    assert service.s3_client.list_partition_objects(2026, 12) == []


def test_the_uploaded_object_matches_the_schema(service: IngestionService) -> None:
    service.run(IngestionRequest(year=2026, month=12, record_count=25))
    downloaded = service.s3_client.get_monthly_snapshot(2026, 12)
    service.writer.assert_matches_schema(downloaded)


def test_the_reported_total_cost_matches_the_records(service: IngestionService) -> None:
    request = IngestionRequest(year=2026, month=12, record_count=25)
    records, _ = service.generate_records(request)
    expected = sum(record.total_cost for record in records)
    assert service.run(request).total_cost == str(expected)


def test_a_year_outside_the_projection_range_is_refused(service: IngestionService) -> None:
    with pytest.raises(ReportingPeriodError, match="partition projection range"):
        service.run(IngestionRequest(year=2031, month=1, record_count=10))


def test_a_dry_run_needs_no_bucket(config: AppConfig, schema) -> None:
    """Generation and validation must work with no AWS configuration at all."""
    bare = AppConfig(schema_path=config.schema_path)
    result = IngestionService(bare, schema=schema).run(
        IngestionRequest(year=2026, month=12, record_count=5, dry_run=True)
    )
    assert result.status == "SUCCEEDED"


def test_a_real_run_without_a_bucket_fails_clearly(config: AppConfig, schema) -> None:
    bare = AppConfig(schema_path=config.schema_path)
    with pytest.raises(ConfigurationError, match="DATA_BUCKET is required"):
        IngestionService(bare, schema=schema).run(
            IngestionRequest(year=2026, month=12, record_count=5)
        )


def test_generated_records_are_validated(service: IngestionService) -> None:
    records, period = service.generate_records(
        IngestionRequest(year=2026, month=6, record_count=20)
    )
    assert len(records) == 20
    assert period.month_partition == "06"
    service.validator.validate(records, period, expected_record_count=20)


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------
class _Context:
    aws_request_id = "req-0001"


@pytest.fixture
def lambda_env(aws_credentials, monkeypatch, schema_path) -> Iterator[None]:
    monkeypatch.setenv("ASSET_COST_DATA_BUCKET", BUCKET)
    monkeypatch.setenv("ASSET_COST_SCHEMA_PATH", str(schema_path))
    monkeypatch.setenv("ASSET_COST_RECORD_COUNT", "25")
    monkeypatch.setenv("ASSET_COST_RANDOM_SEED", "42")
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_START", "2024")
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_END", "2030")
    # The handler snapshots configuration at import time, as Lambda does.
    importlib.reload(handler_module)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield
    importlib.reload(handler_module)


def test_handler_returns_a_structured_success_response(lambda_env) -> None:
    response = handler_module.lambda_handler(
        {"year": 2026, "month": 12, "record_count": 25, "random_seed": 42}, _Context()
    )
    assert response["status"] == "SUCCEEDED"
    assert response["year"] == 2026
    assert response["month"] == 12
    assert response["record_count"] == 25
    assert response["s3_uri"].endswith("year=2026/month=12/asset_costs.parquet")
    assert response["parquet_size_bytes"] > 0
    assert response["duration_ms"] >= 0
    assert response["aws_request_id"] == "req-0001"


def test_handler_applies_configured_defaults(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2026, "month": 11}, _Context())
    assert response["record_count"] == 25


def test_handler_rejects_an_invalid_month(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2026, "month": 13}, _Context())
    assert response["status"] == "FAILED"
    assert response["error_type"] == "ValidationError"


def test_handler_rejects_an_unknown_field(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2026, "month": 1, "records": 10}, _Context())
    assert response["status"] == "FAILED"
    assert "records" in response["error"]


def test_handler_rejects_an_empty_event(lambda_env) -> None:
    response = handler_module.lambda_handler({}, _Context())
    assert response["status"] == "FAILED"


def test_handler_rejects_a_none_event(lambda_env) -> None:
    assert handler_module.lambda_handler(None, _Context())["status"] == "FAILED"


def test_handler_reports_a_year_outside_the_projection_range(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2031, "month": 1}, _Context())
    assert response["status"] == "FAILED"
    assert response["error_type"] == "ReportingPeriodError"
    assert response["year"] == 2031


def test_handler_echoes_the_period_on_failure(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2026, "month": 99}, _Context())
    assert response["year"] == 2026
    assert response["month"] == 99


def test_handler_works_without_a_context(lambda_env) -> None:
    response = handler_module.lambda_handler({"year": 2026, "month": 10})
    assert response["status"] == "SUCCEEDED"
    assert "aws_request_id" not in response


def test_handler_surfaces_validation_issues(lambda_env, monkeypatch) -> None:
    def _boom(self, request):
        raise ValidationError("synthetic failure", ["issue one", "issue two"])

    monkeypatch.setattr(IngestionService, "run", _boom)
    response = handler_module.lambda_handler({"year": 2026, "month": 1}, _Context())
    assert response["status"] == "FAILED"
    assert response["issues"] == ["issue one", "issue two"]


def test_handler_lets_unexpected_errors_propagate(lambda_env, monkeypatch) -> None:
    """An unexpected error must fail the invocation so Lambda's retry and DLQ
    behaviour applies, rather than being reported as a successful FAILED body."""

    def _boom(self, request):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(IngestionService, "run", _boom)
    with pytest.raises(RuntimeError, match="unexpected"):
        handler_module.lambda_handler({"year": 2026, "month": 1}, _Context())


def test_parse_event_is_reusable(lambda_env) -> None:
    request = handler_module.parse_event({"year": 2026, "month": 2})
    assert isinstance(request, IngestionRequest)
    assert request.record_count == 25
