"""Local command line interface.

Every subcommand runs through the same :class:`~asset_cost.service.IngestionService`
and clients the Lambda uses, so behaviour verified locally is the behaviour that
is deployed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from asset_cost.config import AppConfig
from asset_cost.errors import AssetCostError
from asset_cost.logging_config import configure_logging
from asset_cost.models import IngestionRequest
from asset_cost.service import IngestionService

EXIT_OK = 0
EXIT_ERROR = 1


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, default=str))


def build_parser(config: AppConfig) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="asset-cost",
        description="Generate, publish and query the asset cost analytics dataset.",
    )
    parser.add_argument(
        "--log-level",
        default=config.log_level,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: %(default)s).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest", help="Generate and upload one reporting month.")
    ingest.add_argument("--year", type=int, required=True, help="Reporting year, e.g. 2026.")
    ingest.add_argument("--month", type=int, required=True, help="Reporting month, 1-12.")
    ingest.add_argument(
        "--record-count",
        type=int,
        default=config.record_count,
        help="Assets to generate (default: %(default)s).",
    )
    ingest.add_argument(
        "--random-seed",
        type=int,
        default=config.random_seed,
        help="Deterministic generation seed (default: %(default)s).",
    )
    ingest.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and validate without writing to S3.",
    )
    ingest.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the Parquet file to this local path instead of uploading it to S3.",
    )

    seed = subparsers.add_parser("seed", help="Ingest a contiguous range of months.")
    seed.add_argument("--year", type=int, required=True)
    seed.add_argument("--start-month", type=int, default=1)
    seed.add_argument("--end-month", type=int, default=12)
    seed.add_argument("--record-count", type=int, default=config.record_count)
    seed.add_argument("--random-seed", type=int, default=config.random_seed)

    query = subparsers.add_parser("query", help="Run a SQL statement through Athena.")
    group = query.add_mutually_exclusive_group(required=True)
    group.add_argument("--sql", help="Inline SQL statement.")
    group.add_argument("--file", type=Path, help="Path to a .sql file.")
    query.add_argument("--max-rows", type=int, default=100, help="Row cap for the printed result.")

    describe = subparsers.add_parser(
        "describe", help="Print the resolved configuration and schema summary."
    )
    describe.add_argument(
        "--parquet",
        type=Path,
        default=None,
        help="Describe a local Parquet file instead of the schema.",
    )

    partitions = subparsers.add_parser(
        "partitions", help="List the populated S3 partitions of the dataset."
    )
    partitions.add_argument(
        "--expect-count",
        type=int,
        default=None,
        help="Exit non-zero unless exactly this many partitions are populated.",
    )
    return parser


def _cmd_ingest(args: argparse.Namespace, config: AppConfig) -> int:
    service = IngestionService(config)
    request = IngestionRequest(
        year=args.year,
        month=args.month,
        record_count=args.record_count,
        random_seed=args.random_seed,
        dry_run=args.dry_run,
    )
    if args.output is not None:
        records, period = service.generate_records(request)
        data = service.writer.write_bytes(records)
        service.writer.assert_matches_schema(data)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(data)
        _print_json(
            {
                "status": "SUCCEEDED",
                "year": period.year,
                "month": period.month,
                "record_count": len(records),
                "local_path": str(args.output),
                "parquet_size_bytes": len(data),
                "uploaded": False,
            }
        )
        return EXIT_OK

    _print_json(service.run(request).to_dict())
    return EXIT_OK


def _cmd_seed(args: argparse.Namespace, config: AppConfig) -> int:
    if not 1 <= args.start_month <= args.end_month <= 12:
        raise AssetCostError(
            f"invalid month range {args.start_month}-{args.end_month}: "
            "expected 1 <= start <= end <= 12"
        )
    service = IngestionService(config)
    results = [
        service.run(
            IngestionRequest(
                year=args.year,
                month=month,
                record_count=args.record_count,
                random_seed=args.random_seed,
            )
        ).to_dict()
        for month in range(args.start_month, args.end_month + 1)
    ]
    _print_json(
        {
            "status": "SUCCEEDED",
            "year": args.year,
            "months_ingested": len(results),
            "total_records": sum(item["record_count"] for item in results),
            "results": results,
        }
    )
    return EXIT_OK


def _cmd_query(args: argparse.Namespace, config: AppConfig) -> int:
    sql = args.sql if args.sql else args.file.read_text(encoding="utf-8")
    client = IngestionService(config).athena_client()
    result = client.execute(sql, max_rows=args.max_rows)
    _print_json(
        {
            "query_execution_id": result.query_execution_id,
            "columns": list(result.columns),
            "row_count": result.row_count,
            "data_scanned_mb": result.statistics.data_scanned_mb,
            "execution_time_ms": result.statistics.execution_time_ms,
            "rows": [dict(row) for row in result.rows],
        }
    )
    return EXIT_OK


def _cmd_describe(args: argparse.Namespace, config: AppConfig) -> int:
    service = IngestionService(config)
    if args.parquet is not None:
        _print_json(service.writer.describe(args.parquet.read_bytes()))
        return EXIT_OK

    schema = service.schema
    _print_json(
        {
            "schema_version": schema.schema_version,
            "database": schema.database,
            "table": schema.table,
            "dataset_prefix": schema.prefix,
            "parquet_columns": len(schema.columns),
            "partition_keys": list(schema.partition_key_names),
            "athena_columns": len(schema.queryable_column_names),
            "arrow_schema": str(schema.to_arrow_schema()),
            "config": {
                "data_bucket": config.data_bucket,
                "results_bucket": config.results_bucket,
                "athena_workgroup": config.athena_workgroup,
                "aws_region": config.aws_region,
                "environment": config.environment,
                "projection_years": [config.projection_year_start, config.projection_year_end],
            },
        }
    )
    return EXIT_OK


def _cmd_partitions(args: argparse.Namespace, config: AppConfig) -> int:
    service = IngestionService(config)
    partitions = service.s3_client.list_populated_partitions()
    _print_json(
        {
            "bucket": config.data_bucket,
            "prefix": service.schema.prefix,
            "partition_count": len(partitions),
            "partitions": [{"year": year, "month": month} for year, month in partitions],
        }
    )
    if args.expect_count is not None and len(partitions) != args.expect_count:
        print(
            f"expected {args.expect_count} populated partitions, found {len(partitions)}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    return EXIT_OK


_COMMANDS = {
    "ingest": _cmd_ingest,
    "seed": _cmd_seed,
    "query": _cmd_query,
    "describe": _cmd_describe,
    "partitions": _cmd_partitions,
}


def main(argv: Sequence[str] | None = None) -> int:
    config = AppConfig.from_env()
    parser = build_parser(config)
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    try:
        return _COMMANDS[args.command](args, config)
    except AssetCostError as exc:
        failure = {
            "status": "FAILED",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        print(json.dumps(failure), file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
