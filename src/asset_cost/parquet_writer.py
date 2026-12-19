"""Apache Parquet serialisation.

Only the 26 physical columns are written. ``year`` and ``month`` live in the S3
object path as Hive-style partition directories and are projected back in by
Athena, which keeps the files smaller and prevents the partition values stored
in the file from ever disagreeing with the path they sit under.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq

from asset_cost.errors import ValidationError
from asset_cost.models import AssetCostRecord
from asset_cost.schema import TIMESTAMP_UNIT, DatasetSchema

#: Parquet format version. 2.6 is required for the TIMESTAMP(MICROS) and
#: DECIMAL logical types used by this schema and is read by Athena engine v3.
PARQUET_VERSION = "2.6"
DEFAULT_ROW_GROUP_SIZE = 50_000


class ParquetWriter:
    """Serialises validated records into an in-memory Snappy Parquet file."""

    def __init__(
        self,
        schema: DatasetSchema,
        *,
        compression: str | None = None,
        row_group_size: int = DEFAULT_ROW_GROUP_SIZE,
    ) -> None:
        self.schema = schema
        self.compression = (compression or schema.compression).lower()
        self.row_group_size = row_group_size
        self._arrow_schema = schema.to_arrow_schema()

    @property
    def arrow_schema(self) -> pa.Schema:
        """The PyArrow schema of the physical Parquet columns."""
        return self._arrow_schema

    def to_table(self, records: Sequence[AssetCostRecord]) -> pa.Table:
        """Build an Arrow table with exactly the schema's physical columns."""
        if not records:
            raise ValidationError("cannot serialise an empty dataset")

        rows = [record.to_row() for record in records]
        arrays: list[pa.Array] = []
        for column in self.schema.columns:
            values = [row[column.name] for row in rows]
            if column.is_decimal:
                # Arrow requires exact-scale Decimals; quantising here guards
                # against an unscaled value reaching the Parquet encoder.
                exponent = Decimal(1).scaleb(-column.decimal_scale)
                values = [
                    None if value is None else Decimal(value).quantize(exponent) for value in values
                ]
            arrays.append(pa.array(values, type=column.to_arrow_field().type))

        return pa.Table.from_arrays(arrays, schema=self._arrow_schema)

    def write_bytes(self, records: Sequence[AssetCostRecord]) -> bytes:
        """Serialise records into Parquet bytes."""
        table = self.to_table(records)
        buffer = io.BytesIO()
        pq.write_table(
            table,
            buffer,
            compression=self.compression,
            version=PARQUET_VERSION,
            coerce_timestamps=TIMESTAMP_UNIT,
            use_deprecated_int96_timestamps=False,
            row_group_size=min(self.row_group_size, max(len(records), 1)),
            store_schema=True,
        )
        return buffer.getvalue()

    # ------------------------------------------------------------------
    # Verification helpers, used by tests and by ``scripts/verify.sh``
    # ------------------------------------------------------------------
    def describe(self, data: bytes) -> dict[str, object]:
        """Return the physical column names, Arrow types and row count."""
        reader = pq.ParquetFile(io.BytesIO(data))
        arrow_schema = reader.schema_arrow
        return {
            "num_rows": reader.metadata.num_rows,
            "num_columns": len(arrow_schema),
            "columns": [field.name for field in arrow_schema],
            "types": {field.name: str(field.type) for field in arrow_schema},
            "compression": reader.metadata.row_group(0).column(0).compression.lower(),
            "created_by": reader.metadata.created_by,
        }

    def assert_matches_schema(self, data: bytes) -> None:
        """Raise if a serialised file does not match the canonical schema."""
        reader = pq.ParquetFile(io.BytesIO(data))
        actual = reader.schema_arrow
        expected = self._arrow_schema
        if actual.names != list(expected.names):
            raise ValidationError(
                "Parquet column names do not match the canonical schema",
                [f"expected {list(expected.names)}", f"got {actual.names}"],
            )
        mismatches = [
            f"{field.name}: expected {expected.field(field.name).type}, got {field.type}"
            for field in actual
            if field.type != expected.field(field.name).type
        ]
        if mismatches:
            raise ValidationError(
                "Parquet column types do not match the canonical schema", mismatches
            )
