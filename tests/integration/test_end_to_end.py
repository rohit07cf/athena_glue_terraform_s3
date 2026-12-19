"""Live AWS end-to-end verification.

Opt-in: set ``ASSET_COST_RUN_INTEGRATION=1`` against a deployed stack. These
tests invoke the real Lambda, read real S3 objects and run real Athena queries,
so they cost money (a few cents) and take a couple of minutes.

Run with:

    eval "$(./scripts/verify.sh --export-env)"
    ASSET_COST_RUN_INTEGRATION=1 pytest tests/integration -v
"""

from __future__ import annotations

import io
import json
from decimal import Decimal

import pyarrow.parquet as pq
import pytest

from asset_cost.athena_client import AthenaQueryClient
from asset_cost.config import AppConfig
from asset_cost.models import IngestionRequest
from asset_cost.s3_client import S3DatasetClient
from asset_cost.schema import DatasetSchema
from asset_cost.service import IngestionService
from tests.integration.conftest import EXPECTED_RECORDS_PER_MONTH

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Lambda invocation
# ---------------------------------------------------------------------------
def test_lambda_invocation_succeeds(
    lambda_client, lambda_function_name: str, reporting_period: tuple[int, int]
) -> None:
    year, month = reporting_period
    response = lambda_client.invoke(
        FunctionName=lambda_function_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(
            {
                "year": year,
                "month": month,
                "record_count": EXPECTED_RECORDS_PER_MONTH,
                "random_seed": 42,
            }
        ).encode(),
    )

    assert "FunctionError" not in response, response.get("FunctionError")
    payload = json.loads(response["Payload"].read())
    assert payload["status"] == "SUCCEEDED", payload
    assert payload["record_count"] == EXPECTED_RECORDS_PER_MONTH
    assert payload["parquet_columns"] == 26
    assert payload["athena_columns"] == 28
    assert payload["s3_uri"].endswith(f"year={year:04d}/month={month:02d}/asset_costs.parquet")


def test_lambda_rejects_an_invalid_payload(lambda_client, lambda_function_name: str) -> None:
    response = lambda_client.invoke(
        FunctionName=lambda_function_name,
        InvocationType="RequestResponse",
        Payload=json.dumps({"year": 2026, "month": 13}).encode(),
    )
    payload = json.loads(response["Payload"].read())
    assert payload["status"] == "FAILED"


# ---------------------------------------------------------------------------
# S3 object verification
# ---------------------------------------------------------------------------
def test_the_monthly_parquet_object_exists(
    live_s3: S3DatasetClient, reporting_period: tuple[int, int]
) -> None:
    year, month = reporting_period
    head = live_s3.head_monthly_snapshot(year, month)
    assert head is not None, f"no snapshot for {year:04d}-{month:02d}"
    assert head["ContentLength"] > 0


def test_the_partition_holds_exactly_one_object(
    live_s3: S3DatasetClient, reporting_period: tuple[int, int]
) -> None:
    year, month = reporting_period
    assert live_s3.list_partition_objects(year, month) == [live_s3.object_key(year, month)]


def test_the_object_has_26_columns_and_the_expected_types(
    live_s3: S3DatasetClient,
    live_schema: DatasetSchema,
    reporting_period: tuple[int, int],
) -> None:
    year, month = reporting_period
    data = live_s3.get_monthly_snapshot(year, month)
    reader = pq.ParquetFile(io.BytesIO(data))

    assert len(reader.schema_arrow) == 26
    assert reader.schema_arrow.names == list(live_schema.column_names)
    assert reader.metadata.num_rows == EXPECTED_RECORDS_PER_MONTH

    expected = live_schema.to_arrow_schema()
    for field in expected:
        assert reader.schema_arrow.field(field.name).type == field.type, field.name

    group = reader.metadata.row_group(0)
    assert group.column(0).compression.upper() == "SNAPPY"


def test_the_object_excludes_the_partition_columns(
    live_s3: S3DatasetClient, reporting_period: tuple[int, int]
) -> None:
    year, month = reporting_period
    data = live_s3.get_monthly_snapshot(year, month)
    names = set(pq.ParquetFile(io.BytesIO(data)).schema_arrow.names)
    assert not names & {"year", "month"}


# ---------------------------------------------------------------------------
# Glue catalog
# ---------------------------------------------------------------------------
def test_the_glue_table_exposes_28_columns(glue_client, live_config: AppConfig) -> None:
    table = glue_client.get_table(
        DatabaseName=live_config.glue_database, Name=live_config.glue_table
    )["Table"]

    physical = table["StorageDescriptor"]["Columns"]
    partitions = table["PartitionKeys"]

    assert len(physical) == 26
    assert len(partitions) == 2
    assert len(physical) + len(partitions) == 28
    assert [key["Name"] for key in partitions] == ["year", "month"]


def test_the_glue_table_matches_the_canonical_schema(
    glue_client, live_config: AppConfig, live_schema: DatasetSchema
) -> None:
    table = glue_client.get_table(
        DatabaseName=live_config.glue_database, Name=live_config.glue_table
    )["Table"]
    catalog_columns = [
        (column["Name"], column["Type"]) for column in table["StorageDescriptor"]["Columns"]
    ]
    expected = [(column.name, column.type) for column in live_schema.columns]
    assert catalog_columns == expected


def test_the_glue_table_is_external_parquet(glue_client, live_config: AppConfig) -> None:
    table = glue_client.get_table(
        DatabaseName=live_config.glue_database, Name=live_config.glue_table
    )["Table"]

    assert table["TableType"] == "EXTERNAL_TABLE"
    assert table["Parameters"]["classification"] == "parquet"
    serde = table["StorageDescriptor"]["SerdeInfo"]["SerializationLibrary"]
    assert serde == "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"


def test_partition_projection_is_configured(glue_client, live_config: AppConfig) -> None:
    parameters = glue_client.get_table(
        DatabaseName=live_config.glue_database, Name=live_config.glue_table
    )["Table"]["Parameters"]

    assert parameters["projection.enabled"] == "true"
    assert parameters["projection.year.type"] == "integer"
    assert parameters["projection.year.digits"] == "4"
    assert parameters["projection.month.type"] == "integer"
    assert parameters["projection.month.digits"] == "2"
    assert parameters["projection.month.range"] == "1,12"
    assert "${year}" in parameters["storage.location.template"]
    assert "${month}" in parameters["storage.location.template"]


def test_no_partitions_are_registered_in_the_catalog(glue_client, live_config: AppConfig) -> None:
    """Projection means the catalog holds no partition metadata at all, which
    is what makes a new month queryable with no catalog maintenance."""
    response = glue_client.get_partitions(
        DatabaseName=live_config.glue_database, TableName=live_config.glue_table
    )
    assert response["Partitions"] == []


# ---------------------------------------------------------------------------
# Athena queries
# ---------------------------------------------------------------------------
def test_a_single_month_returns_exactly_1000_records(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    year, month = reporting_period
    count = live_athena.execute_scalar(
        f"SELECT COUNT(*) FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}'"
    )
    assert int(count or 0) == EXPECTED_RECORDS_PER_MONTH


def test_a_new_month_is_queryable_without_catalog_maintenance(
    live_service: IngestionService,
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
) -> None:
    """Upload a month, then query it immediately. No crawler, no MSCK REPAIR."""
    year, month = live_config.projection_year_end, 11
    live_service.run(IngestionRequest(year=year, month=month, record_count=100, random_seed=4242))
    count = live_athena.execute_scalar(
        f"SELECT COUNT(*) FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}'"
    )
    assert int(count or 0) == 100


def test_reprocessing_a_month_does_not_increase_its_record_count(
    live_service: IngestionService,
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    year, month = reporting_period
    sql = (
        f"SELECT COUNT(*) FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}'"
    )
    before = int(live_athena.execute_scalar(sql) or 0)

    live_service.run(
        IngestionRequest(
            year=year, month=month, record_count=EXPECTED_RECORDS_PER_MONTH, random_seed=42
        )
    )

    after = int(live_athena.execute_scalar(sql) or 0)
    assert after == before == EXPECTED_RECORDS_PER_MONTH


def test_twelve_months_hold_twelve_thousand_records(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    """Requires `make seed`, which populates the whole reporting year."""
    year, _ = reporting_period
    result = live_athena.execute(
        f"SELECT month, COUNT(*) AS record_count FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' GROUP BY month ORDER BY month"
    )
    counts = {row["month"]: int(row["record_count"] or 0) for row in result.rows}

    assert len(counts) == 12, f"expected 12 populated months, found {sorted(counts)}"
    assert set(counts) == {f"{month:02d}" for month in range(1, 13)}
    assert all(count == EXPECTED_RECORDS_PER_MONTH for count in counts.values()), counts
    assert sum(counts.values()) == 12 * EXPECTED_RECORDS_PER_MONTH


def test_monthly_partitions_are_discoverable_through_athena(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    year, _ = reporting_period
    result = live_athena.execute(
        f"SELECT DISTINCT year, month FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' ORDER BY month"
    )
    assert {row["month"] for row in result.rows} == {f"{m:02d}" for m in range(1, 13)}


def test_partition_pruning_reduces_data_scanned(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    """One month must scan materially less than the whole year. This is the
    observable proof that partition projection is pruning rather than Athena
    reading everything and filtering afterwards."""
    year, month = reporting_period

    one_month = live_athena.execute(
        f"SELECT COUNT(*) FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}'"
    )
    whole_year = live_athena.execute(
        f"SELECT COUNT(*) FROM {live_config.qualified_table} WHERE year = '{year:04d}'"
    )

    assert one_month.statistics.data_scanned_bytes > 0
    assert whole_year.statistics.data_scanned_bytes > one_month.statistics.data_scanned_bytes
    # Twelve equally sized months: one month should be roughly a twelfth.
    assert one_month.statistics.data_scanned_bytes < (whole_year.statistics.data_scanned_bytes / 4)


def test_aggregate_costs_match_the_generated_source_data(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    live_service: IngestionService,
    reporting_period: tuple[int, int],
) -> None:
    """Re-generate the month locally with the same seed and compare the total
    against what Athena reports, which validates the whole path end to end."""
    year, month = reporting_period
    records, _ = live_service.generate_records(
        IngestionRequest(
            year=year, month=month, record_count=EXPECTED_RECORDS_PER_MONTH, random_seed=42
        )
    )
    expected_total = sum(record.total_cost for record in records)

    reported = live_athena.execute_scalar(
        f"SELECT SUM(total_cost) FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}'"
    )
    assert Decimal(reported or "0") == expected_total


def test_month_over_month_analysis_returns_comparable_months(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    repo_root,
    reporting_period: tuple[int, int],
) -> None:
    year, _ = reporting_period
    sql = (repo_root / "queries" / "month_over_month.sql").read_text(encoding="utf-8")
    sql = sql.replace("year = '2026'", f"year = '{year:04d}'")

    result = live_athena.execute(sql)
    assert result.row_count == 12
    assert result.rows[0]["previous_month_cost"] is None
    assert all(row["previous_month_cost"] is not None for row in result.rows[1:])
    assert all(row["cost_change"] is not None for row in result.rows[1:])


def test_the_data_validation_gate_passes(
    live_athena: AthenaQueryClient, repo_root, reporting_period: tuple[int, int]
) -> None:
    year, month = reporting_period
    sql = (repo_root / "queries" / "data_validation.sql").read_text(encoding="utf-8")
    sql = sql.replace("year = '2026'", f"year = '{year:04d}'").replace(
        "month = '12'", f"month = '{month:02d}'"
    )

    result = live_athena.execute(sql)
    failures = [row for row in result.rows if row["verdict"] != "PASS"]
    assert not failures, failures
    assert result.row_count == 8


def test_every_shipped_query_executes(
    live_athena: AthenaQueryClient, repo_root, reporting_period: tuple[int, int]
) -> None:
    """A smoke test that each .sql file in the repository is valid against the
    deployed catalog, not just syntactically parseable."""
    year, month = reporting_period
    for path in sorted((repo_root / "queries").glob("*.sql")):
        sql = path.read_text(encoding="utf-8")
        sql = sql.replace("year = '2026'", f"year = '{year:04d}'").replace(
            "month = '12'", f"month = '{month:02d}'"
        )
        result = live_athena.execute(sql, max_rows=5)
        assert result.statistics.total_time_ms >= 0, path.name


def test_utilisation_metrics_are_queryable(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    year, month = reporting_period
    result = live_athena.execute(
        "SELECT resource_type, "
        "       COUNT(*) AS asset_count, "
        "       COUNT(cpu_utilization_pct) AS reporting_cpu, "
        "       ROUND(AVG(cpu_utilization_pct), 2) AS avg_cpu "
        f"FROM {live_config.qualified_table} "
        f"WHERE year = '{year:04d}' AND month = '{month:02d}' "
        "GROUP BY resource_type ORDER BY resource_type"
    )
    by_type = {row["resource_type"]: row for row in result.rows}
    assert set(by_type) == {"COMPUTE", "STORAGE", "DATABASE", "NETWORK"}

    # Storage and network assets carry no utilisation measurement at all.
    assert int(by_type["STORAGE"]["reporting_cpu"] or 0) == 0
    assert int(by_type["NETWORK"]["reporting_cpu"] or 0) == 0
    assert int(by_type["COMPUTE"]["reporting_cpu"] or 0) > 0
    assert 0.0 <= float(by_type["COMPUTE"]["avg_cpu"] or 0.0) <= 100.0


def test_application_level_cost_aggregation_reconciles(
    live_athena: AthenaQueryClient,
    live_config: AppConfig,
    reporting_period: tuple[int, int],
) -> None:
    year, month = reporting_period
    where = f"WHERE year = '{year:04d}' AND month = '{month:02d}'"

    by_application = live_athena.execute(
        "SELECT application_id, SUM(total_cost) AS application_cost "
        f"FROM {live_config.qualified_table} {where} GROUP BY application_id"
    )
    grand_total = live_athena.execute_scalar(
        f"SELECT SUM(total_cost) FROM {live_config.qualified_table} {where}"
    )

    summed = sum(Decimal(row["application_cost"] or "0") for row in by_application.rows)
    assert summed == Decimal(grand_total or "0")
