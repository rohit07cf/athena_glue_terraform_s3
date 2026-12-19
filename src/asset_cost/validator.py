"""Dataset validation.

Validation runs on the complete in-memory dataset immediately before it is
serialised, so a malformed month never reaches S3 and never becomes visible to
Athena. Individual field-level rules live on the Pydantic models; this module
covers the dataset-level invariants those models cannot see.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from decimal import Decimal

from asset_cost.errors import ValidationError
from asset_cost.generator import build_record_id
from asset_cost.models import MONEY_SCALE, AssetCostRecord, ReportingPeriod
from asset_cost.schema import DatasetSchema

#: Columns the generator may legitimately leave empty.
_UTILISATION_COLUMNS = ("cpu_utilization_pct", "memory_utilization_pct")

MAX_REPORTED_ISSUES = 50


class DatasetValidator:
    """Validates a generated month of asset cost records."""

    def __init__(self, schema: DatasetSchema, *, expected_currency: str | None = None) -> None:
        self.schema = schema
        self.expected_currency = expected_currency.upper() if expected_currency else None

    def validate(
        self,
        records: Sequence[AssetCostRecord],
        period: ReportingPeriod,
        *,
        expected_record_count: int | None = None,
    ) -> None:
        """Raise :class:`ValidationError` if the dataset is not fit to publish."""
        issues: list[str] = []

        if not records:
            raise ValidationError("dataset contains no records")

        if expected_record_count is not None and len(records) != expected_record_count:
            issues.append(f"expected {expected_record_count} records, got {len(records)}")

        issues.extend(self._check_structure(records))
        issues.extend(self._check_uniqueness(records))
        issues.extend(self._check_record_ids(records, period))
        issues.extend(self._check_business_rules(records))

        if issues:
            raise ValidationError(
                f"dataset validation failed for reporting period {period}",
                issues[:MAX_REPORTED_ISSUES],
            )

    # ------------------------------------------------------------------
    # Structure
    # ------------------------------------------------------------------
    def _check_structure(self, records: Sequence[AssetCostRecord]) -> list[str]:
        """Verify every record exposes exactly the schema's physical columns."""
        issues: list[str] = []
        expected = set(self.schema.column_names)
        nullable = self.schema.nullable_column_names

        # The model is frozen with extra="forbid", so a single structural check
        # against the first record is sufficient to catch schema drift between
        # the canonical document and the Python model.
        actual = set(records[0].to_row())
        missing = expected - actual
        unexpected = actual - expected
        if missing:
            issues.append(f"records are missing schema columns: {sorted(missing)}")
        if unexpected:
            issues.append(f"records contain columns absent from the schema: {sorted(unexpected)}")
        if issues:
            return issues

        for index, record in enumerate(records):
            row = record.to_row()
            for column in self.schema.column_names:
                if row[column] is None and column not in nullable:
                    issues.append(f"record {index} ({record.record_id}): {column} must not be null")
                    if len(issues) >= MAX_REPORTED_ISSUES:
                        return issues
        return issues

    # ------------------------------------------------------------------
    # Uniqueness
    # ------------------------------------------------------------------
    @staticmethod
    def _check_uniqueness(records: Sequence[AssetCostRecord]) -> list[str]:
        issues: list[str] = []
        for field_name in ("asset_id", "record_id"):
            counts = Counter(getattr(record, field_name) for record in records)
            duplicates = [value for value, count in counts.items() if count > 1]
            if duplicates:
                issues.append(
                    f"{len(duplicates)} duplicate {field_name} value(s), "
                    f"e.g. {sorted(duplicates)[:3]}"
                )
        return issues

    # ------------------------------------------------------------------
    # Reporting period consistency
    # ------------------------------------------------------------------
    @staticmethod
    def _check_record_ids(records: Sequence[AssetCostRecord], period: ReportingPeriod) -> list[str]:
        """Record IDs must be the deterministic function of asset and period."""
        issues: list[str] = []
        for record in records:
            expected = build_record_id(record.asset_id, period)
            if record.record_id != expected:
                issues.append(
                    f"record_id {record.record_id} does not match the deterministic ID for "
                    f"asset {record.asset_id} in period {period}"
                )
                if len(issues) >= MAX_REPORTED_ISSUES:
                    break
        return issues

    # ------------------------------------------------------------------
    # Business rules
    # ------------------------------------------------------------------
    def _check_business_rules(self, records: Sequence[AssetCostRecord]) -> list[str]:
        issues: list[str] = []
        for index, record in enumerate(records):
            expected_total = (
                record.compute_cost + record.storage_cost + record.network_cost + record.other_cost
            ).quantize(MONEY_SCALE)
            if expected_total != record.total_cost:
                issues.append(
                    f"record {index} ({record.record_id}): total_cost {record.total_cost} "
                    f"!= sum of components {expected_total}"
                )

            for column in _UTILISATION_COLUMNS:
                value = getattr(record, column)
                if value is not None and not 0.0 <= value <= 100.0:
                    issues.append(
                        f"record {index} ({record.record_id}): {column} {value} outside 0-100"
                    )

            if record.unit_price < Decimal("0"):
                issues.append(f"record {index} ({record.record_id}): unit_price is negative")

            if self.expected_currency and record.currency != self.expected_currency:
                issues.append(
                    f"record {index} ({record.record_id}): currency {record.currency} "
                    f"!= expected {self.expected_currency}"
                )

            if record.ingestion_timestamp.tzinfo is not None:
                issues.append(
                    f"record {index} ({record.record_id}): ingestion_timestamp must be "
                    "timezone-naive UTC"
                )

            if len(issues) >= MAX_REPORTED_ISSUES:
                break
        return issues
