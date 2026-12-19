"""Configuration resolution from the environment."""

from __future__ import annotations

from pathlib import Path

import pytest

from asset_cost.config import AppConfig
from asset_cost.errors import ConfigurationError


def test_defaults_require_no_environment() -> None:
    """The dataclass defaults must stand on their own: `AppConfig()` reads no
    environment at all, which is what makes dry runs and tests credential-free."""
    config = AppConfig()
    assert config.dataset_prefix == "datasets/asset_costs"
    assert config.glue_database == "cost_analytics"
    assert config.glue_table == "asset_costs"
    assert config.record_count == 1000
    assert config.random_seed == 42
    assert config.currency == "USD"


def test_environment_variables_are_read(monkeypatch, schema_path: Path) -> None:
    monkeypatch.setenv("ASSET_COST_DATA_BUCKET", "my-data")
    monkeypatch.setenv("ASSET_COST_RESULTS_BUCKET", "my-results")
    monkeypatch.setenv("ASSET_COST_DATASET_PREFIX", "/datasets/other/")
    monkeypatch.setenv("ASSET_COST_GLUE_DATABASE", "other_db")
    monkeypatch.setenv("ASSET_COST_GLUE_TABLE", "other_table")
    monkeypatch.setenv("ASSET_COST_ATHENA_WORKGROUP", "wg-1")
    monkeypatch.setenv("ASSET_COST_RECORD_COUNT", "250")
    monkeypatch.setenv("ASSET_COST_RANDOM_SEED", "7")
    monkeypatch.setenv("ASSET_COST_LOG_LEVEL", "debug")
    monkeypatch.setenv("ASSET_COST_SCHEMA_PATH", str(schema_path))
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_START", "2020")
    monkeypatch.setenv("ASSET_COST_PROJECTION_YEAR_END", "2040")

    config = AppConfig.from_env()

    assert config.data_bucket == "my-data"
    assert config.results_bucket == "my-results"
    assert config.dataset_prefix == "datasets/other"
    assert config.glue_database == "other_db"
    assert config.glue_table == "other_table"
    assert config.athena_workgroup == "wg-1"
    assert config.record_count == 250
    assert config.random_seed == 7
    assert config.log_level == "DEBUG"
    assert config.schema_path == schema_path
    assert (config.projection_year_start, config.projection_year_end) == (2020, 2040)


def test_a_non_integer_value_is_reported_clearly(monkeypatch) -> None:
    monkeypatch.setenv("ASSET_COST_RECORD_COUNT", "lots")
    with pytest.raises(ConfigurationError, match="must be an integer"):
        AppConfig.from_env()


def test_region_falls_back_to_the_standard_aws_variables(monkeypatch) -> None:
    monkeypatch.delenv("ASSET_COST_AWS_REGION", raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    assert AppConfig.from_env().aws_region == "eu-west-1"


def test_a_missing_data_bucket_is_reported_clearly() -> None:
    with pytest.raises(ConfigurationError, match="DATA_BUCKET is required"):
        AppConfig().require_data_bucket()


def test_a_missing_results_bucket_is_reported_clearly() -> None:
    with pytest.raises(ConfigurationError, match="RESULTS_BUCKET is required"):
        AppConfig().require_results_bucket()


def test_derived_values() -> None:
    config = AppConfig(results_bucket="results", glue_database="db", glue_table="tbl")
    assert config.qualified_table == "db.tbl"
    assert config.athena_output_location == "s3://results/athena-results/"


def test_the_packaged_schema_path_resolves(schema_path: Path) -> None:
    """The default must find the schema both in a checkout and in the image."""
    assert AppConfig().schema_path.is_file()
    assert AppConfig().schema_path.name == schema_path.name


def test_configuration_is_immutable() -> None:
    config = AppConfig()
    with pytest.raises(AttributeError):
        config.data_bucket = "other"  # type: ignore[misc]
