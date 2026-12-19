"""Contract between the canonical schema, the Python application and Terraform.

Terraform consumes `schemas/asset_cost_schema.json` with `jsondecode`, so the
catalog and the Parquet writer are generated from one document. These tests
guard the places where Terraform nonetheless restates a fact about that
document, which is exactly where drift would hide.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from asset_cost.schema import DatasetSchema

INFRA = Path(__file__).resolve().parents[2] / "infra"
GLUE_MODULE = INFRA / "modules" / "glue" / "main.tf"
ROOT_MAIN = INFRA / "main.tf"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _terraform_files() -> list[Path]:
    """Every Terraform source file, excluding provider plugin caches."""
    return [path for path in INFRA.rglob("*.tf") if ".terraform" not in path.parts]


def _code_lines(path: Path) -> str:
    """The file with full-line comments stripped, so prose cannot trip a check."""
    return "\n".join(line for line in _read(path).splitlines() if not line.lstrip().startswith("#"))


# ---------------------------------------------------------------------------
# Column counts restated in Terraform `check` blocks
# ---------------------------------------------------------------------------
def test_terraform_asserts_the_physical_column_count(schema: DatasetSchema) -> None:
    match = re.search(r"length\(local\.glue_columns\) == (\d+)", _read(ROOT_MAIN))
    assert match, "infra/main.tf no longer asserts the physical column count"
    assert int(match.group(1)) == len(schema.columns)


def test_terraform_asserts_the_queryable_column_count(schema: DatasetSchema) -> None:
    match = re.search(
        r"length\(local\.glue_columns\) \+ length\(local\.glue_partition_keys\) == (\d+)",
        _read(ROOT_MAIN),
    )
    assert match, "infra/main.tf no longer asserts the Athena column count"
    assert int(match.group(1)) == len(schema.queryable_column_names)


# ---------------------------------------------------------------------------
# Partition projection
# ---------------------------------------------------------------------------
def test_the_projection_template_matches_the_written_paths(schema: DatasetSchema) -> None:
    """`storage.location.template` must reproduce the key layout byte for byte,
    or projected partitions resolve to prefixes that hold no objects."""
    glue = _read(GLUE_MODULE)
    match = re.search(r'storage_location_template = "(.+)"', glue)
    assert match, "the Glue module no longer defines a projection template"

    template = match.group(1)
    rendered = (
        template.replace("${var.dataset_location}", f"s3://bucket/{schema.prefix}/")
        .replace("$${year}", "2026")
        .replace("$${month}", "03")
    )
    assert rendered == f"s3://bucket/{schema.partition_path(2026, 3)}/"


def test_month_projection_is_zero_padded_to_two_digits() -> None:
    glue = _read(GLUE_MODULE)
    assert '"projection.month.digits" = "2"' in glue
    assert '"projection.month.range"  = "1,12"' in glue
    assert '"projection.month.type"   = "integer"' in glue


def test_year_projection_uses_four_digits_and_a_configurable_range() -> None:
    glue = _read(GLUE_MODULE)
    assert '"projection.year.digits" = "4"' in glue
    assert '"projection.year.type"   = "integer"' in glue
    assert "${var.projection_year_start},${var.projection_year_end}" in glue


def test_partition_projection_is_enabled() -> None:
    assert '"projection.enabled" = "true"' in _read(GLUE_MODULE)


def test_the_partition_keys_are_declared_as_strings(schema: DatasetSchema) -> None:
    """Integer projection with `digits` produces zero-padded strings, so the
    catalog columns must be `string` for the values to compare equal."""
    for key in schema.partition_keys:
        assert key.type == "string", key.name


# ---------------------------------------------------------------------------
# Catalog configuration
# ---------------------------------------------------------------------------
def test_the_table_is_external_with_the_parquet_serde() -> None:
    glue = _read(GLUE_MODULE)
    assert 'table_type    = "EXTERNAL_TABLE"' in glue
    assert "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe" in glue
    assert "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat" in glue
    assert "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat" in glue


def test_no_crawler_or_etl_job_is_provisioned() -> None:
    """Partitions are projected, so these resources must never appear."""
    for path in _terraform_files():
        content = _code_lines(path)
        assert "aws_glue_crawler" not in content, path
        assert "aws_glue_job" not in content, path
        assert "MSCK REPAIR" not in content.upper(), path


def test_no_partition_resources_are_registered() -> None:
    for path in _terraform_files():
        assert "aws_glue_partition" not in _code_lines(path), path


# ---------------------------------------------------------------------------
# Hardcoded account identifiers
# ---------------------------------------------------------------------------
def test_no_aws_account_id_is_hardcoded() -> None:
    """A 12-digit literal in Terraform almost always means a leaked account ID."""
    account_like = re.compile(r"(?<![\d.])\d{12}(?![\d.])")
    for path in _terraform_files() + list(INFRA.rglob("*.tfvars.example")):
        for line in _read(path).splitlines():
            if line.lstrip().startswith("#"):
                continue  # documented placeholders live in comments
            assert not account_like.search(line), f"{path}: {line.strip()}"


def test_the_bucket_suffix_is_resolved_at_apply_time() -> None:
    root = _read(ROOT_MAIN)
    assert "bucket_suffix  = local.account_id" in root
    assert "data.aws_caller_identity.current.account_id" in root


# ---------------------------------------------------------------------------
# Least privilege
# ---------------------------------------------------------------------------
def test_the_ingestion_lambda_has_no_athena_or_glue_permissions() -> None:
    iam = _read(INFRA / "modules" / "iam" / "main.tf")
    lambda_policy = iam.split('data "aws_iam_policy_document" "lambda"')[1].split(
        'resource "aws_iam_role_policy" "lambda"'
    )[0]
    assert "athena:" not in lambda_policy
    assert "glue:" not in lambda_policy


def test_the_query_principal_cannot_write_the_dataset() -> None:
    iam = _read(INFRA / "modules" / "iam" / "main.tf")
    query_policy = iam.split('data "aws_iam_policy_document" "athena_query"')[1].split(
        'resource "aws_iam_policy" "athena_query"'
    )[0]
    dataset_statement = query_policy.split('sid    = "DatasetReadOnly"')[1].split("}")[0]
    assert "s3:PutObject" not in dataset_statement
    assert "s3:DeleteObject" not in dataset_statement


def test_the_lambda_is_scoped_to_the_dataset_prefix() -> None:
    iam = _read(INFRA / "modules" / "iam" / "main.tf")
    assert 'dataset_objects_arn = "${var.data_bucket_arn}/${var.dataset_prefix}/*"' in iam


# ---------------------------------------------------------------------------
# Storage posture
# ---------------------------------------------------------------------------
def test_both_buckets_block_public_access_and_are_encrypted() -> None:
    s3 = _read(INFRA / "modules" / "s3" / "main.tf")
    assert s3.count("block_public_acls       = true") == 2
    assert s3.count("restrict_public_buckets = true") == 2
    assert s3.count("aws_s3_bucket_server_side_encryption_configuration") >= 2


def test_the_data_bucket_is_versioned() -> None:
    s3 = _read(INFRA / "modules" / "s3" / "main.tf")
    assert 'resource "aws_s3_bucket_versioning" "data"' in s3
    assert 'status = "Enabled"' in s3


def test_query_results_live_in_a_separate_bucket() -> None:
    s3 = _read(INFRA / "modules" / "s3" / "main.tf")
    assert 'resource "aws_s3_bucket" "results"' in s3
    assert "athena-results" in s3


# ---------------------------------------------------------------------------
# Schema document hygiene
# ---------------------------------------------------------------------------
def test_the_schema_document_is_the_only_schema_definition(repo_root: Path) -> None:
    candidates = [
        path for path in repo_root.glob("schemas/*.json") if not path.name.startswith(".")
    ]
    assert [path.name for path in candidates] == ["asset_cost_schema.json"]


def test_every_column_is_documented(schema: DatasetSchema) -> None:
    for column in (*schema.columns, *schema.partition_keys):
        assert column.comment, f"{column.name} has no comment"


def test_the_schema_document_is_valid_json_terraform_can_decode(repo_root: Path) -> None:
    document = json.loads(
        (repo_root / "schemas" / "asset_cost_schema.json").read_text(encoding="utf-8")
    )
    assert set(document) >= {"schema_version", "dataset", "columns", "partition_keys"}
    for column in document["columns"]:
        assert set(column) >= {"name", "type"}


@pytest.mark.parametrize(
    ("column_name", "hive_type"),
    [
        ("unit_price", "decimal(18,6)"),
        ("compute_cost", "decimal(18,2)"),
        ("storage_cost", "decimal(18,2)"),
        ("network_cost", "decimal(18,2)"),
        ("other_cost", "decimal(18,2)"),
        ("total_cost", "decimal(18,2)"),
        ("usage_quantity", "double"),
        ("cpu_utilization_pct", "double"),
        ("memory_utilization_pct", "double"),
        ("ingestion_timestamp", "timestamp"),
    ],
)
def test_glue_types_match_the_specification(
    schema: DatasetSchema, column_name: str, hive_type: str
) -> None:
    assert schema.column(column_name).type == hive_type
