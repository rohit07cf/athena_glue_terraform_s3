"""Canonical schema loading and PyArrow mapping."""

from __future__ import annotations

import json

import pyarrow as pa
import pytest

from asset_cost.errors import SchemaError
from asset_cost.schema import DatasetSchema, hive_type_to_arrow

EXPECTED_COLUMNS = (
    "record_id",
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
    "usage_quantity",
    "usage_unit",
    "unit_price",
    "compute_cost",
    "storage_cost",
    "network_cost",
    "other_cost",
    "total_cost",
    "currency",
    "cpu_utilization_pct",
    "memory_utilization_pct",
    "status",
    "ingestion_timestamp",
)


def test_schema_declares_exactly_26_physical_columns(schema: DatasetSchema) -> None:
    assert len(schema.columns) == 26


def test_schema_declares_two_partition_keys(schema: DatasetSchema) -> None:
    assert schema.partition_key_names == ("year", "month")


def test_athena_exposes_exactly_28_columns(schema: DatasetSchema) -> None:
    assert len(schema.queryable_column_names) == 28


def test_column_names_and_order_match_the_specification(schema: DatasetSchema) -> None:
    assert schema.column_names == EXPECTED_COLUMNS


def test_partition_keys_are_not_physical_columns(schema: DatasetSchema) -> None:
    assert not set(schema.partition_key_names) & set(schema.column_names)


@pytest.mark.parametrize(
    ("column", "expected_type"),
    [
        ("record_id", pa.string()),
        ("usage_quantity", pa.float64()),
        ("unit_price", pa.decimal128(18, 6)),
        ("compute_cost", pa.decimal128(18, 2)),
        ("total_cost", pa.decimal128(18, 2)),
        ("cpu_utilization_pct", pa.float64()),
        ("ingestion_timestamp", pa.timestamp("us")),
    ],
)
def test_hive_types_map_to_the_exact_arrow_type(
    schema: DatasetSchema, column: str, expected_type: pa.DataType
) -> None:
    assert schema.to_arrow_schema().field(column).type == expected_type


def test_timestamp_is_timezone_naive(schema: DatasetSchema) -> None:
    """A tz-aware Arrow type makes Parquet set isAdjustedToUTC, which changes
    how Athena interprets the value. The schema must stay naive."""
    field = schema.to_arrow_schema().field("ingestion_timestamp")
    assert field.type.tz is None


def test_only_utilisation_columns_are_nullable(schema: DatasetSchema) -> None:
    assert schema.nullable_column_names == frozenset(
        {"cpu_utilization_pct", "memory_utilization_pct"}
    )


def test_decimal_precision_and_scale_are_parsed(schema: DatasetSchema) -> None:
    unit_price = schema.column("unit_price")
    assert (unit_price.decimal_precision, unit_price.decimal_scale) == (18, 6)
    total_cost = schema.column("total_cost")
    assert (total_cost.decimal_precision, total_cost.decimal_scale) == (18, 2)


def test_unknown_hive_type_is_rejected() -> None:
    with pytest.raises(SchemaError, match="unsupported Hive type"):
        hive_type_to_arrow("struct<a:int>")


def test_decimal_precision_above_38_is_rejected() -> None:
    with pytest.raises(SchemaError, match="exceeds the Parquet maximum"):
        hive_type_to_arrow("decimal(40,2)")


def test_missing_schema_file_is_reported_clearly(tmp_path) -> None:
    with pytest.raises(SchemaError, match="canonical schema not found"):
        DatasetSchema.from_path(tmp_path / "absent.json")


def test_invalid_json_is_reported_clearly(tmp_path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(SchemaError, match="not valid JSON"):
        DatasetSchema.from_path(broken)


def test_missing_required_key_is_reported_clearly(tmp_path) -> None:
    incomplete = tmp_path / "incomplete.json"
    incomplete.write_text(json.dumps({"schema_version": "1.0.0"}), encoding="utf-8")
    with pytest.raises(SchemaError, match="missing required key"):
        DatasetSchema.from_path(incomplete)


def test_duplicate_column_names_are_rejected(schema_path, tmp_path) -> None:
    document = json.loads(schema_path.read_text(encoding="utf-8"))
    document["columns"].append(dict(document["columns"][0]))
    path = tmp_path / "dupes.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SchemaError, match="duplicate physical column names"):
        DatasetSchema.from_path(path)


def test_partition_key_colliding_with_a_column_is_rejected(schema_path, tmp_path) -> None:
    document = json.loads(schema_path.read_text(encoding="utf-8"))
    document["partition_keys"].append({"name": "record_id", "type": "string"})
    path = tmp_path / "collision.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SchemaError, match="must not also be declared"):
        DatasetSchema.from_path(path)
