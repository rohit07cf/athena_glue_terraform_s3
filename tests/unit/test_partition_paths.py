"""S3 partition path construction."""

from __future__ import annotations

import pytest

from asset_cost.schema import DatasetSchema


@pytest.mark.parametrize(
    ("year", "month", "expected"),
    [
        (2026, 1, "datasets/asset_costs/year=2026/month=01"),
        (2026, 9, "datasets/asset_costs/year=2026/month=09"),
        (2026, 12, "datasets/asset_costs/year=2026/month=12"),
        (2027, 1, "datasets/asset_costs/year=2027/month=01"),
    ],
)
def test_partition_path_uses_four_digit_year_and_padded_month(
    schema: DatasetSchema, year: int, month: int, expected: str
) -> None:
    assert schema.partition_path(year, month) == expected


def test_object_key_appends_the_canonical_file_name(schema: DatasetSchema) -> None:
    assert (
        schema.object_key(2026, 12) == "datasets/asset_costs/year=2026/month=12/asset_costs.parquet"
    )


def test_every_month_produces_a_distinct_key(schema: DatasetSchema) -> None:
    keys = {schema.object_key(2026, month) for month in range(1, 13)}
    assert len(keys) == 12


def test_partition_path_matches_the_projection_template(schema: DatasetSchema) -> None:
    """The Glue table's storage.location.template is
    `<location>year=${year}/month=${month}/`; a mismatch between that and the
    paths written here makes projected partitions resolve to nothing."""
    rendered = f"{schema.prefix}/year={2026:04d}/month={3:02d}"
    assert schema.partition_path(2026, 3) == rendered
