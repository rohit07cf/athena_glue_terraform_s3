"""Reusable Amazon Athena query client.

Covers the full query lifecycle: submit, poll with a bounded timeout, page
through results, surface failures, and report the execution statistics needed to
prove that partition pruning is actually happening.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from asset_cost.errors import AthenaQueryError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from mypy_boto3_athena.client import AthenaClient
else:  # pragma: no cover - runtime fallback
    AthenaClient = Any

LOGGER = logging.getLogger(__name__)

TERMINAL_STATES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
#: Athena caps a single GetQueryResults page at 1000 rows.
MAX_RESULTS_PER_PAGE = 1000


@dataclass(frozen=True, slots=True)
class QueryStatistics:
    """Execution statistics reported by Athena."""

    data_scanned_bytes: int
    execution_time_ms: int
    queue_time_ms: int
    planning_time_ms: int
    total_time_ms: int

    @property
    def data_scanned_mb(self) -> float:
        return round(self.data_scanned_bytes / (1024 * 1024), 4)

    @classmethod
    def from_response(cls, statistics: dict[str, Any]) -> QueryStatistics:
        return cls(
            data_scanned_bytes=int(statistics.get("DataScannedInBytes", 0)),
            execution_time_ms=int(statistics.get("EngineExecutionTimeInMillis", 0)),
            queue_time_ms=int(statistics.get("QueryQueueTimeInMillis", 0)),
            planning_time_ms=int(statistics.get("QueryPlanningTimeInMillis", 0)),
            total_time_ms=int(statistics.get("TotalExecutionTimeInMillis", 0)),
        )


@dataclass(frozen=True, slots=True)
class QueryResult:
    """A completed query: its rows, column names and statistics."""

    query_execution_id: str
    columns: tuple[str, ...]
    rows: tuple[dict[str, str | None], ...]
    statistics: QueryStatistics
    output_location: str | None = None

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def scalar(self) -> str | None:
        """Return the single value of a one-row, one-column result."""
        if not self.rows or not self.columns:
            return None
        return self.rows[0][self.columns[0]]

    def column_values(self, name: str) -> list[str | None]:
        return [row.get(name) for row in self.rows]


@dataclass
class _ExecutionSnapshot:
    state: str
    state_change_reason: str | None
    statistics: QueryStatistics
    output_location: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)


class AthenaQueryClient:
    """Thin, well-behaved wrapper around the Athena ``StartQueryExecution`` API."""

    def __init__(
        self,
        *,
        workgroup: str,
        database: str,
        output_location: str | None = None,
        client: AthenaClient | None = None,
        region_name: str | None = None,
        timeout_seconds: int = 300,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self.workgroup = workgroup
        self.database = database
        self.output_location = output_location
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self._client = client or boto3.client("athena", region_name=region_name)

    @property
    def client(self) -> AthenaClient:
        return self._client

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start_query(self, sql: str) -> str:
        """Submit a query and return its execution ID."""
        statement = sql.strip().rstrip(";")
        if not statement:
            raise AthenaQueryError("refusing to submit an empty query")

        request: dict[str, Any] = {
            "QueryString": statement,
            "QueryExecutionContext": {"Database": self.database},
            "WorkGroup": self.workgroup,
        }
        # The workgroup normally enforces its own result location; an explicit
        # override is only sent when the caller supplies one.
        if self.output_location:
            request["ResultConfiguration"] = {"OutputLocation": self.output_location}

        try:
            response = self._client.start_query_execution(**request)
        except (BotoCoreError, ClientError) as exc:
            raise AthenaQueryError(f"failed to submit Athena query: {exc}") from exc

        execution_id = response["QueryExecutionId"]
        LOGGER.info("submitted Athena query", extra={"query_execution_id": execution_id})
        return execution_id

    def _describe(self, query_execution_id: str) -> _ExecutionSnapshot:
        try:
            response = self._client.get_query_execution(QueryExecutionId=query_execution_id)
        except (BotoCoreError, ClientError) as exc:
            raise AthenaQueryError(
                f"failed to poll Athena query: {exc}", query_execution_id=query_execution_id
            ) from exc

        execution = response["QueryExecution"]
        status = execution.get("Status", {})
        return _ExecutionSnapshot(
            state=status.get("State", "UNKNOWN"),
            state_change_reason=status.get("StateChangeReason"),
            statistics=QueryStatistics.from_response(execution.get("Statistics", {})),
            output_location=execution.get("ResultConfiguration", {}).get("OutputLocation"),
            raw=execution,
        )

    def wait_for_completion(self, query_execution_id: str) -> _ExecutionSnapshot:
        """Poll until the query reaches a terminal state or the timeout elapses."""
        deadline = time.monotonic() + self.timeout_seconds
        attempt = 0
        while True:
            snapshot = self._describe(query_execution_id)
            if snapshot.state in TERMINAL_STATES:
                break
            if time.monotonic() >= deadline:
                self.cancel_query(query_execution_id)
                raise AthenaQueryError(
                    f"Athena query {query_execution_id} did not complete within "
                    f"{self.timeout_seconds}s (last state {snapshot.state}); it has been cancelled",
                    query_execution_id=query_execution_id,
                    state=snapshot.state,
                )
            attempt += 1
            # Mild linear backoff, capped, so long queries do not hammer the API.
            time.sleep(min(self.poll_interval_seconds * attempt, 5.0))

        if snapshot.state != "SUCCEEDED":
            reason = snapshot.state_change_reason or "no reason reported by Athena"
            raise AthenaQueryError(
                f"Athena query {query_execution_id} finished in state {snapshot.state}: {reason}",
                query_execution_id=query_execution_id,
                state=snapshot.state,
            )
        return snapshot

    def cancel_query(self, query_execution_id: str) -> None:
        """Best-effort cancellation; never masks the error that triggered it."""
        try:
            self._client.stop_query_execution(QueryExecutionId=query_execution_id)
        except (BotoCoreError, ClientError) as exc:  # pragma: no cover - best effort
            LOGGER.warning(
                "failed to cancel Athena query",
                extra={"query_execution_id": query_execution_id, "error": str(exc)},
            )

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------
    def iter_result_pages(self, query_execution_id: str) -> Iterator[dict[str, Any]]:
        """Yield raw ``GetQueryResults`` pages."""
        try:
            paginator = self._client.get_paginator("get_query_results")
            yield from paginator.paginate(
                QueryExecutionId=query_execution_id,
                PaginationConfig={"PageSize": MAX_RESULTS_PER_PAGE},
            )
        except (BotoCoreError, ClientError) as exc:
            raise AthenaQueryError(
                f"failed to retrieve results for Athena query {query_execution_id}: {exc}",
                query_execution_id=query_execution_id,
            ) from exc

    def fetch_results(
        self, query_execution_id: str, *, max_rows: int | None = None
    ) -> tuple[tuple[str, ...], tuple[dict[str, str | None], ...]]:
        """Collect paginated results into column names and row dictionaries.

        Athena repeats the column header as the first data row of the *first*
        page only for DML results; it is skipped here so callers always receive
        data rows.
        """
        columns: tuple[str, ...] = ()
        rows: list[dict[str, str | None]] = []

        for page_index, page in enumerate(self.iter_result_pages(query_execution_id)):
            result_set = page.get("ResultSet", {})
            if not columns:
                columns = tuple(
                    column["Name"]
                    for column in result_set.get("ResultSetMetadata", {}).get("ColumnInfo", [])
                )
            data_rows: Sequence[dict[str, Any]] = result_set.get("Rows", [])
            if page_index == 0 and data_rows and self._is_header_row(data_rows[0], columns):
                data_rows = data_rows[1:]
            for row in data_rows:
                values = [cell.get("VarCharValue") for cell in row.get("Data", [])]
                # Pad short rows so every result dict exposes every column.
                values.extend([None] * (len(columns) - len(values)))
                rows.append(dict(zip(columns, values, strict=False)))
                if max_rows is not None and len(rows) >= max_rows:
                    return columns, tuple(rows)
        return columns, tuple(rows)

    @staticmethod
    def _is_header_row(row: dict[str, Any], columns: Sequence[str]) -> bool:
        values = [cell.get("VarCharValue") for cell in row.get("Data", [])]
        return bool(columns) and values == list(columns)

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------
    def execute(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        """Run a query end to end and return rows plus execution statistics."""
        execution_id = self.start_query(sql)
        snapshot = self.wait_for_completion(execution_id)
        columns, rows = self.fetch_results(execution_id, max_rows=max_rows)
        LOGGER.info(
            "Athena query succeeded",
            extra={
                "query_execution_id": execution_id,
                "rows": len(rows),
                "data_scanned_bytes": snapshot.statistics.data_scanned_bytes,
                "execution_time_ms": snapshot.statistics.execution_time_ms,
            },
        )
        return QueryResult(
            query_execution_id=execution_id,
            columns=columns,
            rows=rows,
            statistics=snapshot.statistics,
            output_location=snapshot.output_location,
        )

    def execute_scalar(self, sql: str) -> str | None:
        """Run a query that returns a single value."""
        return self.execute(sql, max_rows=1).scalar()
