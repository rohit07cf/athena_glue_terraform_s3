#!/usr/bin/env bash
#
# Populate a full reporting year by invoking the Lambda once per month.
#
# Invocations are serialised on purpose: the function is deployed with reserved
# concurrency 1, and two concurrent runs for the same month would race on the
# same S3 key.
#
# Usage:
#   scripts/seed_data.sh [--year 2026] [--start-month 1] [--end-month 12]
#                        [--record-count 1000] [--seed 42]

set -euo pipefail
# shellcheck source=scripts/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

YEAR="$(date -u +%Y)"
START_MONTH=1
END_MONTH=12
RECORD_COUNT=1000
SEED=42

usage() {
  sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --year)         YEAR="${2:?--year needs a value}"; shift 2 ;;
    --start-month)  START_MONTH="${2:?--start-month needs a value}"; shift 2 ;;
    --end-month)    END_MONTH="${2:?--end-month needs a value}"; shift 2 ;;
    --record-count) RECORD_COUNT="${2:?--record-count needs a value}"; shift 2 ;;
    --seed)         SEED="${2:?--seed needs a value}"; shift 2 ;;
    -h|--help)      usage 0 ;;
    *)              die "unknown argument: $1 (try --help)" ;;
  esac
done

(( START_MONTH >= 1 && START_MONTH <= END_MONTH && END_MONTH <= 12 )) \
  || die "invalid month range ${START_MONTH}-${END_MONTH}: expected 1 <= start <= end <= 12"

MONTH_COUNT=$(( END_MONTH - START_MONTH + 1 ))
log "seeding ${MONTH_COUNT} month(s) of ${YEAR} with ${RECORD_COUNT} records each"

FAILED=()
for (( month = START_MONTH; month <= END_MONTH; month++ )); do
  if "${REPO_ROOT}/scripts/invoke.sh" \
       --year "${YEAR}" --month "${month}" \
       --record-count "${RECORD_COUNT}" --seed "${SEED}" >/dev/null; then
    ok "$(printf '%s-%02d' "${YEAR}" "${month}")"
  else
    warn "$(printf '%s-%02d failed' "${YEAR}" "${month}")"
    FAILED+=( "${month}" )
  fi
done

if (( ${#FAILED[@]} > 0 )); then
  die "failed months: ${FAILED[*]}"
fi

echo
ok "seeded ${MONTH_COUNT} month(s), $(( MONTH_COUNT * RECORD_COUNT )) records in total"
log "verify with: scripts/verify.sh --year ${YEAR} --month ${END_MONTH}"
