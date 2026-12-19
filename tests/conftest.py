"""Shared pytest fixtures."""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from asset_cost.config import AppConfig
from asset_cost.generator import AssetCostGenerator
from asset_cost.models import AssetCostRecord, ReportingPeriod
from asset_cost.parquet_writer import ParquetWriter
from asset_cost.schema import DatasetSchema

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = REPO_ROOT / "schemas" / "asset_cost_schema.json"
QUERIES_DIR = REPO_ROOT / "queries"

#: Fixed timestamp so Parquet bytes are byte-for-byte reproducible in tests.
FIXED_TIMESTAMP = dt.datetime(2026, 12, 19, 10, 30, 0)

TEST_RECORD_COUNT = 50
TEST_SEED = 42


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def schema_path() -> Path:
    return SCHEMA_PATH


@pytest.fixture(scope="session")
def schema() -> DatasetSchema:
    return DatasetSchema.from_path(SCHEMA_PATH)


@pytest.fixture
def config(schema_path: Path) -> AppConfig:
    """A configuration that needs no AWS credentials."""
    return AppConfig(
        data_bucket="test-data-bucket",
        results_bucket="test-results-bucket",
        dataset_prefix="datasets/asset_costs",
        glue_database="cost_analytics",
        glue_table="asset_costs",
        athena_workgroup="test-wg",
        aws_region="us-east-1",
        schema_path=schema_path,
        record_count=TEST_RECORD_COUNT,
        random_seed=TEST_SEED,
        projection_year_start=2024,
        projection_year_end=2030,
    )


@pytest.fixture
def period() -> ReportingPeriod:
    return ReportingPeriod(year=2026, month=12)


@pytest.fixture
def generator() -> AssetCostGenerator:
    return AssetCostGenerator(record_count=TEST_RECORD_COUNT, random_seed=TEST_SEED)


@pytest.fixture
def records(generator: AssetCostGenerator, period: ReportingPeriod) -> list[AssetCostRecord]:
    return generator.generate(period, ingestion_timestamp=FIXED_TIMESTAMP)


@pytest.fixture
def writer(schema: DatasetSchema) -> ParquetWriter:
    return ParquetWriter(schema)


@pytest.fixture
def parquet_bytes(writer: ParquetWriter, records: list[AssetCostRecord]) -> bytes:
    return writer.write_bytes(records)


@pytest.fixture
def aws_credentials() -> Iterator[None]:
    """Neutralise any real credentials so a mocked test can never reach AWS."""
    saved = {
        key: os.environ.get(key)
        for key in (
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SECURITY_TOKEN",
            "AWS_SESSION_TOKEN",
            "AWS_DEFAULT_REGION",
            "AWS_PROFILE",
            "AWS_ENDPOINT_URL",
        )
    }
    os.environ.update(
        {
            "AWS_ACCESS_KEY_ID": "testing",
            "AWS_SECRET_ACCESS_KEY": "testing",
            "AWS_SECURITY_TOKEN": "testing",
            "AWS_SESSION_TOKEN": "testing",
            "AWS_DEFAULT_REGION": "us-east-1",
        }
    )
    os.environ.pop("AWS_PROFILE", None)
    os.environ.pop("AWS_ENDPOINT_URL", None)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
