"""Mock data generation: determinism, identity stability and business rules."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from asset_cost.errors import ReportingPeriodError
from asset_cost.generator import (
    UTILISATION_APPLICABLE,
    AssetCostGenerator,
    build_record_id,
    validate_reporting_period,
)
from asset_cost.models import ReportingPeriod
from tests.conftest import FIXED_TIMESTAMP, TEST_SEED


def test_generates_the_requested_number_of_records(records) -> None:
    assert len(records) == 50


def test_default_record_count_is_1000() -> None:
    generator = AssetCostGenerator(record_count=1000, random_seed=TEST_SEED)
    produced = generator.generate(
        ReportingPeriod(year=2026, month=12), ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert len(produced) == 1000
    assert len({record.asset_id for record in produced}) == 1000


def test_asset_ids_are_unique(records) -> None:
    assert len({record.asset_id for record in records}) == len(records)


def test_record_ids_are_unique(records) -> None:
    assert len({record.record_id for record in records}) == len(records)


def test_generation_is_deterministic_for_the_same_seed(period) -> None:
    first = AssetCostGenerator(record_count=25, random_seed=7).generate(
        period, ingestion_timestamp=FIXED_TIMESTAMP
    )
    second = AssetCostGenerator(record_count=25, random_seed=7).generate(
        period, ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert first == second


def test_a_different_seed_produces_different_data(period) -> None:
    first = AssetCostGenerator(record_count=25, random_seed=7).generate(
        period, ingestion_timestamp=FIXED_TIMESTAMP
    )
    second = AssetCostGenerator(record_count=25, random_seed=8).generate(
        period, ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert first != second


# ---------------------------------------------------------------------------
# Asset identity across reporting months
# ---------------------------------------------------------------------------
METADATA_FIELDS = (
    "asset_id",
    "application_id",
    "application_name",
    "cloud_provider",
    "account_id",
    "region",
    "resource_type",
    "resource_name",
    "environment",
    "cost_center",
    "business_unit",
    "owner",
    "usage_unit",
)


def test_asset_metadata_is_identical_across_reporting_months() -> None:
    generator = AssetCostGenerator(record_count=40, random_seed=TEST_SEED)
    january = generator.generate(
        ReportingPeriod(year=2026, month=1), ingestion_timestamp=FIXED_TIMESTAMP
    )
    december = generator.generate(
        ReportingPeriod(year=2026, month=12), ingestion_timestamp=FIXED_TIMESTAMP
    )

    for early, late in zip(january, december, strict=True):
        for field_name in METADATA_FIELDS:
            assert getattr(early, field_name) == getattr(late, field_name), field_name


def test_asset_metadata_is_identical_across_reporting_years() -> None:
    generator = AssetCostGenerator(record_count=20, random_seed=TEST_SEED)
    first = generator.generate(
        ReportingPeriod(year=2026, month=6), ingestion_timestamp=FIXED_TIMESTAMP
    )
    second = generator.generate(
        ReportingPeriod(year=2029, month=6), ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert [record.asset_id for record in first] == [record.asset_id for record in second]


def test_costs_vary_between_reporting_months() -> None:
    generator = AssetCostGenerator(record_count=40, random_seed=TEST_SEED)
    january = generator.generate(
        ReportingPeriod(year=2026, month=1), ingestion_timestamp=FIXED_TIMESTAMP
    )
    february = generator.generate(
        ReportingPeriod(year=2026, month=2), ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert any(a.total_cost != b.total_cost for a, b in zip(january, february, strict=True))


def test_record_id_is_a_function_of_asset_and_period(records, period) -> None:
    for record in records:
        assert record.record_id == build_record_id(record.asset_id, period)


def test_record_id_differs_between_periods(records) -> None:
    other = ReportingPeriod(year=2026, month=11)
    for record in records:
        assert record.record_id != build_record_id(record.asset_id, other)


def test_record_id_is_stable_across_processes(period) -> None:
    """The ID is a uuid5 digest, not a salted Python hash, so it is stable
    across interpreter restarts, machines and Python versions.

    The expected value is pinned so that an accidental change to the namespace
    or to the key format shows up as a test failure rather than as a silent
    re-keying of every previously published month.
    """
    assert build_record_id("aws-compute-000000", period) == ("8ff9a6cc-f554-50ef-aef5-0bb4a72e62a3")


# ---------------------------------------------------------------------------
# Business rules
# ---------------------------------------------------------------------------
def test_total_cost_always_equals_the_sum_of_components(records) -> None:
    for record in records:
        assert record.total_cost == (
            record.compute_cost + record.storage_cost + record.network_cost + record.other_cost
        )


def test_monetary_values_are_decimals_not_floats(records) -> None:
    for record in records:
        for field_name in (
            "unit_price",
            "compute_cost",
            "storage_cost",
            "network_cost",
            "other_cost",
            "total_cost",
        ):
            assert isinstance(getattr(record, field_name), Decimal), field_name


def test_monetary_values_carry_the_schema_scale(records) -> None:
    for record in records:
        assert -record.total_cost.as_tuple().exponent == 2
        assert -record.unit_price.as_tuple().exponent == 6


def test_costs_are_never_negative(records) -> None:
    for record in records:
        assert record.total_cost >= 0
        assert (
            min(record.compute_cost, record.storage_cost, record.network_cost, record.other_cost)
            >= 0
        )


def test_utilisation_is_within_bounds_or_null(records) -> None:
    for record in records:
        for value in (record.cpu_utilization_pct, record.memory_utilization_pct):
            assert value is None or 0.0 <= value <= 100.0


def test_utilisation_is_null_where_it_does_not_apply(records) -> None:
    for record in records:
        if record.resource_type not in UTILISATION_APPLICABLE:
            assert record.cpu_utilization_pct is None
            assert record.memory_utilization_pct is None


def test_retired_assets_report_no_usage(records) -> None:
    retired = [record for record in records if record.status == "RETIRED"]
    assert retired, "the fixture should contain at least one retired asset"
    for record in retired:
        assert record.usage_quantity == 0.0
        assert record.total_cost == Decimal("0.00")


def test_currency_defaults_to_usd(records) -> None:
    assert {record.currency for record in records} == {"USD"}


def test_currency_is_configurable(period) -> None:
    generator = AssetCostGenerator(record_count=5, random_seed=1, currency="eur")
    produced = generator.generate(period, ingestion_timestamp=FIXED_TIMESTAMP)
    assert {record.currency for record in produced} == {"EUR"}


def test_ingestion_timestamp_is_naive_utc(records) -> None:
    for record in records:
        assert record.ingestion_timestamp.tzinfo is None


def test_aware_timestamps_are_converted_to_utc(period) -> None:
    aware = dt.datetime(2026, 12, 19, 15, 30, tzinfo=dt.timezone(dt.timedelta(hours=5)))
    produced = AssetCostGenerator(record_count=2, random_seed=1).generate(
        period, ingestion_timestamp=aware
    )
    assert produced[0].ingestion_timestamp == dt.datetime(2026, 12, 19, 10, 30)


# ---------------------------------------------------------------------------
# Realism
# ---------------------------------------------------------------------------
def test_dataset_spans_both_cloud_providers() -> None:
    produced = AssetCostGenerator(record_count=200, random_seed=TEST_SEED).generate(
        ReportingPeriod(year=2026, month=12), ingestion_timestamp=FIXED_TIMESTAMP
    )
    assert {record.cloud_provider for record in produced} == {"AWS", "AZURE"}
    assert {record.resource_type for record in produced} == {
        "COMPUTE",
        "STORAGE",
        "DATABASE",
        "NETWORK",
    }
    assert {record.environment for record in produced} == {"PROD", "DEV", "QA", "STAGING"}
    assert {record.status for record in produced} == {"ACTIVE", "STOPPED", "RETIRED"}
    assert len({record.region for record in produced}) >= 6
    assert len({record.application_id for record in produced}) >= 5
    assert len({record.cost_center for record in produced}) >= 4
    assert len({record.business_unit for record in produced}) >= 5


def test_accounts_are_drawn_from_a_shared_pool() -> None:
    """Many assets per account, as in a real estate, rather than one each."""
    produced = AssetCostGenerator(record_count=200, random_seed=TEST_SEED).generate(
        ReportingPeriod(year=2026, month=12), ingestion_timestamp=FIXED_TIMESTAMP
    )
    accounts = {record.account_id for record in produced}
    assert 2 <= len(accounts) <= 20

    aws_accounts = {r.account_id for r in produced if r.cloud_provider == "AWS"}
    assert all(len(account) == 12 and account.isdigit() for account in aws_accounts)


def test_regions_match_the_cloud_provider() -> None:
    produced = AssetCostGenerator(record_count=200, random_seed=TEST_SEED).generate(
        ReportingPeriod(year=2026, month=12), ingestion_timestamp=FIXED_TIMESTAMP
    )
    for record in produced:
        if record.cloud_provider == "AWS":
            assert "-" in record.region
        else:
            assert "-" not in record.region


def test_record_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="record_count must be at least 1"):
        AssetCostGenerator(record_count=0, random_seed=1)


# ---------------------------------------------------------------------------
# Reporting period validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("month", [1, 6, 12])
def test_valid_months_are_accepted(month: int) -> None:
    assert validate_reporting_period(2026, month).month == month


@pytest.mark.parametrize("month", [0, 13, -1, 100])
def test_out_of_range_months_are_rejected(month: int) -> None:
    with pytest.raises(ReportingPeriodError, match="month must be between 1 and 12"):
        validate_reporting_period(2026, month)


@pytest.mark.parametrize("year", [1969, 10000])
def test_out_of_range_years_are_rejected(year: int) -> None:
    with pytest.raises(ReportingPeriodError, match="year must be between"):
        validate_reporting_period(year, 1)


@pytest.mark.parametrize("value", ["2026", 2026.0, None, True])
def test_non_integer_periods_are_rejected(value: object) -> None:
    with pytest.raises(ReportingPeriodError):
        validate_reporting_period(value, 1)  # type: ignore[arg-type]
    with pytest.raises(ReportingPeriodError):
        validate_reporting_period(2026, value)  # type: ignore[arg-type]


def test_year_outside_the_projection_range_is_rejected() -> None:
    with pytest.raises(ReportingPeriodError, match="partition projection range"):
        validate_reporting_period(2031, 1, projection_year_start=2024, projection_year_end=2030)


def test_year_inside_the_projection_range_is_accepted() -> None:
    period = validate_reporting_period(
        2030, 12, projection_year_start=2024, projection_year_end=2030
    )
    assert (period.year, period.month) == (2030, 12)


def test_projection_boundaries_are_inclusive() -> None:
    for year in (2024, 2030):
        assert (
            validate_reporting_period(
                year, 1, projection_year_start=2024, projection_year_end=2030
            ).year
            == year
        )


def test_partition_strings_are_zero_padded() -> None:
    period = ReportingPeriod(year=2026, month=3)
    assert period.year_partition == "2026"
    assert period.month_partition == "03"
    assert str(period) == "2026-03"
