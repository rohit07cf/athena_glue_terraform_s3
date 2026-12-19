#!/usr/bin/env bash
#
# Verify a deployed environment against the project's acceptance criteria.
#
# Checks, in order: the S3 object exists and holds one file per partition; the
# Glue table exposes 26 + 2 = 28 columns with partition projection enabled; the
# catalog holds no registered partitions; Athena returns exactly the expected
# record count; and partition pruning actually reduces bytes scanned.
#
# Usage:
#   scripts/verify.sh [--year 2026] [--month 12] [--expect-records 1000]
#   scripts/verify.sh --export-env     # print the env for the integration suite

set -euo pipefail
# shellcheck source=scripts/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

YEAR="$(date -u +%Y)"
MONTH="$(date -u +%m)"
EXPECT_RECORDS=1000
EXPORT_ENV=0

usage() {
  sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --year)            YEAR="${2:?--year needs a value}"; shift 2 ;;
    --month)           MONTH="${2:?--month needs a value}"; shift 2 ;;
    --expect-records)  EXPECT_RECORDS="${2:?--expect-records needs a value}"; shift 2 ;;
    --export-env)      EXPORT_ENV=1; shift ;;
    -h|--help)         usage 0 ;;
    *)                 die "unknown argument: $1 (try --help)" ;;
  esac
done

require_command "${TF}"

DATA_BUCKET="$(tf_output "${INFRA_DIR}" data_bucket_name)"
RESULTS_BUCKET="$(tf_output "${INFRA_DIR}" results_bucket_name)"
DATASET_PREFIX="$(tf_output "${INFRA_DIR}" dataset_prefix)"
GLUE_DATABASE="$(tf_output "${INFRA_DIR}" glue_database_name)"
GLUE_TABLE="$(tf_output "${INFRA_DIR}" glue_table_name)"
WORKGROUP="$(tf_output "${INFRA_DIR}" athena_workgroup_name)"
FUNCTION_NAME="$(tf_output "${INFRA_DIR}" lambda_function_name)"

[[ -n "${DATA_BUCKET}" ]] || die "no Terraform outputs found. Deploy first: make deploy"
REGION="$(resolve_region)"

# ---------------------------------------------------------------------------
# --export-env: emit the environment the integration suite and the CLI need
# ---------------------------------------------------------------------------
if (( EXPORT_ENV )); then
  cat <<ENV
export ASSET_COST_DATA_BUCKET='${DATA_BUCKET}'
export ASSET_COST_RESULTS_BUCKET='${RESULTS_BUCKET}'
export ASSET_COST_DATASET_PREFIX='${DATASET_PREFIX}'
export ASSET_COST_GLUE_DATABASE='${GLUE_DATABASE}'
export ASSET_COST_GLUE_TABLE='${GLUE_TABLE}'
export ASSET_COST_ATHENA_WORKGROUP='${WORKGROUP}'
export ASSET_COST_AWS_REGION='${REGION}'
export ASSET_COST_LAMBDA_FUNCTION_NAME='${FUNCTION_NAME}'
export ASSET_COST_TEST_YEAR='${YEAR}'
export ASSET_COST_TEST_MONTH='${MONTH}'
export ASSET_COST_TEST_RECORD_COUNT='${EXPECT_RECORDS}'
ENV
  exit 0
fi

require_aws_credentials

MONTH_PADDED="$(printf '%02d' "$((10#${MONTH}))")"
PARTITION="${DATASET_PREFIX}/year=${YEAR}/month=${MONTH_PADDED}"
OBJECT_KEY="${PARTITION}/asset_costs.parquet"

FAILURES=0
check_failed() { warn "FAIL: $*"; FAILURES=$(( FAILURES + 1 )); }

log "verifying ${GLUE_DATABASE}.${GLUE_TABLE} for ${YEAR}-${MONTH_PADDED}"
echo

# ---------------------------------------------------------------------------
# 1. S3
# ---------------------------------------------------------------------------
log "1/6 S3 object"
if "${AWS}" s3api head-object --region "${REGION}" \
     --bucket "${DATA_BUCKET}" --key "${OBJECT_KEY}" >/dev/null 2>&1; then
  SIZE="$("${AWS}" s3api head-object --region "${REGION}" \
    --bucket "${DATA_BUCKET}" --key "${OBJECT_KEY}" \
    --query ContentLength --output text)"
  ok "s3://${DATA_BUCKET}/${OBJECT_KEY} (${SIZE} bytes)"
else
  check_failed "s3://${DATA_BUCKET}/${OBJECT_KEY} not found"
fi

OBJECT_COUNT="$("${AWS}" s3api list-objects-v2 --region "${REGION}" \
  --bucket "${DATA_BUCKET}" --prefix "${PARTITION}/" \
  --query 'length(Contents)' --output text 2>/dev/null || echo 0)"
[[ "${OBJECT_COUNT}" == "None" ]] && OBJECT_COUNT=0
if [[ "${OBJECT_COUNT}" == "1" ]]; then
  ok "the partition holds exactly one object"
else
  check_failed "the partition holds ${OBJECT_COUNT} objects, expected 1"
fi

# ---------------------------------------------------------------------------
# 2. Glue schema
# ---------------------------------------------------------------------------
log "2/6 Glue catalog schema"
TABLE_JSON="$("${AWS}" glue get-table --region "${REGION}" \
  --database-name "${GLUE_DATABASE}" --name "${GLUE_TABLE}" 2>/dev/null || true)"

if [[ -z "${TABLE_JSON}" ]]; then
  check_failed "Glue table ${GLUE_DATABASE}.${GLUE_TABLE} not found"
else
  PHYSICAL="$("${AWS}" glue get-table --region "${REGION}" \
    --database-name "${GLUE_DATABASE}" --name "${GLUE_TABLE}" \
    --query 'length(Table.StorageDescriptor.Columns)' --output text)"
  PARTITION_KEYS="$("${AWS}" glue get-table --region "${REGION}" \
    --database-name "${GLUE_DATABASE}" --name "${GLUE_TABLE}" \
    --query 'length(Table.PartitionKeys)' --output text)"

  if [[ "${PHYSICAL}" == "26" ]]; then
    ok "26 physical columns"
  else
    check_failed "${PHYSICAL} physical columns, expected 26"
  fi

  if [[ "${PARTITION_KEYS}" == "2" ]]; then
    ok "2 partition keys (year, month)"
  else
    check_failed "${PARTITION_KEYS} partition keys, expected 2"
  fi

  if [[ $(( PHYSICAL + PARTITION_KEYS )) -eq 28 ]]; then
    ok "Athena exposes 28 columns"
  else
    check_failed "Athena exposes $(( PHYSICAL + PARTITION_KEYS )) columns, expected 28"
  fi

  PROJECTION="$("${AWS}" glue get-table --region "${REGION}" \
    --database-name "${GLUE_DATABASE}" --name "${GLUE_TABLE}" \
    --query 'Table.Parameters."projection.enabled"' --output text)"
  if [[ "${PROJECTION}" == "true" ]]; then
    ok "partition projection is enabled"
  else
    check_failed "partition projection is '${PROJECTION}', expected 'true'"
  fi
fi

# ---------------------------------------------------------------------------
# 3. No registered partitions
# ---------------------------------------------------------------------------
log "3/6 catalog partition metadata"
REGISTERED="$("${AWS}" glue get-partitions --region "${REGION}" \
  --database-name "${GLUE_DATABASE}" --table-name "${GLUE_TABLE}" \
  --query 'length(Partitions)' --output text 2>/dev/null || echo 0)"
[[ "${REGISTERED}" == "None" ]] && REGISTERED=0
if [[ "${REGISTERED}" == "0" ]]; then
  ok "no partitions registered: projection resolves them (no crawler, no MSCK REPAIR)"
else
  check_failed "${REGISTERED} partitions are registered; projection should need none"
fi

# ---------------------------------------------------------------------------
# Athena helper
# ---------------------------------------------------------------------------
run_athena() {
  # run_athena <sql>; echoes "<first-cell>|<bytes-scanned>" or returns 1.
  local sql="$1" execution_id state bytes value
  execution_id="$("${AWS}" athena start-query-execution \
    --region "${REGION}" \
    --query-string "${sql}" \
    --work-group "${WORKGROUP}" \
    --query-execution-context "Database=${GLUE_DATABASE}" \
    --query QueryExecutionId --output text)" || return 1

  for _ in $(seq 1 120); do
    state="$("${AWS}" athena get-query-execution --region "${REGION}" \
      --query-execution-id "${execution_id}" \
      --query 'QueryExecution.Status.State' --output text)"
    [[ "${state}" == "SUCCEEDED" || "${state}" == "FAILED" || "${state}" == "CANCELLED" ]] && break
    sleep 2
  done

  if [[ "${state}" != "SUCCEEDED" ]]; then
    warn "query ${execution_id} finished in state ${state}: $("${AWS}" athena get-query-execution \
      --region "${REGION}" --query-execution-id "${execution_id}" \
      --query 'QueryExecution.Status.StateChangeReason' --output text)"
    return 1
  fi

  bytes="$("${AWS}" athena get-query-execution --region "${REGION}" \
    --query-execution-id "${execution_id}" \
    --query 'QueryExecution.Statistics.DataScannedInBytes' --output text)"
  value="$("${AWS}" athena get-query-results --region "${REGION}" \
    --query-execution-id "${execution_id}" \
    --query 'ResultSet.Rows[1].Data[0].VarCharValue' --output text)"
  printf '%s|%s' "${value}" "${bytes}"
}

# ---------------------------------------------------------------------------
# 4. Record count
# ---------------------------------------------------------------------------
log "4/6 Athena record count"
MONTH_RESULT="$(run_athena "SELECT COUNT(*) FROM ${GLUE_DATABASE}.${GLUE_TABLE} WHERE year = '${YEAR}' AND month = '${MONTH_PADDED}'" || true)"
if [[ -z "${MONTH_RESULT}" ]]; then
  check_failed "the monthly count query did not succeed"
  MONTH_BYTES=0
else
  MONTH_COUNT="${MONTH_RESULT%%|*}"
  MONTH_BYTES="${MONTH_RESULT##*|}"
  if [[ "${MONTH_COUNT}" == "${EXPECT_RECORDS}" ]]; then
    ok "${MONTH_COUNT} records in ${YEAR}-${MONTH_PADDED} (scanned ${MONTH_BYTES} bytes)"
  else
    check_failed "${MONTH_COUNT} records in ${YEAR}-${MONTH_PADDED}, expected ${EXPECT_RECORDS}"
  fi
fi

# ---------------------------------------------------------------------------
# 5. Populated partitions for the year
# ---------------------------------------------------------------------------
log "5/6 populated partitions"
YEAR_RESULT="$(run_athena "SELECT COUNT(DISTINCT month) FROM ${GLUE_DATABASE}.${GLUE_TABLE} WHERE year = '${YEAR}'" || true)"
if [[ -z "${YEAR_RESULT}" ]]; then
  check_failed "the partition count query did not succeed"
  YEAR_BYTES=0
else
  MONTHS_POPULATED="${YEAR_RESULT%%|*}"
  YEAR_BYTES="${YEAR_RESULT##*|}"
  ok "${MONTHS_POPULATED} populated month(s) in ${YEAR} (scanned ${YEAR_BYTES} bytes)"
  if [[ "${MONTHS_POPULATED}" == "12" ]]; then
    TOTAL_RESULT="$(run_athena "SELECT COUNT(*) FROM ${GLUE_DATABASE}.${GLUE_TABLE} WHERE year = '${YEAR}'" || true)"
    TOTAL_COUNT="${TOTAL_RESULT%%|*}"
    EXPECTED_TOTAL=$(( 12 * EXPECT_RECORDS ))
    if [[ "${TOTAL_COUNT}" == "${EXPECTED_TOTAL}" ]]; then
      ok "${TOTAL_COUNT} records across 12 partitions"
    else
      check_failed "${TOTAL_COUNT} records across 12 partitions, expected ${EXPECTED_TOTAL}"
    fi
  else
    warn "run 'make seed' to populate all 12 months"
  fi
fi

# ---------------------------------------------------------------------------
# 6. Partition pruning
# ---------------------------------------------------------------------------
log "6/6 partition pruning"
if (( MONTH_BYTES > 0 && YEAR_BYTES > MONTH_BYTES )); then
  ok "one month scanned ${MONTH_BYTES} bytes vs ${YEAR_BYTES} for the year: pruning is active"
elif (( MONTH_BYTES > 0 && YEAR_BYTES == MONTH_BYTES )); then
  warn "both queries scanned ${MONTH_BYTES} bytes; only one month appears to be populated"
else
  check_failed "could not demonstrate partition pruning from the query statistics"
fi

# ---------------------------------------------------------------------------
echo
if (( FAILURES == 0 )); then
  ok "all verification checks passed"
  exit 0
fi
die "${FAILURES} verification check(s) failed"
