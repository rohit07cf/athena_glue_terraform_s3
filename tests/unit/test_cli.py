"""Local CLI, exercised through its argument parser and command handlers."""

from __future__ import annotations

import json
from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

from asset_cost import cli
from asset_cost.config import AppConfig

BUCKET = "test-asset-cost-data"


@pytest.fixture
def cli_env(aws_credentials, monkeypatch, schema_path) -> Iterator[None]:
    monkeypatch.setenv("ASSET_COST_DATA_BUCKET", BUCKET)
    monkeypatch.setenv("ASSET_COST_SCHEMA_PATH", str(schema_path))
    monkeypatch.setenv("ASSET_COST_RECORD_COUNT", "20")
    monkeypatch.setenv("ASSET_COST_RANDOM_SEED", "42")
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_START", "2024")
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_END", "2030")
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield


def _run(capsys, *argv: str) -> tuple[int, dict, str]:
    """Run the CLI and return (exit code, parsed stdout JSON, stderr)."""
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    payload = json.loads(captured.out) if captured.out.strip() else {}
    return code, payload, captured.err


def test_describe_reports_the_schema_shape(cli_env, capsys) -> None:
    code, payload, _stderr = _run(capsys, "describe")
    assert code == 0
    assert payload["parquet_columns"] == 26
    assert payload["athena_columns"] == 28
    assert payload["partition_keys"] == ["year", "month"]


def test_ingest_uploads_a_month(cli_env, capsys) -> None:
    code, payload, _stderr = _run(capsys, "ingest", "--year", "2026", "--month", "12")
    assert code == 0
    assert payload["status"] == "SUCCEEDED"
    assert payload["record_count"] == 20
    assert payload["s3_uri"].endswith("year=2026/month=12/asset_costs.parquet")


def test_ingest_dry_run_uploads_nothing(cli_env, capsys) -> None:
    code, payload, _stderr = _run(capsys, "ingest", "--year", "2026", "--month", "12", "--dry-run")
    assert code == 0
    assert payload["s3_uri"] is None
    assert payload["dry_run"] is True


def test_ingest_writes_a_local_file(cli_env, capsys, tmp_path) -> None:
    target = tmp_path / "nested" / "asset_costs.parquet"
    code, payload, _stderr = _run(
        capsys, "ingest", "--year", "2026", "--month", "12", "--output", str(target)
    )
    assert code == 0
    assert payload["uploaded"] is False
    assert target.is_file()
    assert target.stat().st_size == payload["parquet_size_bytes"]


def test_ingest_rejects_a_year_outside_the_projection_range(cli_env, capsys) -> None:
    code, _, stderr = _run(capsys, "ingest", "--year", "2031", "--month", "1")
    assert code == 1
    assert "projection range" in stderr


def test_seed_ingests_a_month_range(cli_env, capsys) -> None:
    code, payload, _stderr = _run(
        capsys, "seed", "--year", "2026", "--start-month", "1", "--end-month", "3"
    )
    assert code == 0
    assert payload["months_ingested"] == 3
    assert payload["total_records"] == 60


def test_seed_populates_twelve_partitions(cli_env, capsys) -> None:
    code, payload, _stderr = _run(capsys, "seed", "--year", "2026", "--record-count", "5")
    assert code == 0
    assert payload["months_ingested"] == 12
    assert payload["total_records"] == 60


def test_seed_rejects_an_inverted_month_range(cli_env, capsys) -> None:
    code, _, stderr = _run(
        capsys, "seed", "--year", "2026", "--start-month", "9", "--end-month", "3"
    )
    assert code == 1
    assert "invalid month range" in stderr


def test_partitions_lists_what_was_ingested(cli_env, capsys) -> None:
    cli.main(["seed", "--year", "2026", "--start-month", "1", "--end-month", "2"])
    capsys.readouterr()
    code, payload, _stderr = _run(capsys, "partitions")
    assert code == 0
    assert payload["partition_count"] == 2
    assert payload["partitions"] == [
        {"year": "2026", "month": "01"},
        {"year": "2026", "month": "02"},
    ]


def test_partitions_can_assert_an_expected_count(cli_env, capsys) -> None:
    cli.main(["seed", "--year", "2026", "--start-month", "1", "--end-month", "2"])
    capsys.readouterr()
    assert cli.main(["partitions", "--expect-count", "2"]) == 0
    capsys.readouterr()
    assert cli.main(["partitions", "--expect-count", "12"]) == 1


def test_describe_inspects_a_local_parquet_file(cli_env, capsys, tmp_path) -> None:
    target = tmp_path / "asset_costs.parquet"
    cli.main(["ingest", "--year", "2026", "--month", "12", "--output", str(target)])
    capsys.readouterr()
    code, payload, _stderr = _run(capsys, "describe", "--parquet", str(target))
    assert code == 0
    assert payload["num_columns"] == 26
    assert payload["num_rows"] == 20
    assert payload["compression"] == "snappy"


def test_an_unknown_command_exits_non_zero(cli_env) -> None:
    with pytest.raises(SystemExit):
        cli.main(["nonsense"])


def test_a_missing_required_argument_exits_non_zero(cli_env) -> None:
    with pytest.raises(SystemExit):
        cli.main(["ingest", "--year", "2026"])


def test_query_requires_sql_or_a_file(cli_env) -> None:
    with pytest.raises(SystemExit):
        cli.main(["query"])


def test_query_runs_through_the_athena_client(cli_env, capsys, monkeypatch) -> None:
    from asset_cost.athena_client import QueryResult, QueryStatistics
    from asset_cost.service import IngestionService

    fake_result = QueryResult(
        query_execution_id="qid-0001",
        columns=("record_count",),
        rows=({"record_count": "1000"},),
        statistics=QueryStatistics(131072, 820, 95, 41, 956),
    )

    class FakeClient:
        def execute(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
            assert "COUNT(*)" in sql
            assert max_rows == 100
            return fake_result

    monkeypatch.setattr(IngestionService, "athena_client", lambda _self: FakeClient())
    code, payload, _stderr = _run(capsys, "query", "--sql", "SELECT COUNT(*) FROM t")
    assert code == 0
    assert payload["row_count"] == 1
    assert payload["data_scanned_mb"] == 0.125
    assert payload["rows"] == [{"record_count": "1000"}]


def test_query_reads_a_sql_file(cli_env, capsys, monkeypatch, repo_root) -> None:
    from asset_cost.athena_client import QueryResult, QueryStatistics
    from asset_cost.service import IngestionService

    seen: dict[str, str] = {}

    class FakeClient:
        def execute(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
            seen["sql"] = sql
            return QueryResult("qid", ("c",), ({"c": "1"},), QueryStatistics(0, 0, 0, 0, 0))

    monkeypatch.setattr(IngestionService, "athena_client", lambda _self: FakeClient())
    code, _, _stderr = _run(
        capsys, "query", "--file", str(repo_root / "queries" / "count_monthly_assets.sql")
    )
    assert code == 0
    assert "cost_analytics.asset_costs" in seen["sql"]


def test_the_parser_defaults_come_from_configuration(config: AppConfig) -> None:
    parser = cli.build_parser(config)
    args = parser.parse_args(["ingest", "--year", "2026", "--month", "1"])
    assert args.record_count == config.record_count
    assert args.random_seed == config.random_seed
