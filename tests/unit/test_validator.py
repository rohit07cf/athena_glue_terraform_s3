"""Dataset-level validation."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest
from pydantic import ValidationError as PydanticValidationError

from asset_cost.errors import ValidationError
from asset_cost.models import AssetCostRecord, ReportingPeriod
from asset_cost.schema import DatasetSchema
from asset_cost.validator import DatasetValidator


@pytest.fixture
def validator(schema) -> DatasetValidator:
    return DatasetValidator(schema, expected_currency="USD")


def _mutate(record: AssetCostRecord, **changes: object) -> AssetCostRecord:
    """Rebuild a record with changed fields, bypassing model validation.

    The dataset validator is the last line of defence; these tests have to be
    able to construct records the model itself would reject.
    """
    return AssetCostRecord.model_construct(**{**record.to_row(), **changes})


def test_a_generated_month_validates(validator, records, period) -> None:
    validator.validate(records, period, expected_record_count=len(records))


def test_an_empty_dataset_is_rejected(validator, period) -> None:
    with pytest.raises(ValidationError, match="no records"):
        validator.validate([], period)


def test_a_wrong_record_count_is_rejected(validator, records, period) -> None:
    with pytest.raises(ValidationError, match="expected 999 records"):
        validator.validate(records, period, expected_record_count=999)


def test_duplicate_asset_ids_are_detected(validator, records, period) -> None:
    duplicated = [*records, records[0]]
    with pytest.raises(ValidationError, match="duplicate asset_id"):
        validator.validate(duplicated, period)


def test_duplicate_record_ids_are_detected(validator, records, period) -> None:
    clone = _mutate(records[1], record_id=records[0].record_id)
    with pytest.raises(ValidationError, match="duplicate record_id"):
        validator.validate([records[0], clone, *records[2:]], period)


def test_a_record_id_from_the_wrong_period_is_detected(validator, records, period) -> None:
    wrong = _mutate(records[0], record_id="00000000-0000-5000-8000-000000000000")
    with pytest.raises(ValidationError, match="does not match the deterministic ID"):
        validator.validate([wrong, *records[1:]], period)


def test_the_period_must_match_the_records(validator, records) -> None:
    """Publishing November's records into December's partition is the
    highest-impact mistake this pipeline can make, so it is checked."""
    with pytest.raises(ValidationError, match="does not match the deterministic ID"):
        validator.validate(records, ReportingPeriod(year=2026, month=11))


def test_a_broken_total_cost_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], total_cost=Decimal("9999.99"))
    with pytest.raises(ValidationError, match="!= sum of components"):
        validator.validate([broken, *records[1:]], period)


def test_out_of_range_utilisation_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], cpu_utilization_pct=120.0)
    with pytest.raises(ValidationError, match="outside 0-100"):
        validator.validate([broken, *records[1:]], period)


def test_negative_utilisation_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], memory_utilization_pct=-1.0)
    with pytest.raises(ValidationError, match="outside 0-100"):
        validator.validate([broken, *records[1:]], period)


def test_a_negative_unit_price_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], unit_price=Decimal("-0.000001"))
    with pytest.raises(ValidationError, match="unit_price is negative"):
        validator.validate([broken, *records[1:]], period)


def test_an_unexpected_currency_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], currency="GBP")
    with pytest.raises(ValidationError, match="currency GBP"):
        validator.validate([broken, *records[1:]], period)


def test_a_timezone_aware_timestamp_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], ingestion_timestamp=dt.datetime(2026, 12, 19, tzinfo=dt.UTC))
    with pytest.raises(ValidationError, match="timezone-naive UTC"):
        validator.validate([broken, *records[1:]], period)


def test_a_null_in_a_non_nullable_column_is_detected(validator, records, period) -> None:
    broken = _mutate(records[0], region=None)
    with pytest.raises(ValidationError, match="region must not be null"):
        validator.validate([broken, *records[1:]], period)


def test_a_null_in_a_nullable_column_is_accepted(validator, records, period) -> None:
    relaxed = _mutate(records[0], cpu_utilization_pct=None, memory_utilization_pct=None)
    validator.validate([relaxed, *records[1:]], period)


def test_a_missing_column_is_detected(validator, records, period) -> None:
    row = records[0].to_row()
    row.pop("region")
    broken = AssetCostRecord.model_construct(**row)
    with pytest.raises(ValidationError, match="missing schema columns"):
        validator.validate([broken, *records[1:]], period)


def test_the_model_itself_rejects_unknown_fields() -> None:
    """`extra="forbid"` is what keeps an unexpected column from ever reaching
    the writer, so the guarantee is asserted here rather than only in the
    dataset validator."""
    with pytest.raises(PydanticValidationError, match="surprise"):
        AssetCostRecord.model_validate({"surprise": "boom"})


def test_schema_drift_dropping_a_column_is_detected(schema_path, records, period) -> None:
    """If the canonical schema loses a column the model still produces, the
    records carry a field the catalog knows nothing about."""
    document = json.loads(schema_path.read_text(encoding="utf-8"))
    document["columns"] = [column for column in document["columns"] if column["name"] != "owner"]
    drifted = DatasetValidator(DatasetSchema(document), expected_currency="USD")
    with pytest.raises(ValidationError, match="absent from the schema"):
        drifted.validate(records, period)


def test_issues_are_capped_so_the_error_stays_readable(validator, records, period) -> None:
    broken = [_mutate(record, total_cost=Decimal("1.00")) for record in records]
    with pytest.raises(ValidationError) as excinfo:
        validator.validate(broken, period)
    assert len(excinfo.value.issues) <= 50


def test_currency_check_is_skipped_when_not_configured(schema, records, period) -> None:
    permissive = DatasetValidator(schema, expected_currency=None)
    mixed = _mutate(records[0], currency="EUR")
    permissive.validate([mixed, *records[1:]], period)
