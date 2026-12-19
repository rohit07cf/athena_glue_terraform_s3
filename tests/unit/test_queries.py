"""The repository's Athena SQL files.

These are parsed with the Trino dialect (Athena engine v3 is Trino-based) so a
syntax error is caught locally instead of at query time, and checked for the
partition filters that keep query cost bounded.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from tests.conftest import QUERIES_DIR

QUERY_FILES = sorted(QUERIES_DIR.glob("*.sql"))

#: Files that aggregate across a whole year legitimately filter on `year` only.
YEAR_ONLY_QUERIES = {
    "monthly_cost_trend.sql",
    "month_over_month.sql",
    "cost_by_component.sql",
}

EXPECTED_QUERIES = {
    "select_assets.sql",
    "monthly_cost.sql",
    "count_monthly_assets.sql",
    "monthly_cost_trend.sql",
    "cost_by_provider.sql",
    "cost_by_application.sql",
    "month_over_month.sql",
    "cost_by_component.sql",
    "top_assets.sql",
    "utilization_summary.sql",
    "data_validation.sql",
    "duplicate_assets.sql",
    "total_cost_validation.sql",
}


def test_the_expected_queries_exist() -> None:
    assert {path.name for path in QUERY_FILES} == EXPECTED_QUERIES


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_query_parses_as_trino_sql(path: Path) -> None:
    parsed = [
        statement
        for statement in sqlglot.parse(path.read_text(encoding="utf-8"), dialect="trino")
        if statement is not None
    ]
    assert parsed, f"{path.name} contains no statement"


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_query_is_a_single_statement(path: Path) -> None:
    """Athena named queries, and this repository's CLI, submit one statement at
    a time; a file with two would fail at execution."""
    parsed = [
        statement
        for statement in sqlglot.parse(path.read_text(encoding="utf-8"), dialect="trino")
        if statement is not None
    ]
    assert len(parsed) == 1, f"{path.name} contains {len(parsed)} statements"


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_query_targets_the_catalog_table(path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    assert "cost_analytics.asset_costs" in sql


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_query_filters_on_the_partition_keys(path: Path) -> None:
    """An unpartitioned scan is the single largest cost risk in Athena, so
    every shipped query must prune."""
    statement = sqlglot.parse_one(path.read_text(encoding="utf-8"), dialect="trino")
    columns = {
        column.name for column in statement.find_all(exp.Column) if column.name in {"year", "month"}
    }
    assert "year" in columns, f"{path.name} does not filter on year"
    if path.name not in YEAR_ONLY_QUERIES:
        assert "month" in columns, f"{path.name} does not filter on month"


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_partition_values_are_quoted_strings(path: Path) -> None:
    """The partition keys are typed `string` so projection can zero-pad the
    month; comparing them to a bare integer would not match."""
    sql = path.read_text(encoding="utf-8")
    assert "year = '" in sql
    assert "year = 2" not in sql
    assert "month = 1" not in sql


def test_month_over_month_uses_a_window_function() -> None:
    sql = (QUERIES_DIR / "month_over_month.sql").read_text(encoding="utf-8")
    statement = sqlglot.parse_one(sql, dialect="trino")
    assert list(statement.find_all(exp.Window)), "expected a window function"
    assert list(statement.find_all(exp.Lag)), "expected LAG for the previous month"


def test_data_validation_reports_a_verdict_per_check() -> None:
    sql = (QUERIES_DIR / "data_validation.sql").read_text(encoding="utf-8")
    assert "PASS" in sql and "FAIL" in sql
    for check in (
        "record_count_is_1000",
        "no_duplicate_assets",
        "no_duplicate_record_ids",
        "total_cost_equals_components",
        "cpu_utilization_within_bounds",
        "no_negative_costs",
    ):
        assert check in sql, f"missing check {check}"


def test_top_assets_is_limited_to_ten() -> None:
    sql = (QUERIES_DIR / "top_assets.sql").read_text(encoding="utf-8")
    statement = sqlglot.parse_one(sql, dialect="trino")
    limit = statement.args.get("limit")
    assert limit is not None
    assert limit.expression.name == "10"
