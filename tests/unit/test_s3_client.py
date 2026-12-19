"""S3 dataset client, exercised against a mocked S3 service."""

from __future__ import annotations

from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

from asset_cost.errors import StorageError
from asset_cost.s3_client import S3DatasetClient
from asset_cost.schema import DatasetSchema

BUCKET = "test-asset-cost-data"


@pytest.fixture
def s3_client(aws_credentials, schema: DatasetSchema) -> Iterator[S3DatasetClient]:
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        yield S3DatasetClient(BUCKET, schema, region_name="us-east-1")


def test_upload_writes_the_canonical_key(s3_client, parquet_bytes) -> None:
    result = s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert result.key == "datasets/asset_costs/year=2026/month=12/asset_costs.parquet"
    assert result.s3_uri == f"s3://{BUCKET}/{result.key}"
    assert result.size_bytes == len(parquet_bytes)


def test_uploaded_bytes_are_retrievable_unchanged(s3_client, parquet_bytes) -> None:
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert s3_client.get_monthly_snapshot(2026, 12) == parquet_bytes


def test_upload_records_reporting_metadata(s3_client, parquet_bytes, schema) -> None:
    s3_client.put_monthly_snapshot(2026, 3, parquet_bytes)
    head = s3_client.head_monthly_snapshot(2026, 3)
    assert head is not None
    assert head["Metadata"]["reporting-year"] == "2026"
    assert head["Metadata"]["reporting-month"] == "03"
    assert head["Metadata"]["schema-version"] == schema.schema_version


def test_head_returns_none_for_an_absent_month(s3_client) -> None:
    assert s3_client.head_monthly_snapshot(2026, 7) is None


# ---------------------------------------------------------------------------
# Idempotent monthly snapshot replacement
# ---------------------------------------------------------------------------
def test_reprocessing_replaces_rather_than_appends(s3_client, parquet_bytes) -> None:
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert len(s3_client.list_partition_objects(2026, 12)) == 1


def test_reprocessing_overwrites_the_content(s3_client, parquet_bytes) -> None:
    s3_client.put_monthly_snapshot(2026, 12, b"stale placeholder")
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert s3_client.get_monthly_snapshot(2026, 12) == parquet_bytes


def test_stray_objects_in_the_partition_are_swept(s3_client, parquet_bytes) -> None:
    """A second file in the same partition would double-count in Athena."""
    raw = boto3.client("s3", region_name="us-east-1")
    stray_key = "datasets/asset_costs/year=2026/month=12/leftover-part-0001.parquet"
    raw.put_object(Bucket=BUCKET, Key=stray_key, Body=b"leftover")

    result = s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)

    assert stray_key in result.replaced_objects
    assert s3_client.list_partition_objects(2026, 12) == [s3_client.object_key(2026, 12)]


def test_sweeping_leaves_other_partitions_untouched(s3_client, parquet_bytes) -> None:
    s3_client.put_monthly_snapshot(2026, 11, parquet_bytes)
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert len(s3_client.list_partition_objects(2026, 11)) == 1
    assert len(s3_client.list_partition_objects(2026, 12)) == 1


def test_a_clean_upload_reports_no_replacements(s3_client, parquet_bytes) -> None:
    assert s3_client.put_monthly_snapshot(2026, 12, parquet_bytes).replaced_objects == ()


# ---------------------------------------------------------------------------
# Partition discovery
# ---------------------------------------------------------------------------
def test_populated_partitions_are_listed(s3_client, parquet_bytes) -> None:
    for month in (1, 6, 12):
        s3_client.put_monthly_snapshot(2026, month, parquet_bytes)
    s3_client.put_monthly_snapshot(2027, 1, parquet_bytes)

    assert s3_client.list_populated_partitions() == [
        ("2026", "01"),
        ("2026", "06"),
        ("2026", "12"),
        ("2027", "01"),
    ]


def test_twelve_months_produce_twelve_partitions(s3_client, parquet_bytes) -> None:
    for month in range(1, 13):
        s3_client.put_monthly_snapshot(2026, month, parquet_bytes)
    assert len(s3_client.list_populated_partitions()) == 12


def test_no_partitions_listed_for_an_empty_bucket(s3_client) -> None:
    assert s3_client.list_populated_partitions() == []


def test_listing_pages_beyond_1000_objects(s3_client, parquet_bytes) -> None:
    """list_objects_v2 caps a page at 1000 keys; the client must paginate."""
    raw = boto3.client("s3", region_name="us-east-1")
    prefix = "datasets/asset_costs/year=2026/month=12"
    for index in range(1005):
        raw.put_object(Bucket=BUCKET, Key=f"{prefix}/part-{index:05d}.parquet", Body=b"x")
    assert len(s3_client.list_partition_objects(2026, 12)) == 1005

    # The sweep must also handle more than one delete_objects batch.
    s3_client.put_monthly_snapshot(2026, 12, parquet_bytes)
    assert s3_client.list_partition_objects(2026, 12) == [s3_client.object_key(2026, 12)]


# ---------------------------------------------------------------------------
# Error translation
# ---------------------------------------------------------------------------
def test_upload_to_a_missing_bucket_raises_storage_error(
    aws_credentials, schema, parquet_bytes
) -> None:
    with mock_aws():
        client = S3DatasetClient("no-such-bucket", schema, region_name="us-east-1")
        with pytest.raises(StorageError, match="failed to upload"):
            client.put_monthly_snapshot(2026, 12, parquet_bytes)


def test_download_of_a_missing_object_raises_storage_error(s3_client) -> None:
    with pytest.raises(StorageError, match="failed to download"):
        s3_client.get_monthly_snapshot(2026, 12)


def test_paths_are_derived_from_the_schema(s3_client) -> None:
    assert s3_client.partition_prefix(2026, 1) == "datasets/asset_costs/year=2026/month=01/"
    assert s3_client.s3_uri(2026, 1) == (
        f"s3://{BUCKET}/datasets/asset_costs/year=2026/month=01/asset_costs.parquet"
    )
