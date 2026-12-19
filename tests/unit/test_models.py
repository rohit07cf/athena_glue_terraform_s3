"""Domain model validation, including the Lambda payload contract."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from pydantic import ValidationError as PydanticValidationError

from asset_cost.models import (
    AssetCostRecord,
    IngestionRequest,
    ProjectionRange,
    ReportingPeriod,
)


# ---------------------------------------------------------------------------
# Lambda payload
# ---------------------------------------------------------------------------
def test_the_documented_payload_is_accepted() -> None:
    request = IngestionRequest.model_validate(
        {"year": 2026, "month": 12, "record_count": 1000, "random_seed": 42}
    )
    assert (request.year, request.month) == (2026, 12)
    assert request.record_count == 1000
    assert request.random_seed == 42
    assert request.dry_run is False


def test_record_count_and_seed_have_defaults() -> None:
    request = IngestionRequest.model_validate({"year": 2026, "month": 12})
    assert request.record_count == 1000
    assert request.random_seed == 42


@pytest.mark.parametrize("month", [0, 13, -3])
def test_an_out_of_range_month_is_rejected(month: int) -> None:
    with pytest.raises(PydanticValidationError):
        IngestionRequest.model_validate({"year": 2026, "month": month})


@pytest.mark.parametrize("year", [1969, 10_000])
def test_an_out_of_range_year_is_rejected(year: int) -> None:
    with pytest.raises(PydanticValidationError):
        IngestionRequest.model_validate({"year": year, "month": 1})


def test_a_non_positive_record_count_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        IngestionRequest.model_validate({"year": 2026, "month": 1, "record_count": 0})


def test_an_unknown_payload_field_is_rejected() -> None:
    """Catching a typo such as `"records": 1000` at the edge is better than
    silently generating the default count."""
    with pytest.raises(PydanticValidationError, match="records"):
        IngestionRequest.model_validate({"year": 2026, "month": 1, "records": 1000})


def test_a_missing_required_field_is_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="month"):
        IngestionRequest.model_validate({"year": 2026})


def test_a_non_numeric_year_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        IngestionRequest.model_validate({"year": "december", "month": 1})


def test_the_payload_exposes_a_reporting_period() -> None:
    request = IngestionRequest.model_validate({"year": 2026, "month": 3})
    assert request.period == ReportingPeriod(year=2026, month=3)
    assert request.period.month_partition == "03"


# ---------------------------------------------------------------------------
# Record invariants
# ---------------------------------------------------------------------------
def _record_kwargs(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "record_id": "8ff9a6cc-f554-50ef-aef5-0bb4a72e62a3",
        "asset_id": "aws-compute-000000",
        "application_id": "APP-1001",
        "application_name": "Customer Portal",
        "cloud_provider": "AWS",
        "account_id": "123456789012",
        "region": "us-east-1",
        "resource_type": "COMPUTE",
        "resource_name": "ec2-instance-app-1001-000000",
        "environment": "PROD",
        "cost_center": "CC-4100",
        "business_unit": "Digital Channels",
        "owner": "platform-engineering@example.com",
        "usage_quantity": 744.0,
        "usage_unit": "Hrs",
        "unit_price": Decimal("0.125000"),
        "compute_cost": Decimal("80.00"),
        "storage_cost": Decimal("10.00"),
        "network_cost": Decimal("6.00"),
        "other_cost": Decimal("4.00"),
        "total_cost": Decimal("100.00"),
        "currency": "USD",
        "cpu_utilization_pct": 42.5,
        "memory_utilization_pct": 61.25,
        "status": "ACTIVE",
        "ingestion_timestamp": dt.datetime(2026, 12, 19, 10, 30),
    }
    base.update(overrides)
    return base


def test_a_well_formed_record_is_accepted() -> None:
    assert AssetCostRecord.model_validate(_record_kwargs()).total_cost == Decimal("100.00")


def test_a_total_cost_that_does_not_reconcile_is_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="total_cost must equal"):
        AssetCostRecord.model_validate(_record_kwargs(total_cost=Decimal("101.00")))


def test_monetary_values_with_too_many_decimals_are_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="at most 2 decimal places"):
        AssetCostRecord.model_validate(
            _record_kwargs(compute_cost=Decimal("80.001"), total_cost=Decimal("100.001"))
        )


def test_a_unit_price_with_too_many_decimals_is_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="at most 6 decimal places"):
        AssetCostRecord.model_validate(_record_kwargs(unit_price=Decimal("0.1250001")))


def test_a_negative_cost_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        AssetCostRecord.model_validate(
            _record_kwargs(other_cost=Decimal("-4.00"), total_cost=Decimal("92.00"))
        )


@pytest.mark.parametrize("value", [-0.1, 100.1, 150.0])
def test_out_of_range_utilisation_is_rejected(value: float) -> None:
    with pytest.raises(PydanticValidationError):
        AssetCostRecord.model_validate(_record_kwargs(cpu_utilization_pct=value))


def test_null_utilisation_is_accepted() -> None:
    record = AssetCostRecord.model_validate(
        _record_kwargs(cpu_utilization_pct=None, memory_utilization_pct=None)
    )
    assert record.cpu_utilization_pct is None


@pytest.mark.parametrize("value", ["AWS", "AZURE"])
def test_known_cloud_providers_are_accepted(value: str) -> None:
    assert AssetCostRecord.model_validate(_record_kwargs(cloud_provider=value))


def test_an_unknown_cloud_provider_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        AssetCostRecord.model_validate(_record_kwargs(cloud_provider="GCP"))


def test_an_unknown_status_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        AssetCostRecord.model_validate(_record_kwargs(status="PAUSED"))


def test_an_unknown_environment_is_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        AssetCostRecord.model_validate(_record_kwargs(environment="SANDBOX"))


def test_currency_is_normalised_to_upper_case() -> None:
    assert AssetCostRecord.model_validate(_record_kwargs(currency="usd")).currency == "USD"


def test_a_non_alphabetic_currency_is_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="ISO 4217"):
        AssetCostRecord.model_validate(_record_kwargs(currency="US1"))


def test_an_aware_timestamp_is_normalised_to_naive_utc() -> None:
    aware = dt.datetime(2026, 12, 19, 15, 30, tzinfo=dt.timezone(dt.timedelta(hours=5)))
    record = AssetCostRecord.model_validate(_record_kwargs(ingestion_timestamp=aware))
    assert record.ingestion_timestamp == dt.datetime(2026, 12, 19, 10, 30)
    assert record.ingestion_timestamp.tzinfo is None


def test_records_are_immutable() -> None:
    record = AssetCostRecord.model_validate(_record_kwargs())
    with pytest.raises(PydanticValidationError):
        record.total_cost = Decimal("1.00")  # type: ignore[misc]


def test_to_row_exposes_every_column() -> None:
    row = AssetCostRecord.model_validate(_record_kwargs()).to_row()
    assert len(row) == 26
    assert "year" not in row
    assert "month" not in row


# ---------------------------------------------------------------------------
# Projection range
# ---------------------------------------------------------------------------
def test_projection_range_defaults_cover_the_tfvars_example() -> None:
    projection = ProjectionRange()
    assert (projection.start, projection.end) == (2024, 2030)


def test_an_inverted_projection_range_is_rejected() -> None:
    with pytest.raises(PydanticValidationError, match="must not be greater than"):
        ProjectionRange(start=2030, end=2024)


def test_within_projection_is_inclusive() -> None:
    assert ReportingPeriod(year=2024, month=1).within_projection(2024, 2030)
    assert ReportingPeriod(year=2030, month=12).within_projection(2024, 2030)
    assert not ReportingPeriod(year=2031, month=1).within_projection(2024, 2030)
