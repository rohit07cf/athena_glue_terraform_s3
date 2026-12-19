"""Typed domain models.

Pydantic is used where it earns its keep: validating the untrusted Lambda event
payload and enforcing the per-record business rules that the rest of the
pipeline relies on (monetary totals, utilisation bounds, currency codes).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from asset_cost.config import (
    DEFAULT_CURRENCY,
    DEFAULT_PROJECTION_YEAR_END,
    DEFAULT_PROJECTION_YEAR_START,
    DEFAULT_RANDOM_SEED,
    DEFAULT_RECORD_COUNT,
)

MONEY_SCALE = Decimal("0.01")
PRICE_SCALE = Decimal("0.000001")

CloudProvider = Literal["AWS", "AZURE"]
ResourceType = Literal["COMPUTE", "STORAGE", "DATABASE", "NETWORK"]
Environment = Literal["PROD", "DEV", "QA", "STAGING"]
AssetStatus = Literal["ACTIVE", "STOPPED", "RETIRED"]

Percentage = Annotated[float, Field(ge=0.0, le=100.0)]


class ReportingPeriod(BaseModel):
    """A validated reporting year/month pair."""

    model_config = ConfigDict(frozen=True)

    year: int = Field(ge=1970, le=9999)
    month: int = Field(ge=1, le=12)

    @property
    def year_partition(self) -> str:
        return f"{self.year:04d}"

    @property
    def month_partition(self) -> str:
        return f"{self.month:02d}"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.year_partition}-{self.month_partition}"

    def within_projection(self, start: int, end: int) -> bool:
        """Whether this period falls inside the configured projection range."""
        return start <= self.year <= end


class IngestionRequest(BaseModel):
    """Validated Lambda / CLI ingestion payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    year: int = Field(ge=1970, le=9999)
    month: int = Field(ge=1, le=12)
    record_count: int = Field(default=DEFAULT_RECORD_COUNT, ge=1, le=1_000_000)
    random_seed: int = Field(default=DEFAULT_RANDOM_SEED, ge=0, le=2**32 - 1)
    dry_run: bool = Field(
        default=False,
        description="Generate and validate the dataset without writing to S3.",
    )

    @property
    def period(self) -> ReportingPeriod:
        return ReportingPeriod(year=self.year, month=self.month)


class AssetCostRecord(BaseModel):
    """One asset's cost and utilisation for one reporting month.

    Field order matches the canonical schema, which is also the physical column
    order written to Parquet.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    application_name: str = Field(min_length=1)
    cloud_provider: CloudProvider
    account_id: str = Field(min_length=1)
    region: str = Field(min_length=1)
    resource_type: ResourceType
    resource_name: str = Field(min_length=1)
    environment: Environment
    cost_center: str = Field(min_length=1)
    business_unit: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    usage_quantity: float = Field(ge=0.0)
    usage_unit: str = Field(min_length=1)
    unit_price: Decimal = Field(ge=0)
    compute_cost: Decimal = Field(ge=0)
    storage_cost: Decimal = Field(ge=0)
    network_cost: Decimal = Field(ge=0)
    other_cost: Decimal = Field(ge=0)
    total_cost: Decimal = Field(ge=0)
    currency: str = Field(default=DEFAULT_CURRENCY, min_length=3, max_length=3)
    cpu_utilization_pct: Percentage | None = None
    memory_utilization_pct: Percentage | None = None
    status: AssetStatus
    ingestion_timestamp: dt.datetime

    @field_validator("currency")
    @classmethod
    def _currency_upper(cls, value: str) -> str:
        if not value.isalpha():
            raise ValueError("currency must be an ISO 4217 alphabetic code")
        return value.upper()

    @field_validator("compute_cost", "storage_cost", "network_cost", "other_cost", "total_cost")
    @classmethod
    def _money_scale(cls, value: Decimal) -> Decimal:
        if value != value.quantize(MONEY_SCALE):
            raise ValueError("monetary values must have at most 2 decimal places")
        return value.quantize(MONEY_SCALE)

    @field_validator("unit_price")
    @classmethod
    def _price_scale(cls, value: Decimal) -> Decimal:
        if value != value.quantize(PRICE_SCALE):
            raise ValueError("unit_price must have at most 6 decimal places")
        return value.quantize(PRICE_SCALE)

    @field_validator("ingestion_timestamp")
    @classmethod
    def _timestamp_is_utc_naive(cls, value: dt.datetime) -> dt.datetime:
        """Normalise to a timezone-naive UTC timestamp.

        Parquet stores the column as TIMESTAMP(MICROS) without a timezone and
        Athena reads it as a wall-clock value, so every timestamp is converted
        to UTC and stripped of its offset exactly once, here.
        """
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC).replace(tzinfo=None)
        return value.replace(microsecond=value.microsecond)

    @model_validator(mode="after")
    def _total_cost_matches_components(self) -> AssetCostRecord:
        expected = (
            self.compute_cost + self.storage_cost + self.network_cost + self.other_cost
        ).quantize(MONEY_SCALE)
        if expected != self.total_cost:
            raise ValueError(
                "total_cost must equal compute_cost + storage_cost + network_cost + "
                f"other_cost (expected {expected}, got {self.total_cost})"
            )
        return self

    def to_row(self) -> dict[str, Any]:
        """Return the record as a plain dict keyed by physical column name."""
        return self.model_dump(mode="python")


class AssetProfile(BaseModel):
    """Month-invariant metadata for a single asset.

    The generator builds the profile catalogue from the random seed alone, so
    the same asset keeps identical metadata across every reporting month while
    its costs and utilisation vary.
    """

    model_config = ConfigDict(frozen=True)

    asset_id: str
    application_id: str
    application_name: str
    cloud_provider: CloudProvider
    account_id: str
    region: str
    resource_type: ResourceType
    resource_name: str
    environment: Environment
    cost_center: str
    business_unit: str
    owner: str
    usage_unit: str


class ProjectionRange(BaseModel):
    """Athena partition projection year bounds."""

    model_config = ConfigDict(frozen=True)

    start: int = Field(default=DEFAULT_PROJECTION_YEAR_START, ge=1970, le=9999)
    end: int = Field(default=DEFAULT_PROJECTION_YEAR_END, ge=1970, le=9999)

    @model_validator(mode="after")
    def _ordered(self) -> ProjectionRange:
        if self.start > self.end:
            raise ValueError("projection year start must not be greater than end")
        return self
