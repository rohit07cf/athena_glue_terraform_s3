"""Parquet serialisation and round-tripping."""

from __future__ import annotations

import io
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from asset_cost.errors import ValidationError
from asset_cost.parquet_writer import ParquetWriter
from asset_cost.schema import DatasetSchema


def test_file_contains_exactly_26_physical_columns(parquet_bytes: bytes) -> None:
    reader = pq.ParquetFile(io.BytesIO(parquet_bytes))
    assert len(reader.schema_arrow) == 26


def test_file_excludes_the_partition_keys(parquet_bytes: bytes) -> None:
    """year and month live in the S3 path; writing them into the file as well
    would let the two disagree."""
    names = set(pq.ParquetFile(io.BytesIO(parquet_bytes)).schema_arrow.names)
    assert "year" not in names
    assert "month" not in names


def test_column_names_and_order_round_trip(parquet_bytes: bytes, schema: DatasetSchema) -> None:
    reader = pq.ParquetFile(io.BytesIO(parquet_bytes))
    assert reader.schema_arrow.names == list(schema.column_names)


def test_column_types_round_trip(parquet_bytes: bytes, schema: DatasetSchema) -> None:
    actual = pq.ParquetFile(io.BytesIO(parquet_bytes)).schema_arrow
    expected = schema.to_arrow_schema()
    for field in expected:
        assert actual.field(field.name).type == field.type, field.name


def test_row_count_matches_the_record_count(parquet_bytes: bytes, records) -> None:
    assert pq.ParquetFile(io.BytesIO(parquet_bytes)).metadata.num_rows == len(records)


def test_compression_is_snappy(parquet_bytes: bytes) -> None:
    metadata = pq.ParquetFile(io.BytesIO(parquet_bytes)).metadata
    for group_index in range(metadata.num_row_groups):
        group = metadata.row_group(group_index)
        for column_index in range(group.num_columns):
            assert group.column(column_index).compression.upper() == "SNAPPY"


def test_values_survive_the_round_trip(parquet_bytes: bytes, records) -> None:
    table = pq.read_table(io.BytesIO(parquet_bytes))
    rows = table.to_pylist()
    assert len(rows) == len(records)

    for row, record in zip(rows, records, strict=True):
        assert row["record_id"] == record.record_id
        assert row["asset_id"] == record.asset_id
        assert row["total_cost"] == record.total_cost
        assert row["unit_price"] == record.unit_price
        assert row["ingestion_timestamp"] == record.ingestion_timestamp
        if record.cpu_utilization_pct is None:
            assert row["cpu_utilization_pct"] is None
        else:
            assert row["cpu_utilization_pct"] == pytest.approx(record.cpu_utilization_pct)


def test_decimals_round_trip_as_decimals_not_floats(parquet_bytes: bytes) -> None:
    rows = pq.read_table(io.BytesIO(parquet_bytes)).to_pylist()
    assert all(isinstance(row["total_cost"], Decimal) for row in rows)
    assert all(isinstance(row["unit_price"], Decimal) for row in rows)


def test_total_cost_invariant_holds_after_the_round_trip(parquet_bytes: bytes) -> None:
    rows = pq.read_table(io.BytesIO(parquet_bytes)).to_pylist()
    for row in rows:
        assert row["total_cost"] == (
            row["compute_cost"] + row["storage_cost"] + row["network_cost"] + row["other_cost"]
        )


def test_nulls_round_trip_for_inapplicable_utilisation(parquet_bytes: bytes, records) -> None:
    rows = pq.read_table(io.BytesIO(parquet_bytes)).to_pylist()
    expected_nulls = sum(1 for record in records if record.cpu_utilization_pct is None)
    actual_nulls = sum(1 for row in rows if row["cpu_utilization_pct"] is None)
    assert actual_nulls == expected_nulls
    assert expected_nulls > 0, "the fixture should contain at least one null utilisation"


def test_nullability_is_enforced_by_the_arrow_schema(schema: DatasetSchema) -> None:
    arrow_schema = schema.to_arrow_schema()
    assert not arrow_schema.field("record_id").nullable
    assert arrow_schema.field("cpu_utilization_pct").nullable


def test_output_is_byte_identical_for_identical_input(writer: ParquetWriter, records) -> None:
    assert writer.write_bytes(records) == writer.write_bytes(records)


def test_describe_reports_the_file_shape(writer: ParquetWriter, parquet_bytes: bytes) -> None:
    described = writer.describe(parquet_bytes)
    assert described["num_columns"] == 26
    assert described["num_rows"] == 50
    assert described["compression"] == "snappy"


def test_assert_matches_schema_accepts_a_valid_file(
    writer: ParquetWriter, parquet_bytes: bytes
) -> None:
    writer.assert_matches_schema(parquet_bytes)


def test_assert_matches_schema_rejects_wrong_columns(writer: ParquetWriter) -> None:
    table = pa.table({"unexpected": pa.array([1, 2, 3])})
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    with pytest.raises(ValidationError, match="column names do not match"):
        writer.assert_matches_schema(buffer.getvalue())


def test_assert_matches_schema_rejects_wrong_types(
    writer: ParquetWriter, schema: DatasetSchema, records
) -> None:
    """A float total_cost would silently lose exactness in Athena."""
    rows = [record.to_row() for record in records]
    fields = [
        pa.field("total_cost", pa.float64()) if field.name == "total_cost" else field
        for field in schema.to_arrow_schema()
    ]
    degraded = pa.Table.from_arrays(
        [
            pa.array(
                [
                    float(row[field.name]) if field.name == "total_cost" else row[field.name]
                    for row in rows
                ],
                type=field.type,
            )
            for field in fields
        ],
        schema=pa.schema(fields),
    )
    buffer = io.BytesIO()
    pq.write_table(degraded, buffer)
    with pytest.raises(ValidationError, match="column types do not match"):
        writer.assert_matches_schema(buffer.getvalue())


def test_empty_dataset_is_rejected(writer: ParquetWriter) -> None:
    with pytest.raises(ValidationError, match="empty dataset"):
        writer.write_bytes([])


def test_parquet_format_version_supports_the_logical_types(parquet_bytes: bytes) -> None:
    """Decimal and TIMESTAMP(MICROS) need format 2.x; 1.0 would downgrade them."""
    metadata = pq.ParquetFile(io.BytesIO(parquet_bytes)).metadata
    assert metadata.format_version.startswith("2.")
