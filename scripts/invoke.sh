#!/usr/bin/env bash
#
# Invoke the ingestion Lambda for one reporting month.
#
# Usage:
#   scripts/invoke.sh --year 2026 --month 12 [--record-count 1000] [--seed 42] [--dry-run]

set -euo pipefail
# shellcheck source=scripts/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

YEAR=""
MONTH=""
RECORD_COUNT=1000
SEED=42
DRY_RUN=false

usage() {
  sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --year)         YEAR="${2:?--year needs a value}"; shift 2 ;;
    --month)        MONTH="${2:?--month needs a value}"; shift 2 ;;
    --record-count) RECORD_COUNT="${2:?--record-count needs a value}"; shift 2 ;;
    --seed)         SEED="${2:?--seed needs a value}"; shift 2 ;;
    --dry-run)      DRY_RUN=true; shift ;;
    -h|--help)      usage 0 ;;
    *)              die "unknown argument: $1 (try --help)" ;;
  esac
done

[[ -n "${YEAR}" && -n "${MONTH}" ]] || usage 1
[[ "${YEAR}"  =~ ^[0-9]{4}$ ]] || die "--year must be four digits, got '${YEAR}'"
[[ "${MONTH}" =~ ^[0-9]{1,2}$ ]] && (( MONTH >= 1 && MONTH <= 12 )) \
  || die "--month must be between 1 and 12, got '${MONTH}'"

require_aws_credentials
require_command "${TF}"

REGION="$(resolve_region)"
FUNCTION_NAME="$(tf_output "${INFRA_DIR}" lambda_function_name)"
[[ -n "${FUNCTION_NAME}" ]] \
  || die "no lambda_function_name output. Deploy first: make deploy"

PAYLOAD="$(printf '{"year":%d,"month":%d,"record_count":%d,"random_seed":%d,"dry_run":%s}' \
  "${YEAR}" "${MONTH}" "${RECORD_COUNT}" "${SEED}" "${DRY_RUN}")"

log "invoking ${FUNCTION_NAME} for ${YEAR}-$(printf '%02d' "${MONTH}")"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT
RESPONSE_FILE="${WORK_DIR}/response.json"
LOG_FILE="${WORK_DIR}/log.b64"
ERR_FILE="${WORK_DIR}/stderr.txt"

# --cli-binary-format is required by AWS CLI v2 to accept a plain JSON payload.
# --log-type Tail returns the last 4 KB of the invocation log, base64 encoded.
set +e
"${AWS}" lambda invoke \
  --region "${REGION}" \
  --function-name "${FUNCTION_NAME}" \
  --invocation-type RequestResponse \
  --cli-binary-format raw-in-base64-out \
  --payload "${PAYLOAD}" \
  --log-type Tail \
  --query 'LogResult' \
  --output text \
  "${RESPONSE_FILE}" > "${LOG_FILE}" 2> "${ERR_FILE}"
INVOKE_STATUS=$?
set -e

if (( INVOKE_STATUS != 0 )); then
  cat "${ERR_FILE}" >&2
  die "lambda invoke failed"
fi

if [[ -s "${LOG_FILE}" ]] && command -v base64 >/dev/null 2>&1; then
  echo "--- CloudWatch tail ---"
  # GNU coreutils uses --decode; BSD/macOS uses -D.
  base64 --decode < "${LOG_FILE}" 2>/dev/null \
    || base64 -D < "${LOG_FILE}" 2>/dev/null \
    || true
  echo "-----------------------"
fi

if command -v jq >/dev/null 2>&1; then
  jq . < "${RESPONSE_FILE}"
  STATUS="$(jq -r '.status // "UNKNOWN"' < "${RESPONSE_FILE}")"
else
  cat "${RESPONSE_FILE}"; echo
  STATUS="$(grep -o '"status"[[:space:]]*:[[:space:]]*"[^"]*"' "${RESPONSE_FILE}" \
    | head -1 | sed 's/.*"\([A-Z]*\)"$/\1/')"
fi

[[ "${STATUS}" == "SUCCEEDED" ]] || die "ingestion reported status '${STATUS}'"
ok "ingested ${YEAR}-$(printf '%02d' "${MONTH}")"
