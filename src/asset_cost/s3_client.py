"""S3 access for the dataset bucket.

The proof of concept keeps exactly one Parquet snapshot per reporting month.
Re-processing a month therefore has to *replace* that snapshot rather than add
to it, which is implemented as:

1. ``PutObject`` to the canonical key (overwrites in place), then
2. a sweep of the partition prefix that deletes any other object.

Step 2 matters because a partition that ever contained more than one file would
double-count in Athena, and S3 has no atomic "replace prefix" operation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from asset_cost.errors import StorageError
from asset_cost.schema import DatasetSchema

if TYPE_CHECKING:  # pragma: no cover - typing only
    from mypy_boto3_s3.client import S3Client
else:  # pragma: no cover - runtime fallback
    S3Client = Any

LOGGER = logging.getLogger(__name__)

PARQUET_CONTENT_TYPE = "application/vnd.apache.parquet"


@dataclass(frozen=True, slots=True)
class UploadResult:
    """Outcome of writing one monthly snapshot."""

    bucket: str
    key: str
    size_bytes: int
    etag: str | None
    version_id: str | None
    replaced_objects: tuple[str, ...]

    @property
    def s3_uri(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


class S3DatasetClient:
    """Reads and writes monthly dataset snapshots in S3."""

    def __init__(
        self,
        bucket: str,
        schema: DatasetSchema,
        *,
        client: S3Client | None = None,
        region_name: str | None = None,
    ) -> None:
        self.bucket = bucket
        self.schema = schema
        self._client = client or boto3.client("s3", region_name=region_name)

    @property
    def client(self) -> S3Client:
        return self._client

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------
    def partition_prefix(self, year: int, month: int) -> str:
        """Hive-style partition prefix, with a trailing slash."""
        return f"{self.schema.partition_path(year, month)}/"

    def object_key(self, year: int, month: int) -> str:
        """Canonical object key for a reporting month."""
        return self.schema.object_key(year, month)

    def s3_uri(self, year: int, month: int) -> str:
        return f"s3://{self.bucket}/{self.object_key(year, month)}"

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def put_monthly_snapshot(self, year: int, month: int, data: bytes) -> UploadResult:
        """Write the monthly snapshot, replacing anything already in the partition."""
        key = self.object_key(year, month)
        try:
            response = self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=PARQUET_CONTENT_TYPE,
                Metadata={
                    "schema-version": self.schema.schema_version,
                    "reporting-year": f"{year:04d}",
                    "reporting-month": f"{month:02d}",
                },
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"failed to upload s3://{self.bucket}/{key}: {exc}") from exc

        replaced = self._delete_stray_objects(year, month, keep_key=key)
        LOGGER.info(
            "uploaded monthly snapshot",
            extra={
                "s3_uri": f"s3://{self.bucket}/{key}",
                "size_bytes": len(data),
                "replaced_objects": len(replaced),
            },
        )
        return UploadResult(
            bucket=self.bucket,
            key=key,
            size_bytes=len(data),
            etag=(response.get("ETag") or "").strip('"') or None,
            version_id=response.get("VersionId"),
            replaced_objects=replaced,
        )

    def _delete_stray_objects(self, year: int, month: int, *, keep_key: str) -> tuple[str, ...]:
        """Delete every object in the partition other than the canonical key."""
        stray = [key for key in self.list_partition_objects(year, month) if key != keep_key]
        if not stray:
            return ()
        try:
            for batch_start in range(0, len(stray), 1000):
                batch = stray[batch_start : batch_start + 1000]
                self._client.delete_objects(
                    Bucket=self.bucket,
                    Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
                )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(
                f"failed to remove stale objects from the {year:04d}-{month:02d} partition: {exc}"
            ) from exc
        LOGGER.warning(
            "removed non-canonical objects from partition",
            extra={"partition": f"{year:04d}-{month:02d}", "removed": stray},
        )
        return tuple(stray)

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def list_partition_objects(self, year: int, month: int) -> list[str]:
        """List every object key under one monthly partition."""
        prefix = self.partition_prefix(year, month)
        keys: list[str] = []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                keys.extend(obj["Key"] for obj in page.get("Contents", []))
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"failed to list s3://{self.bucket}/{prefix}: {exc}") from exc
        return keys

    def head_monthly_snapshot(self, year: int, month: int) -> dict[str, Any] | None:
        """Return object metadata for a monthly snapshot, or ``None`` if absent."""
        key = self.object_key(year, month)
        try:
            return dict(self._client.head_object(Bucket=self.bucket, Key=key))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise StorageError(f"failed to head s3://{self.bucket}/{key}: {exc}") from exc
        except BotoCoreError as exc:
            raise StorageError(f"failed to head s3://{self.bucket}/{key}: {exc}") from exc

    def get_monthly_snapshot(self, year: int, month: int) -> bytes:
        """Download a monthly snapshot."""
        key = self.object_key(year, month)
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
            return response["Body"].read()
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"failed to download s3://{self.bucket}/{key}: {exc}") from exc

    def list_populated_partitions(self) -> list[tuple[str, str]]:
        """Return ``(year, month)`` partition pairs that contain at least one object."""
        prefix = f"{self.schema.prefix}/"
        partitions: set[tuple[str, str]] = set()
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    parts = obj["Key"][len(prefix) :].split("/")
                    if (
                        len(parts) >= 3
                        and parts[0].startswith("year=")
                        and parts[1].startswith("month=")
                    ):
                        partitions.add(
                            (parts[0].removeprefix("year="), parts[1].removeprefix("month="))
                        )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"failed to list s3://{self.bucket}/{prefix}: {exc}") from exc
        return sorted(partitions)
