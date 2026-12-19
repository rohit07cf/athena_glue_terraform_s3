"""Fixtures for the live AWS integration suite.

Every test in this package is skipped unless ``ASSET_COST_RUN_INTEGRATION=1`` is
set, so ``make test`` never touches AWS, never incurs charges and never needs
credentials. The suite expects a deployed stack; export the environment with:

    eval "$(./scripts/verify.sh --export-env)"
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import boto3
import pytest

from asset_cost.athena_client import AthenaQueryClient
from asset_cost.config import AppConfig
from asset_cost.s3_client import S3DatasetClient
from asset_cost.schema import DatasetSchema
from asset_cost.service import IngestionService

RUN_INTEGRATION_ENV = "ASSET_COST_RUN_INTEGRATION"

#: The reporting period the suite reads. Seeded by ``scripts/seed_data.sh``.
INTEGRATION_YEAR = int(os.environ.get("ASSET_COST_TEST_YEAR", "2026"))
INTEGRATION_MONTH = int(os.environ.get("ASSET_COST_TEST_MONTH", "12"))
EXPECTED_RECORDS_PER_MONTH = int(os.environ.get("ASSET_COST_TEST_RECORD_COUNT", "1000"))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark and skip the whole package unless integration testing is requested."""
    if os.environ.get(RUN_INTEGRATION_ENV) == "1":
        return
    skip = pytest.mark.skip(
        reason=f"live AWS integration tests are opt-in; set {RUN_INTEGRATION_ENV}=1"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def live_config() -> AppConfig:
    config = AppConfig.from_env()
    missing = [
        name
        for name, value in (
            ("ASSET_COST_DATA_BUCKET", config.data_bucket),
            ("ASSET_COST_RESULTS_BUCKET", config.results_bucket),
        )
        if not value
    ]
    if missing:
        pytest.skip(f"missing deployment configuration: {', '.join(missing)}")
    return config


@pytest.fixture(scope="session")
def live_schema(live_config: AppConfig) -> DatasetSchema:
    return DatasetSchema.from_path(live_config.schema_path)


@pytest.fixture(scope="session")
def live_s3(live_config: AppConfig, live_schema: DatasetSchema) -> S3DatasetClient:
    return S3DatasetClient(
        live_config.require_data_bucket(), live_schema, region_name=live_config.aws_region
    )


@pytest.fixture(scope="session")
def live_athena(live_config: AppConfig) -> AthenaQueryClient:
    return AthenaQueryClient(
        workgroup=live_config.athena_workgroup,
        database=live_config.glue_database,
        region_name=live_config.aws_region,
        timeout_seconds=live_config.athena_timeout_seconds,
        poll_interval_seconds=live_config.athena_poll_interval_seconds,
    )


@pytest.fixture(scope="session")
def live_service(live_config: AppConfig, live_schema: DatasetSchema) -> IngestionService:
    return IngestionService(live_config, schema=live_schema)


@pytest.fixture(scope="session")
def glue_client(live_config: AppConfig):
    return boto3.client("glue", region_name=live_config.aws_region)


@pytest.fixture(scope="session")
def lambda_client(live_config: AppConfig):
    return boto3.client("lambda", region_name=live_config.aws_region)


@pytest.fixture(scope="session")
def lambda_function_name() -> str:
    name = os.environ.get("ASSET_COST_LAMBDA_FUNCTION_NAME")
    if not name:
        pytest.skip("ASSET_COST_LAMBDA_FUNCTION_NAME is not set")
    return name


@pytest.fixture(scope="session")
def reporting_period() -> Iterator[tuple[int, int]]:
    yield INTEGRATION_YEAR, INTEGRATION_MONTH
