"""Athena query lifecycle handling against a scripted fake client.

A hand-written fake is used rather than a service mock because the behaviour
under test *is* the lifecycle: queued/running transitions, timeouts,
cancellation, pagination and statistics reporting.
"""

from __future__ import annotations

from typing import Any

import pytest
from botocore.exceptions import ClientError

from asset_cost.athena_client import AthenaQueryClient, QueryStatistics
from asset_cost.errors import AthenaQueryError


class _FakePaginator:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages

    def paginate(self, **_: Any) -> list[dict[str, Any]]:
        return self._pages


class FakeAthenaClient:
    """Scripts a sequence of query states and result pages."""

    def __init__(
        self,
        *,
        states: list[str] | None = None,
        pages: list[dict[str, Any]] | None = None,
        statistics: dict[str, Any] | None = None,
        state_change_reason: str | None = None,
        start_error: Exception | None = None,
    ) -> None:
        self.states = states or ["SUCCEEDED"]
        self.pages = pages or []
        self.statistics = statistics or {
            "DataScannedInBytes": 131072,
            "EngineExecutionTimeInMillis": 820,
            "QueryQueueTimeInMillis": 95,
            "QueryPlanningTimeInMillis": 41,
            "TotalExecutionTimeInMillis": 956,
        }
        self.state_change_reason = state_change_reason
        self.start_error = start_error

        self.started_queries: list[dict[str, Any]] = []
        self.stopped_queries: list[str] = []
        self.poll_count = 0

    def start_query_execution(self, **kwargs: Any) -> dict[str, str]:
        if self.start_error is not None:
            raise self.start_error
        self.started_queries.append(kwargs)
        return {"QueryExecutionId": "qid-0001"}

    def get_query_execution(self, **_: Any) -> dict[str, Any]:
        state = self.states[min(self.poll_count, len(self.states) - 1)]
        self.poll_count += 1
        status: dict[str, Any] = {"State": state}
        if self.state_change_reason:
            status["StateChangeReason"] = self.state_change_reason
        return {
            "QueryExecution": {
                "Status": status,
                "Statistics": self.statistics,
                "ResultConfiguration": {"OutputLocation": "s3://results/athena-results/"},
            }
        }

    def stop_query_execution(self, *, QueryExecutionId: str) -> dict[str, Any]:  # noqa: N803
        self.stopped_queries.append(QueryExecutionId)
        return {}

    def get_paginator(self, _name: str) -> _FakePaginator:
        return _FakePaginator(self.pages)


def _page(columns: list[str], rows: list[list[str | None]], *, header: bool = True) -> dict:
    data_rows = []
    if header:
        data_rows.append({"Data": [{"VarCharValue": name} for name in columns]})
    for row in rows:
        data_rows.append(
            {"Data": [({} if value is None else {"VarCharValue": value}) for value in row]}
        )
    return {
        "ResultSet": {
            "ResultSetMetadata": {"ColumnInfo": [{"Name": name} for name in columns]},
            "Rows": data_rows,
        }
    }


def _client(fake: FakeAthenaClient, **kwargs: Any) -> AthenaQueryClient:
    return AthenaQueryClient(
        workgroup="test-wg",
        database="cost_analytics",
        client=fake,
        poll_interval_seconds=0.0,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------
def test_query_is_submitted_against_the_workgroup_and_database() -> None:
    fake = FakeAthenaClient()
    _client(fake).start_query("SELECT 1")
    request = fake.started_queries[0]
    assert request["WorkGroup"] == "test-wg"
    assert request["QueryExecutionContext"] == {"Database": "cost_analytics"}
    assert request["QueryString"] == "SELECT 1"


def test_trailing_semicolon_is_stripped() -> None:
    """Athena rejects a statement that ends with a semicolon."""
    fake = FakeAthenaClient()
    _client(fake).start_query("SELECT 1;\n")
    assert fake.started_queries[0]["QueryString"] == "SELECT 1"


def test_result_location_is_left_to_the_workgroup_by_default() -> None:
    fake = FakeAthenaClient()
    _client(fake).start_query("SELECT 1")
    assert "ResultConfiguration" not in fake.started_queries[0]


def test_an_explicit_output_location_is_sent_when_configured() -> None:
    fake = FakeAthenaClient()
    _client(fake, output_location="s3://override/").start_query("SELECT 1")
    assert fake.started_queries[0]["ResultConfiguration"] == {"OutputLocation": "s3://override/"}


def test_an_empty_query_is_refused() -> None:
    with pytest.raises(AthenaQueryError, match="empty query"):
        _client(FakeAthenaClient()).start_query("   \n ; ")


def test_a_submission_failure_is_wrapped() -> None:
    error = ClientError({"Error": {"Code": "InvalidRequestException"}}, "StartQueryExecution")
    with pytest.raises(AthenaQueryError, match="failed to submit"):
        _client(FakeAthenaClient(start_error=error)).start_query("SELECT 1")


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------
def test_polling_waits_through_queued_and_running() -> None:
    fake = FakeAthenaClient(states=["QUEUED", "RUNNING", "RUNNING", "SUCCEEDED"])
    snapshot = _client(fake).wait_for_completion("qid-0001")
    assert snapshot.state == "SUCCEEDED"
    assert fake.poll_count == 4


def test_a_failed_query_raises_with_the_reason() -> None:
    fake = FakeAthenaClient(
        states=["RUNNING", "FAILED"], state_change_reason="TABLE_NOT_FOUND: asset_costs"
    )
    with pytest.raises(AthenaQueryError, match="TABLE_NOT_FOUND") as excinfo:
        _client(fake).wait_for_completion("qid-0001")
    assert excinfo.value.state == "FAILED"
    assert excinfo.value.query_execution_id == "qid-0001"


def test_a_cancelled_query_raises() -> None:
    fake = FakeAthenaClient(states=["CANCELLED"])
    with pytest.raises(AthenaQueryError, match="state CANCELLED"):
        _client(fake).wait_for_completion("qid-0001")


def test_a_failure_without_a_reason_still_reports_clearly() -> None:
    fake = FakeAthenaClient(states=["FAILED"])
    with pytest.raises(AthenaQueryError, match="no reason reported"):
        _client(fake).wait_for_completion("qid-0001")


def test_a_timeout_cancels_the_query_and_raises() -> None:
    fake = FakeAthenaClient(states=["RUNNING"])
    client = _client(fake, timeout_seconds=0)
    with pytest.raises(AthenaQueryError, match="did not complete within"):
        client.wait_for_completion("qid-0001")
    assert fake.stopped_queries == ["qid-0001"]


def test_a_polling_failure_is_wrapped() -> None:
    class Broken(FakeAthenaClient):
        def get_query_execution(self, **_: Any) -> dict[str, Any]:
            raise ClientError({"Error": {"Code": "Throttling"}}, "GetQueryExecution")

    with pytest.raises(AthenaQueryError, match="failed to poll"):
        _client(Broken()).wait_for_completion("qid-0001")


def test_cancellation_failures_do_not_mask_the_original_error() -> None:
    class Unstoppable(FakeAthenaClient):
        def stop_query_execution(self, **_: Any) -> dict[str, Any]:
            raise ClientError({"Error": {"Code": "Throttling"}}, "StopQueryExecution")

    client = _client(Unstoppable(states=["RUNNING"]), timeout_seconds=0)
    with pytest.raises(AthenaQueryError, match="did not complete within"):
        client.wait_for_completion("qid-0001")


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
def test_the_header_row_is_not_returned_as_data() -> None:
    fake = FakeAthenaClient(pages=[_page(["record_count"], [["1000"]])])
    columns, rows = _client(fake).fetch_results("qid-0001")
    assert columns == ("record_count",)
    assert rows == ({"record_count": "1000"},)


def test_results_are_paginated() -> None:
    fake = FakeAthenaClient(
        pages=[
            _page(["asset_id"], [["a-1"], ["a-2"]]),
            _page(["asset_id"], [["a-3"], ["a-4"]], header=False),
        ]
    )
    _, rows = _client(fake).fetch_results("qid-0001")
    assert [row["asset_id"] for row in rows] == ["a-1", "a-2", "a-3", "a-4"]


def test_max_rows_stops_pagination_early() -> None:
    fake = FakeAthenaClient(
        pages=[
            _page(["asset_id"], [["a-1"], ["a-2"]]),
            _page(["asset_id"], [["a-3"]], header=False),
        ]
    )
    _, rows = _client(fake).fetch_results("qid-0001", max_rows=2)
    assert len(rows) == 2


def test_null_cells_become_none() -> None:
    fake = FakeAthenaClient(pages=[_page(["asset_id", "cpu_utilization_pct"], [["a-1", None]])])
    _, rows = _client(fake).fetch_results("qid-0001")
    assert rows[0] == {"asset_id": "a-1", "cpu_utilization_pct": None}


def test_short_rows_are_padded_to_the_column_list() -> None:
    page = _page(["a", "b", "c"], [["1"]])
    fake = FakeAthenaClient(pages=[page])
    _, rows = _client(fake).fetch_results("qid-0001")
    assert rows[0] == {"a": "1", "b": None, "c": None}


def test_a_result_retrieval_failure_is_wrapped() -> None:
    class Broken(FakeAthenaClient):
        def get_paginator(self, _name: str) -> Any:
            class P:
                def paginate(self, **_: Any) -> Any:
                    raise ClientError({"Error": {"Code": "Throttling"}}, "GetQueryResults")

            return P()

    with pytest.raises(AthenaQueryError, match="failed to retrieve results"):
        list(_client(Broken()).iter_result_pages("qid-0001"))


# ---------------------------------------------------------------------------
# End to end and statistics
# ---------------------------------------------------------------------------
def test_execute_runs_the_whole_lifecycle() -> None:
    fake = FakeAthenaClient(
        states=["QUEUED", "RUNNING", "SUCCEEDED"],
        pages=[_page(["record_count"], [["1000"]])],
    )
    result = _client(fake).execute("SELECT COUNT(*) FROM t")
    assert result.query_execution_id == "qid-0001"
    assert result.row_count == 1
    assert result.scalar() == "1000"
    assert result.output_location == "s3://results/athena-results/"


def test_execute_scalar_returns_a_single_value() -> None:
    fake = FakeAthenaClient(pages=[_page(["record_count"], [["12000"]])])
    assert _client(fake).execute_scalar("SELECT COUNT(*) FROM t") == "12000"


def test_scalar_of_an_empty_result_is_none() -> None:
    fake = FakeAthenaClient(pages=[_page(["record_count"], [])])
    assert _client(fake).execute("SELECT 1").scalar() is None


def test_statistics_are_reported() -> None:
    fake = FakeAthenaClient(pages=[_page(["c"], [["1"]])])
    stats = _client(fake).execute("SELECT 1").statistics
    assert stats.data_scanned_bytes == 131072
    assert stats.data_scanned_mb == 0.125
    assert stats.execution_time_ms == 820
    assert stats.queue_time_ms == 95
    assert stats.planning_time_ms == 41
    assert stats.total_time_ms == 956


def test_statistics_default_to_zero_when_absent() -> None:
    stats = QueryStatistics.from_response({})
    assert stats.data_scanned_bytes == 0
    assert stats.data_scanned_mb == 0.0


def test_column_values_extracts_one_column() -> None:
    fake = FakeAthenaClient(pages=[_page(["month", "cost"], [["01", "10"], ["02", "20"]])])
    result = _client(fake).execute("SELECT month, cost FROM t")
    assert result.column_values("month") == ["01", "02"]
