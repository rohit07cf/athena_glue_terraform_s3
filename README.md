# Asset Cost Analytics Data Lake

A serverless proof of concept that generates realistic monthly cloud asset cost
data, writes it to Amazon S3 as Snappy-compressed Apache Parquet partitioned by
reporting year and month, registers the schema in the AWS Glue Data Catalog
through Terraform, and makes it immediately queryable in Amazon Athena — with no
crawler, no ETL job and no manual partition registration.

```text
Python application / AWS Lambda
              │
              ▼
   Mock asset cost generator          deterministic, seed-driven
              │
              ▼
   Schema validation + PyArrow        26 physical columns
              │
              ▼
      Apache Parquet (Snappy)
              │
              ▼
          Amazon S3                   datasets/asset_costs/year=YYYY/month=MM/
   (Hive year/month partitions)
              │
              ▼
        Amazon Athena  ◀──── AWS Glue Data Catalog
   (engine v3, partition projection)  26 + 2 = 28 queryable columns
              │
              ▼
        Query results                 separate, lifecycle-managed bucket
```

**Status.** Everything in this repository is implemented and locally validated:
334 unit tests pass, `ruff` and `terraform validate`/`fmt` are clean, and a full
twelve-month dataset has been generated and verified locally. Nothing has been
applied to a live AWS account — see
[What is verified and what is not](#what-is-verified-and-what-is-not).

---

## Table of contents

- [Quick start](#quick-start)
- [Repository layout](#repository-layout)
- [Dataset](#dataset)
- [Design decisions](#design-decisions)
- [Deployment](#deployment)
- [Querying](#querying)
- [Testing](#testing)
- [Teardown](#teardown)
- [What is verified and what is not](#what-is-verified-and-what-is-not)
- [Evolving this design](#evolving-this-design)
- [Troubleshooting](#troubleshooting)

---

## Quick start

### Locally, with no AWS account

```bash
make install
```

```bash
make test
```

```bash
make generate YEAR=2026 MONTH=12
```

`make generate` writes a real Parquet file to `out/` and prints its shape: 1,000
rows, 26 columns, Snappy. No credentials, no network, no charges.

### Against AWS

Requires the AWS CLI v2, Docker and Terraform ≥ 1.9, plus credentials resolvable
through the standard provider chain.

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars
```

```bash
make deploy
```

```bash
make seed YEAR=2026
```

```bash
make verify YEAR=2026 MONTH=12
```

```bash
make destroy
```

---

## Repository layout

```text
.
├── infra/                          Terraform
│   ├── bootstrap/                  stage 1: the ECR repository, separate state
│   ├── main.tf                     root wiring, canonical schema → Glue columns
│   ├── variables.tf  outputs.tf  providers.tf  versions.tf
│   ├── terraform.tfvars.example
│   └── modules/
│       ├── s3/                     dataset + results buckets
│       ├── glue/                   catalog database, external table, projection
│       ├── athena/                 workgroup, engine config, saved queries
│       ├── lambda/                 container function, log group
│       └── iam/                    ingestion role and query role
├── src/asset_cost/                 application
│   ├── config.py                   environment-driven configuration
│   ├── schema.py                   canonical schema → PyArrow schema
│   ├── models.py                   Pydantic models and payload contract
│   ├── generator.py                deterministic mock data
│   ├── validator.py                dataset-level validation
│   ├── parquet_writer.py           PyArrow / Snappy serialisation
│   ├── s3_client.py                idempotent monthly snapshots
│   ├── athena_client.py            query lifecycle, pagination, statistics
│   ├── service.py                  the pipeline, shared by Lambda and CLI
│   ├── handler.py                  AWS Lambda entry point
│   ├── cli.py                      local command line interface
│   ├── logging_config.py           structured JSON logging
│   └── errors.py                   exception hierarchy
├── schemas/asset_cost_schema.json  THE canonical schema (Python + Terraform)
├── queries/                        13 executable Athena SQL files
├── tests/unit/                     334 tests, AWS mocked
├── tests/integration/              23 live AWS tests, opt-in
├── scripts/                        deploy, invoke, seed, verify, destroy
├── Dockerfile  requirements.txt  requirements.in
├── pyproject.toml  Makefile  .gitignore
└── README.md
```

---

## Dataset

**Grain:** one record per unique asset per reporting month.

**Shape:** 26 physical columns in every Parquet file, plus two Hive partition
keys resolved from the S3 path, giving exactly 28 columns in Athena.

| # | Column | Type | Notes |
|---|---|---|---|
| 1 | `record_id` | `string` | `uuid5(asset_id, year, month)` — deterministic |
| 2 | `asset_id` | `string` | stable across every reporting month |
| 3 | `application_id` | `string` | one of ten applications |
| 4 | `application_name` | `string` | |
| 5 | `cloud_provider` | `string` | `AWS` or `AZURE` |
| 6 | `account_id` | `string` | 12-digit AWS account or Azure subscription GUID |
| 7 | `region` | `string` | provider-appropriate region |
| 8 | `resource_type` | `string` | `COMPUTE`, `STORAGE`, `DATABASE`, `NETWORK` |
| 9 | `resource_name` | `string` | |
| 10 | `environment` | `string` | `PROD`, `DEV`, `QA`, `STAGING` |
| 11 | `cost_center` | `string` | |
| 12 | `business_unit` | `string` | |
| 13 | `owner` | `string` | |
| 14 | `usage_quantity` | `double` | |
| 15 | `usage_unit` | `string` | `Hrs`, `GB-Mo`, `GB` |
| 16 | `unit_price` | `decimal(18,6)` | |
| 17 | `compute_cost` | `decimal(18,2)` | |
| 18 | `storage_cost` | `decimal(18,2)` | |
| 19 | `network_cost` | `decimal(18,2)` | |
| 20 | `other_cost` | `decimal(18,2)` | |
| 21 | `total_cost` | `decimal(18,2)` | always equals the four components |
| 22 | `currency` | `string` | `USD` by default |
| 23 | `cpu_utilization_pct` | `double` | **nullable** — null for storage/network |
| 24 | `memory_utilization_pct` | `double` | **nullable** — null for storage/network |
| 25 | `status` | `string` | `ACTIVE`, `STOPPED`, `RETIRED` |
| 26 | `ingestion_timestamp` | `timestamp` | UTC, microsecond precision |
| P1 | `year` | `string` | partition key, four digits |
| P2 | `month` | `string` | partition key, zero-padded two digits |

### Business rules

- `total_cost = compute_cost + storage_cost + network_cost + other_cost`, always,
  enforced by the model, re-checked by the dataset validator, and re-checkable
  in SQL with `queries/total_cost_validation.sql`.
- All monetary arithmetic uses `decimal.Decimal`. Floats are used only for
  `usage_quantity` and the two utilisation percentages, which are genuinely
  approximate measurements and are typed `double` in the schema.
- Utilisation is between 0 and 100 or **null**. Storage and network assets carry
  null rather than a fabricated zero, because the metric does not apply to them.
- Retired assets report zero usage and zero cost.
- Asset identity and all metadata are invariant across reporting months; only
  costs, usage, utilisation and status vary.
- Timestamps are UTC and timezone-naive (see
  [Timestamps](#timestamps-are-naive-microseconds)).

### Determinism

Generation splits into two independently seeded layers:

| Layer | Seeded from | Consequence |
|---|---|---|
| Asset catalogue (identity, metadata) | `random_seed` alone | asset *N* has the same ID, application, region, account and owner in every month |
| Monthly facts (cost, usage, utilisation) | `(random_seed, year, month, asset_id)` | the same month always reproduces identical figures; different months differ realistically |

Seeds are derived with a SHA-256 digest rather than Python's `hash()`, which is
salted per process, so output is reproducible across runs, machines and Python
versions. With a fixed `ingestion_timestamp`, the Parquet bytes are identical
byte for byte.

### Storage layout

```text
s3://<data-bucket>/
└── datasets/
    └── asset_costs/
        ├── year=2026/
        │   ├── month=01/asset_costs.parquet
        │   ├── month=02/asset_costs.parquet
        │   └── month=12/asset_costs.parquet
        └── year=2027/
            └── month=01/asset_costs.parquet
```

One canonical object per partition. Re-processing a month replaces that object
in place and then sweeps any other object out of the partition prefix, so a
month can never double-count.

---

## Design decisions

### One schema document, two consumers

`schemas/asset_cost_schema.json` is the single source of truth. Python loads it
in `schema.py` and maps each Hive type to its exact PyArrow counterpart;
Terraform loads the *same file* with `jsondecode` in `infra/main.tf` and builds
the Glue columns from it. There is no second schema definition to drift.

Terraform also asserts the shape at plan time:

```hcl
check "schema_shape" {
  assert {
    condition     = length(local.glue_columns) == 26
    error_message = "The canonical schema must declare exactly 26 physical columns..."
  }
  assert {
    condition     = length(local.glue_columns) + length(local.glue_partition_keys) == 28
    error_message = "Athena must expose exactly 28 columns..."
  }
}
```

`tests/unit/test_infrastructure_contract.py` closes the loop from the other
side: it reads the Terraform source and fails if those restated numbers, the
projection template, or the partition key types ever diverge from the schema.

### Partition projection, not a crawler

The Glue table carries these parameters, all Terraform-managed:

| Parameter | Value |
|---|---|
| `projection.enabled` | `true` |
| `projection.year.type` / `.range` / `.digits` | `integer` / `${start},${end}` / `4` |
| `projection.month.type` / `.range` / `.digits` | `integer` / `1,12` / `2` |
| `storage.location.template` | `s3://<bucket>/datasets/asset_costs/year=${year}/month=${month}/` |

Two details matter and are easy to get wrong:

1. **The partition keys are typed `string`, not `int`.** Integer projection with
   `digits = 2` generates zero-padded values such as `"03"`; an `int` column
   would compare against `3` and never match `month=03`.
2. **The template must reproduce the written key layout byte for byte.** A
   mismatch produces a table that plans and queries successfully but returns no
   rows. A unit test renders the template and compares it against
   `DatasetSchema.partition_path()` to catch exactly that.

Because projected partitions need no catalog write, a freshly uploaded file is
queryable immediately. `MSCK REPAIR TABLE` is never needed, and the integration
suite asserts that `glue:GetPartitions` returns an empty list.

The application refuses to ingest a reporting year outside the configured
projection range. Without that guard, a file written for, say, 2031 would sit in
S3 and never appear in a query result — the worst kind of failure, because it is
silent.

### Timestamps are naive microseconds

`ingestion_timestamp` is `pa.timestamp("us")` with no timezone. A timezone-aware
Arrow type makes Parquet set `isAdjustedToUTC=true`, which changes how Athena
interprets the value. Keeping the column naive, and normalising every value to
UTC exactly once in the model validator, means the stored value and the queried
value are the same wall-clock instant. Athena engine version 3 reads INT64
`TIMESTAMP(MICROS)` natively; engine v2 is not supported by this schema.

### Idempotent monthly snapshots

S3 has no atomic "replace this prefix" operation, so replacement is two steps:

1. `PutObject` to the canonical key — overwrites in place;
2. list the partition prefix and `DeleteObjects` anything else.

Step 2 is what makes reprocessing genuinely safe. The Lambda is deployed with
reserved concurrency `1` so two runs for the same month cannot race on the same
key, and `scripts/seed_data.sh` invokes months serially for the same reason.

### Separate ECR bootstrap state

Terraform cannot create a Lambda from a container image that does not exist, and
the image cannot be pushed before its repository exists. `infra/bootstrap/` is a
small stack with its own state holding only the ECR repository; the main stack
reads it back through `data "aws_ecr_repository"` rather than remote state, so
the two remain loosely coupled and the bootstrap stack can be applied, inspected
and destroyed on its own.

`scripts/deploy.sh` runs the five stages in the only order that can work and
resolves the pushed image's `@sha256` digest before applying the main stack, so
the deployed function is pinned to an immutable reference. A Terraform `check`
warns if a mutable tag is supplied instead.

### Two principals, disjoint permissions

| Principal | May | May not |
|---|---|---|
| Ingestion Lambda role | `s3:PutObject`/`GetObject`/`DeleteObject` on `datasets/asset_costs/*`, prefix-scoped `s3:ListBucket`, write to its own log group | anything Athena, anything Glue, anything outside the dataset prefix |
| Athena query role | run queries in the workgroup, read Glue metadata, read the dataset, read/write query results | write or delete anything in the dataset bucket |

The ingestion function has **no** Athena or Glue permissions at all, because it
never reads the catalog or runs a query. A unit test parses the IAM module and
fails if `athena:` or `glue:` ever appears in the Lambda's policy, or if
`s3:PutObject` appears in the query role's dataset statement.

`logs:CreateLogGroup` is also withheld: Terraform creates the log group with a
managed retention policy, so the function does not need to.

### Other choices worth noting

- **No account IDs are hardcoded.** Bucket names are suffixed with
  `data.aws_caller_identity.current.account_id` at apply time, and ARNs are built
  from `aws_partition`. A test fails the build on any 12-digit literal in
  Terraform outside a comment.
- **The dataset bucket is versioned; the results bucket is not.** A bad monthly
  snapshot can be rolled back; query results are regenerable and expire after 14
  days by default.
- **Both buckets** block all public access, enforce bucket-owner ownership, are
  encrypted with SSE-S3 + bucket keys, and carry a policy denying non-TLS
  requests.
- **The workgroup caps bytes scanned per query** (1 GiB by default), which is the
  cheapest available guard against an accidental unpartitioned scan.
- **Reproducible image builds.** `requirements.txt` is a fully resolved,
  hash-pinned closure compiled by `uv pip compile --generate-hashes`; the image
  installs it with `--require-hashes --no-deps`. The Dockerfile's final stage
  imports the handler and asserts 26/28 columns, so a broken image fails the
  build rather than the first invocation.

---

## Deployment

### Prerequisites

| Tool | Version | Why |
|---|---|---|
| Python | 3.12 or 3.13 | application and tests |
| Terraform | ≥ 1.9, < 2.0 | `check` blocks, `use_lockfile` |
| Docker | any recent | builds the Lambda image |
| AWS CLI | v2 | used by the scripts |
| `jq` | optional | prettier `invoke.sh` output |

AWS credentials are resolved through the standard provider chain: environment
variables, shared config, SSO, or an instance/container role. Nothing in this
repository reads or stores a credential.

### The workflow

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars
```

Edit `aws_region` at minimum. `lambda_image_uri` is left as `REPLACE_ME`:
`deploy.sh` passes the resolved digest with `-var`, so you never have to edit it
by hand.

Review the plan before anything is created:

```bash
make plan
```

Then deploy:

```bash
make deploy
```

That runs five stages:

| Stage | What happens | Resumable with |
|---|---|---|
| 1 | `terraform apply` in `infra/bootstrap/` creates the ECR repository | `make deploy-bootstrap` |
| 2 | `docker build --platform linux/amd64` builds the image | `make deploy-image` |
| 3 | `docker push` pushes it to ECR | `make deploy-image` |
| 4 | `aws ecr describe-images` resolves the `@sha256` digest | `make deploy-infra` |
| 5 | `terraform apply` in `infra/` creates S3, Glue, Athena, IAM, CloudWatch and the Lambda | `make deploy-infra` |

Ingest one month:

```bash
make invoke YEAR=2026 MONTH=12
```

Populate a full reporting year:

```bash
make seed YEAR=2026
```

Verify the deployment against the acceptance criteria:

```bash
make verify YEAR=2026 MONTH=12
```

`verify.sh` checks the S3 object and that the partition holds exactly one file;
that Glue reports 26 + 2 = 28 columns with projection enabled; that **no**
partitions are registered in the catalog; that Athena returns exactly the
expected record count; that twelve partitions hold 12,000 records; and that one
month scans materially fewer bytes than the whole year, which is the observable
proof that pruning is happening.

### Configuration reference

All application configuration is environment-driven, with no defaults that name
a real resource. Terraform sets these on the Lambda.

| Variable | Default | Purpose |
|---|---|---|
| `ASSET_COST_DATA_BUCKET` | — | dataset bucket (required to write) |
| `ASSET_COST_RESULTS_BUCKET` | — | Athena results bucket (required to query) |
| `ASSET_COST_DATASET_PREFIX` | `datasets/asset_costs` | key prefix |
| `ASSET_COST_GLUE_DATABASE` | `cost_analytics` | catalog database |
| `ASSET_COST_GLUE_TABLE` | `asset_costs` | catalog table |
| `ASSET_COST_ATHENA_WORKGROUP` | `primary` | workgroup for queries |
| `ASSET_COST_AWS_REGION` | from the AWS chain | region |
| `ASSET_COST_RECORD_COUNT` | `1000` | default assets per month |
| `ASSET_COST_RANDOM_SEED` | `42` | default generation seed |
| `ASSET_COST_CURRENCY` | `USD` | currency code |
| `ASSET_COST_PROJECTION_YEAR_START` | `2024` | must match Terraform |
| `ASSET_COST_PROJECTION_YEAR_END` | `2030` | must match Terraform |
| `ASSET_COST_LOG_LEVEL` | `INFO` | log verbosity |
| `ASSET_COST_ATHENA_TIMEOUT_SECONDS` | `300` | query polling timeout |
| `ASSET_COST_SCHEMA_PATH` | packaged / repo copy | canonical schema location |

To point the local CLI at a deployment:

```bash
eval "$(./scripts/verify.sh --export-env)"
```

### The Lambda contract

Request:

```json
{
  "year": 2026,
  "month": 12,
  "record_count": 1000,
  "random_seed": 42
}
```

`record_count` and `random_seed` default to the configured values, so
`{"year": 2026, "month": 12}` is equivalent. An optional `"dry_run": true`
generates and validates without writing to S3. Unknown fields are rejected, so a
typo such as `"records"` fails loudly instead of silently using the default.

Response:

```json
{
  "status": "SUCCEEDED",
  "year": 2026,
  "month": 12,
  "record_count": 1000,
  "s3_uri": "s3://.../datasets/asset_costs/year=2026/month=12/asset_costs.parquet",
  "parquet_size_bytes": 112923,
  "duration_ms": 108,
  "schema_version": "1.0.0",
  "parquet_columns": 26,
  "athena_columns": 28,
  "total_cost": "311849.89",
  "replaced_objects": [],
  "dry_run": false,
  "aws_request_id": "..."
}
```

A bad request or a known operational failure returns `status: "FAILED"` with a
machine-readable `error_type`. An *unexpected* error is deliberately re-raised
so Lambda marks the invocation as an error and the retry/DLQ behaviour applies.

### The CLI

The CLI and the Lambda share `IngestionService`, so behaviour verified locally
is the behaviour that is deployed.

```bash
asset-cost describe
```

```bash
asset-cost ingest --year 2026 --month 12 --output out/asset_costs.parquet
```

```bash
asset-cost seed --year 2026 --start-month 1 --end-month 12
```

```bash
asset-cost query --file queries/monthly_cost.sql
```

```bash
asset-cost partitions --expect-count 12
```

---

## Querying

Thirteen executable statements live in `queries/`, one statement per file so each
can also be registered as an Athena saved query (Terraform does this by default).
Every file filters on `year`, and all but the year-spanning aggregates also
filter on `month`; a unit test fails the build if one stops pruning.

| File | Purpose |
|---|---|
| `select_assets.sql` | retrieve one month of asset data |
| `count_monthly_assets.sql` | count the assets in one month |
| `monthly_cost.sql` | monthly cost, record count and distinct assets |
| `monthly_cost_trend.sql` | cost trend across a reporting year |
| `month_over_month.sql` | month-over-month comparison with `LAG` window functions |
| `cost_by_provider.sql` | cost split by cloud provider, with percentage of month |
| `cost_by_application.sql` | application-level cost aggregation |
| `cost_by_component.sql` | compute/storage/network/other breakdown with reconciliation |
| `top_assets.sql` | ten most expensive assets |
| `utilization_summary.sql` | average and p95 utilisation by resource type |
| `duplicate_assets.sql` | duplicate asset detection (expects zero rows) |
| `total_cost_validation.sql` | total cost reconciliation (expects zero rows) |
| `data_validation.sql` | eight-check quality gate, one `PASS`/`FAIL` row per check |

```sql
SELECT *
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
LIMIT 100;
```

Partition values are compared as **quoted strings**, because the partition keys
are typed `string` so projection can zero-pad the month.

`data_validation.sql` is the one worth knowing about: it returns one row per
check with a verdict, so a deployment script can assert on it in a single query.

```text
check_name                        actual_value  expectation                    verdict
record_count_is_1000              1000          = 1000                         PASS
no_duplicate_assets               0             duplicate asset_id count = 0   PASS
no_duplicate_record_ids           0             duplicate record_id count = 0  PASS
total_cost_equals_components      0             mismatching rows = 0           PASS
cpu_utilization_within_bounds     0             rows outside 0-100 = 0         PASS
memory_utilization_within_bounds  0             rows outside 0-100 = 0         PASS
no_negative_costs                 0             rows with total_cost < 0 = 0   PASS
single_expected_currency          1             distinct currencies = 1 ...    PASS
```

---

## Testing

### Unit tests — 334, no AWS

```bash
make test
```

AWS is mocked throughout: `moto` for S3, a scripted fake client for the Athena
lifecycle. No credentials are read, nothing is created, nothing costs money.

| Area | Covered |
|---|---|
| Schema | 26/2/28 counts, exact Hive→Arrow type mapping, nullability, malformed documents, drift |
| Generation | determinism, seed sensitivity, metadata stability across months and years, record-ID derivation, realism, the pinned record-ID regression value |
| Business rules | total cost reconciliation, decimal scales, non-negative costs, utilisation bounds and nulls, retired assets, currency normalisation, UTC timestamps |
| Reporting periods | month and year bounds, non-integer input, projection-range enforcement, inclusive boundaries, zero padding |
| Parquet | 26 columns, partition keys excluded, column names and order, exact types, Snappy, value round-trip, decimals staying decimals, null round-trip, byte-identical output, format version |
| Validation | empty datasets, wrong counts, duplicate asset and record IDs, wrong-period records, broken totals, nulls, schema drift, issue capping |
| S3 | canonical key, metadata, idempotent replacement, stray-object sweep, >1000-key pagination, partition discovery, error translation |
| Athena | submission, trailing semicolons, result-location precedence, queued/running polling, failure, cancellation, timeout + cancel, header-row skipping, pagination, row padding, statistics |
| Handler | documented payload, configured defaults, invalid month, unknown field, empty/None events, projection-range failure, issue surfacing, unexpected errors propagating |
| CLI | every subcommand, dry run, local output, range validation, partition assertions, mocked query path |
| Queries | Trino parse, single statement per file, catalog target, partition filters, quoted partition values, window-function presence, validation checks |
| Infrastructure contract | Terraform's restated column counts, projection template vs written paths, projection digits and types, SerDe and formats, absence of crawlers/ETL/partition resources, no hardcoded account IDs, least privilege, bucket posture |

### Integration tests — 23, live AWS, opt-in

```bash
make integration-test YEAR=2026 MONTH=12
```

Skipped unless `ASSET_COST_RUN_INTEGRATION=1`, so `make test` can never reach
AWS. They invoke the real Lambda, read real S3 objects and run real Athena
queries — a few cents and a couple of minutes.

They verify: Lambda invocation and payload rejection; the Parquet object's
existence, 26 columns, exact types, Snappy compression and row count; that the
partition holds one object; that Glue reports 28 columns with projection
enabled and **zero** registered partitions; that one month returns exactly
1,000 records; that a brand-new month is queryable immediately with no catalog
maintenance; that reprocessing does not change the count; that twelve partitions
hold 12,000 records; that partition pruning measurably reduces bytes scanned;
that Athena's aggregate total matches a locally regenerated month exactly; that
month-over-month returns twelve comparable rows; that the validation gate passes
all eight checks; that every shipped query executes; and that application-level
aggregation reconciles to the grand total.

### Lint and validate

```bash
make lint
```

```bash
make validate
```

---

## Teardown

```bash
make destroy
```

Destruction requires typing `destroy` — twice, once for the data and once for the
ECR repository. `ASSET_COST_ASSUME_YES=1` bypasses the prompts for CI.

Two things block a naive `terraform destroy`, and both are handled:

- **Versioned objects.** The data bucket keeps every version and delete marker.
  `destroy.sh` empties both buckets of all versions and markers first.
  `force_destroy_buckets = true` in the example tfvars is belt and braces.
- **ECR images.** The repository cannot be deleted while it holds images.
  `destroy.sh` batch-deletes them, and `force_delete_repository = true` covers
  the rest.

`--keep-data` removes the dataset bucket from Terraform state instead of
deleting it; `--keep-ecr` leaves the repository and its images in place.

Not deleted: local Terraform state files, and anything this project did not
create.

---

## What is verified and what is not

### Verified locally in this repository

| Check | Result |
|---|---|
| Unit tests | **334 passed**, 23 live tests correctly skipped |
| `ruff check` / `ruff format --check` | clean, 33 files |
| `terraform fmt -check -recursive` | clean |
| `terraform validate` (both stacks) | **Success** |
| `shellcheck -S warning scripts/*.sh` | clean |
| Parquet file shape | 1,000 rows, **26 columns**, Snappy, format 2.6 |
| Twelve-month dataset (local Hive layout, read back with partition discovery) | **28 queryable columns**, **12,000 records**, **12 partitions**, 1,000 per month |
| Asset identity across 12 months | 1,000 distinct assets, 12,000 distinct record IDs, **0** assets with varying metadata |
| Cost reconciliation across 12,000 records | **0** mismatches |
| Utilisation bounds across 12,000 records | **0** out of range |
| Month-over-month window query | 12 rows, NULL first month, correct deltas |
| Hash-pinned dependency install + handler import + 26/28 assertion, inside a container | passed |
| Lambda handler invoked inside a container | `SUCCEEDED`, 1,000 records, 108 ms |
| All 13 SQL files | parse as single Trino statements |

### Requires live AWS deployment to verify

Everything that needs a real AWS control plane is implemented and unit-tested
against mocks, but has not been executed against an account:

- `terraform apply` of either stack, and therefore the real Glue table, Athena
  workgroup, IAM roles, buckets and Lambda.
- Athena actually reading the Parquet decimals and `TIMESTAMP(MICROS)`, and
  partition projection resolving real S3 prefixes. The layout, types and
  template are asserted locally; the engine's interpretation of them is not.
- The 23 integration tests, including the partition-pruning statistics.
- End-to-end execution of `deploy.sh`, `invoke.sh`, `seed_data.sh`, `verify.sh`
  and `destroy.sh` against AWS. They are syntax-checked and shellcheck-clean.

Run `make deploy && make seed && make verify && make integration-test` to close
that gap.

### Two environment limitations worth flagging

1. **The Lambda base image could not be pulled here.** `public.ecr.aws` serves
   its layer blobs from a CloudFront host this sandbox's network policy blocks,
   so `docker build` against `public.ecr.aws/lambda/python:3.12` fails with a DNS
   error. The Dockerfile's logic — the hash-pinned install, the packaged schema
   layout, the import self-check and a real handler invocation — was instead
   validated against an equivalent `python:3.12-slim` base, which all passed.
   `make docker-build` should work unchanged anywhere `public.ecr.aws` is
   reachable.
2. **The committed lock files carry one platform's hashes.**
   `registry.terraform.io` is blocked here, so the AWS provider was installed
   from `releases.hashicorp.com` (checksum verified) through a filesystem
   mirror. `infra/.terraform.lock.hcl` and `infra/bootstrap/.terraform.lock.hcl`
   are committed and pin **AWS provider 6.75.0**, but hold only the
   `linux_amd64` hash. On macOS or Windows, add your platform once:

```bash
terraform -chdir=infra providers lock -platform=darwin_arm64 -platform=linux_amd64
```

---

## Evolving this design

This proof of concept deliberately keeps one Parquet file per partition. That is
the right call at 1,000 records a month (~113 KB) and the wrong call at scale.
Here is how each constraint lifts, in the order you would hit it.

### Multiple files per partition

Nothing in the catalog assumes a single file — Athena reads every object under a
partition prefix. The single-file rule is enforced only by `s3_client.py`'s
sweep and the canonical file name. To allow many:

1. Change `object_key()` to include a discriminator, e.g.
   `asset_costs-{batch_id}.parquet`.
2. Replace the sweep with a **write-then-delete-others** sequence keyed on a
   batch marker, or move to the partition-swap pattern below.
3. Drop the "exactly one object" assertion in `verify.sh` and the corresponding
   test.

Target 128 MB–1 GB per file. Many small files are the most common cause of slow,
expensive Athena queries.

### Idempotent replacement at scale

The current sweep is a list-then-delete, which is not atomic. For larger
datasets, write each run to a staging prefix and then swap:

- Write to `datasets/asset_costs_staging/run=<id>/year=.../month=.../`.
- Validate the staged data by querying it through a second Glue table.
- Switch the live partition by copying or by updating the projection template to
  a new root. With projection there is no partition metadata to update, so the
  swap is a template change plus an S3 move.

Alternatively, adopt **Apache Iceberg**, which Athena supports natively and which
gives atomic snapshot replacement, time travel and schema evolution for free.
That is the natural destination for this dataset if it stops being a PoC.

### Incremental processing

The generator produces a whole month at once. For incremental arrival:

1. Add a `batch_id` or `ingestion_date` column.
2. Append per-batch files inside the monthly partition.
3. Deduplicate at query time with
   `ROW_NUMBER() OVER (PARTITION BY asset_id ORDER BY ingestion_timestamp DESC)`,
   or compact nightly into one file per month.

### Larger datasets

- **Partition granularity.** Add `day` to the projection if daily volume makes
  monthly partitions too large; the template extends naturally.
- **Sort order.** Sort within each file by the most selective predicate
  (`application_id` or `cost_center`) so Parquet row-group statistics let Athena
  skip row groups as well as partitions.
- **Memory.** `parquet_writer.py` buffers the whole month in memory. Past a few
  million rows, switch to `pq.ParquetWriter` and write row group by row group
  from a generator, and raise the Lambda's memory or move to Fargate/Glue.
- **Projection range.** Widen `projection_year_start`/`_end` as needed, but keep
  the range tight: Athena enumerates every projected partition for a query that
  does not constrain the key, so a 100-year range costs real planning time.

### Operational extensions

The architecture stays unchanged if you add:

- **EventBridge Scheduler** → monthly invocation on a cron.
- **Step Functions** → fan-out across accounts or providers, with retries.
- **SNS/SQS DLQ** → failure handling for asynchronous invocations.
- **Real cost data** → replace `generator.py` with a CUR or Azure Cost Management
  reader. `validator.py`, `parquet_writer.py`, `s3_client.py` and the whole
  catalog are unaffected, which is the point of keeping generation behind a
  single module.
- **QuickSight** → point it at the Athena workgroup; the 28-column table needs no
  further modelling.

---

## Troubleshooting

**Athena returns zero rows but the file is in S3.**
The projection template does not match the written keys, or the reporting year is
outside the projection range. Compare:

```bash
terraform -chdir=infra output partition_projection_template
```

```bash
aws s3 ls "s3://$(terraform -chdir=infra output -raw data_bucket_name)/datasets/asset_costs/" --recursive
```

**`HIVE_PARTITION_SCHEMA_MISMATCH`.**
The Parquet file's columns no longer match the catalog. Re-apply Terraform so the
table is rebuilt from the canonical schema, and confirm with
`asset-cost describe --parquet <file>`.

**`terraform apply` fails on `data.aws_ecr_repository`.**
The bootstrap stack has not been applied, or it was applied in a different
region. Run `make deploy-bootstrap` and check that `aws_region` matches.

**`InvalidParameterValueException: The image manifest ... is not supported`.**
The image was pushed as an OCI index with attestations. `deploy.sh` passes
`--provenance=false` for exactly this reason; use it rather than a bare
`docker build`.

**`terraform destroy` fails on a non-empty bucket.**
Use `make destroy`, which empties all object versions first, or set
`force_destroy_buckets = true`.

**Queries are cancelled for scanning too much data.**
The workgroup caps bytes scanned per query. Add partition filters, or raise
`athena_bytes_scanned_cutoff_per_query`.

**`make seed` reports failed months.**
Check the structured logs:

```bash
aws logs tail "$(terraform -chdir=infra output -raw lambda_log_group_name)" --since 15m
```

---

## Licence

MIT. The generated data is entirely synthetic and represents no real
organisation, account or cost.
