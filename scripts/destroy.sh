#!/usr/bin/env bash
#
# Tear down every resource this project created.
#
# DESTRUCTIVE. Requires typing the confirmation word, twice, unless
# ASSET_COST_ASSUME_YES=1 is exported.
#
# Two things block a naive `terraform destroy` and are handled here:
#
#   * the data bucket is versioned, so every object version and delete marker
#     must be removed before the bucket itself can go;
#   * the ECR repository still holds images.
#
# Both are covered by force_destroy / force_delete in Terraform; the explicit
# sweeps below make teardown reliable even when those were set to false.
#
# Usage:
#   scripts/destroy.sh [--keep-ecr] [--keep-data]

set -euo pipefail
# shellcheck source=scripts/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

KEEP_ECR=0
KEEP_DATA=0

usage() {
  sed -n '2,21p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep-ecr)  KEEP_ECR=1; shift ;;
    --keep-data) KEEP_DATA=1; shift ;;
    -h|--help)   usage 0 ;;
    *)           die "unknown argument: $1 (try --help)" ;;
  esac
done

require_command "${TF}"
require_aws_credentials

REGION="$(resolve_region)"
DATA_BUCKET="$(tf_output "${INFRA_DIR}" data_bucket_name)"
RESULTS_BUCKET="$(tf_output "${INFRA_DIR}" results_bucket_name)"
REPO_NAME="$(ecr_repository_name)"

cat <<SUMMARY

This will permanently delete:

  - Lambda function, IAM roles and policies, CloudWatch log group
  - Glue database and table ($(tf_output "${INFRA_DIR}" qualified_table_name))
  - Athena workgroup and its saved queries
  - Athena results bucket and its contents: ${RESULTS_BUCKET:-<none>}
$( (( KEEP_DATA )) && echo "  - (keeping) dataset bucket: ${DATA_BUCKET:-<none>}" \
                   || echo "  - dataset bucket AND ALL PARQUET DATA: ${DATA_BUCKET:-<none>}" )
$( (( KEEP_ECR ))  && echo "  - (keeping) ECR repository: ${REPO_NAME}" \
                   || echo "  - ECR repository and all images: ${REPO_NAME}" )

SUMMARY

confirm "This cannot be undone." "destroy"

# ---------------------------------------------------------------------------
# Empty the versioned buckets
# ---------------------------------------------------------------------------
empty_versioned_bucket() {
  local bucket="$1"
  [[ -n "${bucket}" ]] || return 0
  "${AWS}" s3api head-bucket --bucket "${bucket}" --region "${REGION}" >/dev/null 2>&1 || return 0

  log "emptying s3://${bucket} (all object versions and delete markers)"
  # list-object-versions reports Versions and DeleteMarkers separately; both
  # must be removed before the bucket itself can be deleted.
  local versions markers batch
  while :; do
    versions="$("${AWS}" s3api list-object-versions \
      --region "${REGION}" --bucket "${bucket}" --max-keys 500 \
      --query 'Versions[].{Key: Key, VersionId: VersionId}' --output json 2>/dev/null || echo 'null')"
    markers="$("${AWS}" s3api list-object-versions \
      --region "${REGION}" --bucket "${bucket}" --max-keys 500 \
      --query 'DeleteMarkers[].{Key: Key, VersionId: VersionId}' --output json 2>/dev/null || echo 'null')"

    batch="$(python3 - "${versions}" "${markers}" <<'PY'
import json
import sys

items = []
for raw in sys.argv[1:3]:
    if raw and raw not in {"null", "None", ""}:
        parsed = json.loads(raw)
        if parsed:
            items.extend(parsed)
print(json.dumps({"Objects": items[:1000], "Quiet": True}) if items else "")
PY
)"
    [[ -n "${batch}" ]] || break
    "${AWS}" s3api delete-objects --region "${REGION}" \
      --bucket "${bucket}" --delete "${batch}" >/dev/null
  done
  ok "emptied s3://${bucket}"
}

require_command python3

if (( ! KEEP_DATA )); then
  empty_versioned_bucket "${DATA_BUCKET}"
fi
empty_versioned_bucket "${RESULTS_BUCKET}"

# ---------------------------------------------------------------------------
# Destroy the application stack
# ---------------------------------------------------------------------------
log "destroying the application infrastructure"
DESTROY_ARGS=(-auto-approve -input=false)
if (( KEEP_DATA )); then
  warn "--keep-data: removing the dataset bucket from Terraform state instead of deleting it"
  "${TF}" -chdir="${INFRA_DIR}" state rm module.s3.aws_s3_bucket.data >/dev/null 2>&1 || true
  "${TF}" -chdir="${INFRA_DIR}" state rm module.s3.aws_s3_bucket_policy.data >/dev/null 2>&1 || true
fi

# A placeholder digest satisfies the variable's validation; the Lambda is being
# deleted, so the value is never used to pull an image.
PLACEHOLDER_IMAGE="000000000000.dkr.ecr.${REGION}.amazonaws.com/placeholder@sha256:$(printf '0%.0s' {1..64})"
CURRENT_IMAGE="$(tf_output "${INFRA_DIR}" lambda_image_uri)"
[[ -n "${CURRENT_IMAGE}" ]] || CURRENT_IMAGE="${PLACEHOLDER_IMAGE}"

"${TF}" -chdir="${INFRA_DIR}" destroy "${DESTROY_ARGS[@]}" \
  -var "lambda_image_uri=${CURRENT_IMAGE}"
ok "application infrastructure destroyed"

# ---------------------------------------------------------------------------
# Destroy the bootstrap stack
# ---------------------------------------------------------------------------
if (( KEEP_ECR )); then
  warn "--keep-ecr: leaving the ECR repository in place"
else
  confirm "About to delete the ECR repository '${REPO_NAME}' and every image in it." "destroy"

  log "deleting container images"
  IMAGE_IDS="$("${AWS}" ecr list-images --region "${REGION}" \
    --repository-name "${REPO_NAME}" --query 'imageIds[*]' --output json 2>/dev/null || echo '[]')"
  if [[ "${IMAGE_IDS}" != "[]" && -n "${IMAGE_IDS}" ]]; then
    "${AWS}" ecr batch-delete-image --region "${REGION}" \
      --repository-name "${REPO_NAME}" --image-ids "${IMAGE_IDS}" >/dev/null || true
    ok "images deleted"
  fi

  log "destroying the ECR bootstrap stack"
  "${TF}" -chdir="${BOOTSTRAP_DIR}" destroy -auto-approve -input=false \
    -var "aws_region=${REGION}" \
    -var "project_name=$(project_name)" \
    -var "environment=$(environment_name)"
  ok "bootstrap stack destroyed"
fi

echo
ok "teardown complete"
cat <<'NOTES'

Remaining manual cleanup, if any:
  - Terraform state files (infra/terraform.tfstate*, infra/bootstrap/terraform.tfstate*)
    are local to this checkout and are not deleted by this script.
  - CloudWatch log groups outside /aws/lambda/<function> are not created by this
    project and are left alone.
  - If you passed --keep-data, the dataset bucket is no longer managed by
    Terraform; delete it manually when you no longer need the data.
NOTES
