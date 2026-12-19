"""Canonical schema loading and PyArrow schema construction.

``schemas/asset_cost_schema.json`` is the single source of truth for the dataset
shape. The same document is consumed by Terraform (``jsondecode``) to build the
Glue Catalog table, which removes any possibility of the Python writer and the
catalog drifting apart.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyarrow as pa

from asset_cost.errors import SchemaError

_DECIMAL_RE = re.compile(r"^decimal\((?P<precision>\d+),\s*(?P<scale>\d+)\)$")

#: Parquet/Arrow timestamp unit. Microseconds are written as an INT64 column with
#: the TIMESTAMP(MICROS) logical annotation, which Athena engine version 3 reads
#: natively as a ``timestamp``.
TIMESTAMP_UNIT = "us"


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """One logical column of the dataset."""

    name: str
    type: str
    nullable: bool
    comment: str

    @property
    def is_decimal(self) -> bool:
        return bool(_DECIMAL_RE.match(self.type))

    @property
    def decimal_scale(self) -> int:
        match = _DECIMAL_RE.match(self.type)
        if not match:
            raise SchemaError(f"column {self.name!r} is not a decimal column")
        return int(match.group("scale"))

    @property
    def decimal_precision(self) -> int:
        match = _DECIMAL_RE.match(self.type)
        if not match:
            raise SchemaError(f"column {self.name!r} is not a decimal column")
        return int(match.group("precision"))

    def to_arrow_field(self) -> pa.Field:
        """Map the Hive/Glue type to the exactly equivalent Arrow field."""
        return pa.field(self.name, hive_type_to_arrow(self.type), nullable=self.nullable)


def hive_type_to_arrow(hive_type: str) -> pa.DataType:
    """Translate a Glue/Hive type string into its PyArrow counterpart.

    The mapping is intentionally narrow: only the types the dataset actually
    uses are supported, so an unexpected type fails loudly instead of being
    silently coerced into something Athena cannot read.
    """
    normalised = hive_type.strip().lower()
    if normalised == "string":
        return pa.string()
    if normalised == "double":
        return pa.float64()
    if normalised == "timestamp":
        # Timezone-naive: Parquet records isAdjustedToUTC=false and Athena
        # interprets the value as a wall-clock timestamp. All values produced by
        # this application are UTC by construction.
        return pa.timestamp(TIMESTAMP_UNIT)
    decimal_match = _DECIMAL_RE.match(normalised)
    if decimal_match:
        precision = int(decimal_match.group("precision"))
        scale = int(decimal_match.group("scale"))
        if precision > 38:
            raise SchemaError(f"decimal precision {precision} exceeds the Parquet maximum of 38")
        return pa.decimal128(precision, scale)
    raise SchemaError(f"unsupported Hive type {hive_type!r} in canonical schema")


class DatasetSchema:
    """In-memory view of the canonical schema document."""

    def __init__(self, document: dict[str, Any]) -> None:
        self._document = document
        try:
            dataset = document["dataset"]
            self.schema_version: str = document["schema_version"]
            self.database: str = dataset["database"]
            self.table: str = dataset["table"]
            self.prefix: str = dataset["prefix"].strip("/")
            self.file_name: str = dataset["file_name"]
            self.compression: str = dataset["compression"]
            raw_columns = document["columns"]
            raw_partitions = document["partition_keys"]
        except KeyError as exc:
            raise SchemaError(f"canonical schema is missing required key {exc.args[0]!r}") from exc

        if not raw_columns:
            raise SchemaError("canonical schema declares no physical columns")

        self.columns: tuple[ColumnSpec, ...] = tuple(
            ColumnSpec(
                name=col["name"],
                type=col["type"],
                nullable=bool(col.get("nullable", True)),
                comment=col.get("comment", ""),
            )
            for col in raw_columns
        )
        self.partition_keys: tuple[ColumnSpec, ...] = tuple(
            ColumnSpec(
                name=col["name"],
                type=col["type"],
                nullable=bool(col.get("nullable", False)),
                comment=col.get("comment", ""),
            )
            for col in raw_partitions
        )

        names = [col.name for col in self.columns]
        if len(set(names)) != len(names):
            raise SchemaError("canonical schema contains duplicate physical column names")
        partition_names = {col.name for col in self.partition_keys}
        if partition_names & set(names):
            raise SchemaError(
                "partition keys must not also be declared as physical columns: "
                f"{sorted(partition_names & set(names))}"
            )

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    @classmethod
    def from_path(cls, path: str | Path) -> DatasetSchema:
        """Load and parse the canonical schema document from disk."""
        schema_path = Path(path)
        try:
            document = json.loads(schema_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SchemaError(f"canonical schema not found at {schema_path}") from exc
        except json.JSONDecodeError as exc:
            raise SchemaError(
                f"canonical schema at {schema_path} is not valid JSON: {exc}"
            ) from exc
        return cls(document)

    # ------------------------------------------------------------------
    # Derived views
    # ------------------------------------------------------------------
    @property
    def column_names(self) -> tuple[str, ...]:
        """Names of the physical (non-partition) columns, in file order."""
        return tuple(col.name for col in self.columns)

    @property
    def partition_key_names(self) -> tuple[str, ...]:
        return tuple(col.name for col in self.partition_keys)

    @property
    def queryable_column_names(self) -> tuple[str, ...]:
        """Every column Athena exposes: physical columns plus partition keys."""
        return self.column_names + self.partition_key_names

    @property
    def decimal_columns(self) -> tuple[ColumnSpec, ...]:
        return tuple(col for col in self.columns if col.is_decimal)

    @property
    def nullable_column_names(self) -> frozenset[str]:
        return frozenset(col.name for col in self.columns if col.nullable)

    def column(self, name: str) -> ColumnSpec:
        for col in self.columns:
            if col.name == name:
                return col
        for col in self.partition_keys:
            if col.name == name:
                return col
        raise SchemaError(f"unknown column {name!r}")

    def to_arrow_schema(self) -> pa.Schema:
        """Build the PyArrow schema for the physical Parquet columns only.

        Partition keys are encoded in the S3 object path (Hive style) and are
        deliberately excluded from the file itself.
        """
        return pa.schema([col.to_arrow_field() for col in self.columns])

    def partition_path(self, year: int, month: int) -> str:
        """Return the Hive-style partition prefix for a reporting period."""
        return f"{self.prefix}/year={year:04d}/month={month:02d}"

    def object_key(self, year: int, month: int) -> str:
        """Return the canonical S3 object key for a reporting period snapshot."""
        return f"{self.partition_path(year, month)}/{self.file_name}"


@lru_cache(maxsize=4)
def load_schema(path: str | Path) -> DatasetSchema:
    """Load the canonical schema, caching by path."""
    return DatasetSchema.from_path(path)
