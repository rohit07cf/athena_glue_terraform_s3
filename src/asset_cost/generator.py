"""Deterministic mock asset cost data generation.

Determinism is split in two:

* The **asset catalogue** (identity and metadata) is derived from the random
  seed alone, so asset ``N`` has the same ID, application, region and owner in
  every reporting month.
* **Costs and utilisation** are derived from ``(seed, year, month, asset_id)``,
  so the same month always reproduces byte-identical figures while different
  months differ realistically.

All monetary arithmetic uses :class:`decimal.Decimal`; floats are used only for
usage quantities and utilisation percentages, which are genuinely approximate
measurements and are typed as ``double`` in the schema.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import random
import uuid
from collections.abc import Iterator, Sequence
from decimal import Decimal

from asset_cost.config import DEFAULT_CURRENCY
from asset_cost.errors import ReportingPeriodError
from asset_cost.models import (
    MONEY_SCALE,
    PRICE_SCALE,
    AssetCostRecord,
    AssetProfile,
    ReportingPeriod,
)

#: Stable namespace for deterministic record IDs (uuid5 of a fixed DNS name).
RECORD_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "asset-cost-analytics.example.com")

AWS_REGIONS: tuple[str, ...] = (
    "us-east-1",
    "us-west-2",
    "eu-west-1",
    "eu-central-1",
    "ap-southeast-1",
    "ap-south-1",
)
AZURE_REGIONS: tuple[str, ...] = (
    "eastus",
    "westeurope",
    "northeurope",
    "southeastasia",
    "centralindia",
    "uksouth",
)

ENVIRONMENTS: tuple[tuple[str, float], ...] = (
    ("PROD", 0.45),
    ("DEV", 0.25),
    ("QA", 0.18),
    ("STAGING", 0.12),
)

STATUSES: tuple[tuple[str, float], ...] = (
    ("ACTIVE", 0.86),
    ("STOPPED", 0.10),
    ("RETIRED", 0.04),
)

RESOURCE_TYPES: tuple[tuple[str, float], ...] = (
    ("COMPUTE", 0.40),
    ("STORAGE", 0.26),
    ("DATABASE", 0.20),
    ("NETWORK", 0.14),
)

#: Resource types for which CPU and memory utilisation are meaningful. Storage
#: and network assets report NULL utilisation rather than a fabricated zero.
UTILISATION_APPLICABLE: frozenset[str] = frozenset({"COMPUTE", "DATABASE"})

APPLICATIONS: tuple[tuple[str, str, str], ...] = (
    ("APP-1001", "Customer Portal", "Digital Channels"),
    ("APP-1002", "Payments Gateway", "Payments"),
    ("APP-1003", "Fraud Detection", "Risk and Compliance"),
    ("APP-1004", "Data Warehouse", "Enterprise Data"),
    ("APP-1005", "Mobile Banking", "Digital Channels"),
    ("APP-1006", "Identity Service", "Platform Engineering"),
    ("APP-1007", "Reporting Suite", "Finance Systems"),
    ("APP-1008", "Partner API", "Open Banking"),
    ("APP-1009", "Marketing Automation", "Marketing"),
    ("APP-1010", "Core Ledger", "Core Banking"),
)

COST_CENTERS: tuple[str, ...] = (
    "CC-4100",
    "CC-4200",
    "CC-4300",
    "CC-5100",
    "CC-5200",
    "CC-6100",
)

OWNERS: tuple[str, ...] = (
    "platform-engineering@example.com",
    "data-engineering@example.com",
    "payments-sre@example.com",
    "risk-tech@example.com",
    "digital-apps@example.com",
    "finance-systems@example.com",
)

#: Size of the deterministic cloud account / subscription pools. Real estates
#: have a handful of accounts shared by many assets, not one account per asset.
AWS_ACCOUNT_COUNT = 6
AZURE_SUBSCRIPTION_COUNT = 4

AWS_RESOURCE_NAMES: dict[str, tuple[str, str]] = {
    "COMPUTE": ("ec2-instance", "Hrs"),
    "STORAGE": ("s3-bucket", "GB-Mo"),
    "DATABASE": ("rds-instance", "Hrs"),
    "NETWORK": ("nat-gateway", "GB"),
}
AZURE_RESOURCE_NAMES: dict[str, tuple[str, str]] = {
    "COMPUTE": ("vm", "Hrs"),
    "STORAGE": ("blob-container", "GB-Mo"),
    "DATABASE": ("sql-database", "Hrs"),
    "NETWORK": ("app-gateway", "GB"),
}

#: Indicative unit price bands per (provider, resource_type), in USD.
UNIT_PRICE_BANDS: dict[tuple[str, str], tuple[str, str]] = {
    ("AWS", "COMPUTE"): ("0.020000", "1.850000"),
    ("AWS", "STORAGE"): ("0.004000", "0.125000"),
    ("AWS", "DATABASE"): ("0.085000", "3.400000"),
    ("AWS", "NETWORK"): ("0.010000", "0.090000"),
    ("AZURE", "COMPUTE"): ("0.018000", "1.920000"),
    ("AZURE", "STORAGE"): ("0.003500", "0.140000"),
    ("AZURE", "DATABASE"): ("0.090000", "3.600000"),
    ("AZURE", "NETWORK"): ("0.012000", "0.105000"),
}

#: Usage quantity bands per usage unit.
USAGE_BANDS: dict[str, tuple[float, float]] = {
    "Hrs": (120.0, 744.0),
    "GB-Mo": (50.0, 24_000.0),
    "GB": (5.0, 9_000.0),
}

#: Environment cost multipliers: production carries the bulk of the spend.
ENVIRONMENT_MULTIPLIER: dict[str, Decimal] = {
    "PROD": Decimal("1.00"),
    "STAGING": Decimal("0.45"),
    "QA": Decimal("0.30"),
    "DEV": Decimal("0.22"),
}


def _weighted_choice(rng: random.Random, options: Sequence[tuple[str, float]]) -> str:
    """Pick one option using the supplied weights."""
    values = [value for value, _ in options]
    weights = [weight for _, weight in options]
    return rng.choices(values, weights=weights, k=1)[0]


def _derive_seed(*parts: object) -> int:
    """Derive a stable 64-bit seed from the given parts.

    ``hash()`` is salted per process, so a cryptographic digest is used instead
    to keep generation reproducible across runs, machines and Python versions.
    """
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def validate_reporting_period(
    year: int,
    month: int,
    *,
    projection_year_start: int | None = None,
    projection_year_end: int | None = None,
) -> ReportingPeriod:
    """Validate a reporting period, optionally against the projection range.

    The projection check matters because Athena's partition projection only
    materialises partitions inside the configured year range: a file written
    outside that range would sit in S3 and never appear in query results.
    """
    if not isinstance(year, int) or isinstance(year, bool):
        raise ReportingPeriodError(f"reporting year must be an integer, got {year!r}")
    if not isinstance(month, int) or isinstance(month, bool):
        raise ReportingPeriodError(f"reporting month must be an integer, got {month!r}")
    if not 1 <= month <= 12:
        raise ReportingPeriodError(f"reporting month must be between 1 and 12, got {month}")
    if not 1970 <= year <= 9999:
        raise ReportingPeriodError(f"reporting year must be between 1970 and 9999, got {year}")

    period = ReportingPeriod(year=year, month=month)
    if (
        projection_year_start is not None
        and projection_year_end is not None
        and not period.within_projection(projection_year_start, projection_year_end)
    ):
        raise ReportingPeriodError(
            f"reporting year {year} is outside the Athena partition projection range "
            f"{projection_year_start}-{projection_year_end}; widen "
            "projection_year_start/projection_year_end in Terraform before ingesting it"
        )
    return period


def build_record_id(asset_id: str, period: ReportingPeriod) -> str:
    """Deterministic record ID for one asset in one reporting period."""
    key = f"{asset_id}|{period.year_partition}|{period.month_partition}"
    return str(uuid.uuid5(RECORD_ID_NAMESPACE, key))


class AssetCostGenerator:
    """Generates deterministic, realistic monthly asset cost records."""

    def __init__(
        self,
        *,
        record_count: int,
        random_seed: int,
        currency: str = DEFAULT_CURRENCY,
    ) -> None:
        if record_count < 1:
            raise ValueError("record_count must be at least 1")
        self.record_count = record_count
        self.random_seed = random_seed
        self.currency = currency.upper()
        self._profiles: tuple[AssetProfile, ...] | None = None
        self._account_pools: dict[str, tuple[str, ...]] = {}

    # ------------------------------------------------------------------
    # Asset catalogue (month invariant)
    # ------------------------------------------------------------------
    @property
    def profiles(self) -> tuple[AssetProfile, ...]:
        """The month-invariant asset catalogue, built once and cached."""
        if self._profiles is None:
            self._profiles = tuple(self._build_profile(index) for index in range(self.record_count))
        return self._profiles

    def _account_pool(self, provider: str) -> tuple[str, ...]:
        """Deterministic pool of account IDs / subscription IDs for a provider."""
        cached = self._account_pools.get(provider)
        if cached is not None:
            return cached
        rng = random.Random(_derive_seed("accounts", self.random_seed, provider))
        if provider == "AWS":
            pool = tuple(f"{rng.randrange(10**11, 10**12):012d}" for _ in range(AWS_ACCOUNT_COUNT))
        else:
            pool = tuple(
                str(uuid.UUID(int=rng.getrandbits(128), version=4))
                for _ in range(AZURE_SUBSCRIPTION_COUNT)
            )
        self._account_pools[provider] = pool
        return pool

    def _build_profile(self, index: int) -> AssetProfile:
        rng = random.Random(_derive_seed("profile", self.random_seed, index))

        provider = "AWS" if rng.random() < 0.62 else "AZURE"
        resource_type = _weighted_choice(rng, RESOURCE_TYPES)
        region = rng.choice(AWS_REGIONS if provider == "AWS" else AZURE_REGIONS)
        application_id, application_name, business_unit = rng.choice(APPLICATIONS)
        environment = _weighted_choice(rng, ENVIRONMENTS)

        name_prefix, usage_unit = (
            AWS_RESOURCE_NAMES if provider == "AWS" else AZURE_RESOURCE_NAMES
        )[resource_type]

        pool = self._account_pool(provider)
        account_id = pool[rng.randrange(len(pool))]

        asset_id = f"{provider.lower()}-{resource_type.lower()}-{index:06d}"

        return AssetProfile(
            asset_id=asset_id,
            application_id=application_id,
            application_name=application_name,
            cloud_provider=provider,
            account_id=account_id,
            region=region,
            resource_type=resource_type,
            resource_name=f"{name_prefix}-{application_id.lower()}-{index:06d}",
            environment=environment,
            cost_center=rng.choice(COST_CENTERS),
            business_unit=business_unit,
            owner=rng.choice(OWNERS),
            usage_unit=usage_unit,
        )

    # ------------------------------------------------------------------
    # Monthly facts
    # ------------------------------------------------------------------
    def generate(
        self,
        period: ReportingPeriod,
        *,
        ingestion_timestamp: dt.datetime | None = None,
    ) -> list[AssetCostRecord]:
        """Generate the full set of records for one reporting month."""
        return list(self.iter_records(period, ingestion_timestamp=ingestion_timestamp))

    def iter_records(
        self,
        period: ReportingPeriod,
        *,
        ingestion_timestamp: dt.datetime | None = None,
    ) -> Iterator[AssetCostRecord]:
        """Yield records for one reporting month in catalogue order."""
        stamp = ingestion_timestamp or dt.datetime.now(dt.UTC)
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(dt.UTC).replace(tzinfo=None)
        for profile in self.profiles:
            yield self._build_record(profile, period, stamp)

    def _build_record(
        self,
        profile: AssetProfile,
        period: ReportingPeriod,
        ingestion_timestamp: dt.datetime,
    ) -> AssetCostRecord:
        rng = random.Random(
            _derive_seed("facts", self.random_seed, period.year, period.month, profile.asset_id)
        )

        status = _weighted_choice(rng, STATUSES)
        usage_low, usage_high = USAGE_BANDS[profile.usage_unit]
        usage_quantity = round(rng.uniform(usage_low, usage_high), 4)

        # Stopped assets still accrue storage charges; retired assets accrue none.
        if status == "RETIRED":
            usage_quantity = 0.0
        elif status == "STOPPED" and profile.resource_type in {"COMPUTE", "DATABASE"}:
            usage_quantity = round(usage_quantity * 0.08, 4)

        price_low, price_high = UNIT_PRICE_BANDS[(profile.cloud_provider, profile.resource_type)]
        unit_price = (
            Decimal(price_low)
            + (Decimal(price_high) - Decimal(price_low)) * Decimal(str(round(rng.random(), 6)))
        ).quantize(PRICE_SCALE)

        multiplier = ENVIRONMENT_MULTIPLIER[profile.environment]
        base_cost = (Decimal(str(usage_quantity)) * unit_price * multiplier).quantize(MONEY_SCALE)

        compute_cost, storage_cost, network_cost, other_cost = self._split_costs(
            rng, profile.resource_type, base_cost
        )
        total_cost = (compute_cost + storage_cost + network_cost + other_cost).quantize(MONEY_SCALE)

        cpu_pct: float | None = None
        memory_pct: float | None = None
        if profile.resource_type in UTILISATION_APPLICABLE and status == "ACTIVE":
            cpu_pct = round(min(100.0, max(0.0, rng.gauss(mu=42.0, sigma=18.0))), 2)
            memory_pct = round(min(100.0, max(0.0, rng.gauss(mu=58.0, sigma=15.0))), 2)
        elif profile.resource_type in UTILISATION_APPLICABLE and status == "STOPPED":
            cpu_pct = 0.0
            memory_pct = 0.0

        return AssetCostRecord(
            record_id=build_record_id(profile.asset_id, period),
            asset_id=profile.asset_id,
            application_id=profile.application_id,
            application_name=profile.application_name,
            cloud_provider=profile.cloud_provider,
            account_id=profile.account_id,
            region=profile.region,
            resource_type=profile.resource_type,
            resource_name=profile.resource_name,
            environment=profile.environment,
            cost_center=profile.cost_center,
            business_unit=profile.business_unit,
            owner=profile.owner,
            usage_quantity=usage_quantity,
            usage_unit=profile.usage_unit,
            unit_price=unit_price,
            compute_cost=compute_cost,
            storage_cost=storage_cost,
            network_cost=network_cost,
            other_cost=other_cost,
            total_cost=total_cost,
            currency=self.currency,
            cpu_utilization_pct=cpu_pct,
            memory_utilization_pct=memory_pct,
            status=status,
            ingestion_timestamp=ingestion_timestamp,
        )

    @staticmethod
    def _split_costs(
        rng: random.Random, resource_type: str, base_cost: Decimal
    ) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        """Split a monthly cost across the four cost components.

        The dominant component depends on the resource type. The split is done
        with exact decimal arithmetic and the residual is assigned to
        ``other_cost``, so the four components always re-sum to ``base_cost``
        with no rounding drift. The configured weight bands sum to at most
        0.965 including jitter, which guarantees a non-negative residual.
        """
        weights = {
            "COMPUTE": (Decimal("0.82"), Decimal("0.07"), Decimal("0.06")),
            "DATABASE": (Decimal("0.68"), Decimal("0.20"), Decimal("0.05")),
            "STORAGE": (Decimal("0.02"), Decimal("0.88"), Decimal("0.05")),
            "NETWORK": (Decimal("0.03"), Decimal("0.02"), Decimal("0.90")),
        }[resource_type]

        jitter = Decimal(str(round(rng.uniform(-0.03, 0.03), 4)))
        compute_share = max(Decimal("0"), weights[0] + jitter)
        storage_share = max(Decimal("0"), weights[1] - jitter / 2)
        network_share = max(Decimal("0"), weights[2])

        compute_cost = (base_cost * compute_share).quantize(MONEY_SCALE)
        storage_cost = (base_cost * storage_share).quantize(MONEY_SCALE)
        network_cost = (base_cost * network_share).quantize(MONEY_SCALE)
        other_cost = base_cost - compute_cost - storage_cost - network_cost

        if other_cost < 0:  # pragma: no cover - unreachable for the weight bands above
            raise AssertionError(
                f"cost split overshot the base cost for {resource_type}: "
                f"{compute_cost}+{storage_cost}+{network_cost} > {base_cost}"
            )

        return (compute_cost, storage_cost, network_cost, other_cost.quantize(MONEY_SCALE))
