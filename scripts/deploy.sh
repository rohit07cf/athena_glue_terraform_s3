#!/usr/bin/env bash
#
# End-to-end deployment.
#
# Resolves the ECR bootstrap dependency by running the stages in the only order
# that can work:
#
#   1. apply infra/bootstrap        -> the ECR repository exists
#   2. docker build                 -> the image exists locally
#   3. docker push                  -> the image exists in ECR
#   4. resolve the image digest     -> an immutable reference
#   5. apply infra                  -> Lambda, S3, Glue, Athena, IAM, CloudWatch
#
# Stages 1 and 5 are separate Terraform states precisely so that stage 5 can
# reference an image that stage 1 could not possibly have known about.
#
# Usage:
#   scripts/deploy.sh [--stage all|bootstrap|image|infra] [--tag TAG] [--plan-only]

set -euo pipefail
# shellcheck source=scripts/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

STAGE="all"
IMAGE_TAG=""
PLAN_ONLY=0

usage() {
  sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --stage)     STAGE="${2:?--stage needs a value}"; shift 2 ;;
    --tag)       IMAGE_TAG="${2:?--tag needs a value}"; shift 2 ;;
    --plan-only) PLAN_ONLY=1; shift ;;
    -h|--help)   usage 0 ;;
    *)           die "unknown argument: $1 (try --help)" ;;
  esac
done

case "${STAGE}" in
  all|bootstrap|image|infra) ;;
  *) die "--stage must be one of: all, bootstrap, image, infra" ;;
esac

require_command "${TF}"
require_aws_credentials
require_tfvars

REGION="$(resolve_region)"
ACCOUNT_ID="$(aws_account_id)"
REPO_NAME="$(ecr_repository_name)"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"
REPO_URL="${REGISTRY}/${REPO_NAME}"
: "${IMAGE_TAG:=$(git -C "${REPO_ROOT}" rev-parse --short HEAD 2>/dev/null || date -u +%Y%m%d%H%M%S)}"

log "region=${REGION} account=${ACCOUNT_ID} repository=${REPO_NAME} tag=${IMAGE_TAG}"

# ---------------------------------------------------------------------------
# Stage 1: ECR bootstrap
# ---------------------------------------------------------------------------
stage_bootstrap() {
  log "stage 1/5: provisioning the ECR bootstrap stack"
  "${TF}" -chdir="${BOOTSTRAP_DIR}" init -input=false
  "${TF}" -chdir="${BOOTSTRAP_DIR}" validate

  local args=(-input=false -var "aws_region=${REGION}"
              -var "project_name=$(project_name)" -var "environment=$(environment_name)")

  if (( PLAN_ONLY )); then
    "${TF}" -chdir="${BOOTSTRAP_DIR}" plan "${args[@]}"
    return 0
  fi

  "${TF}" -chdir="${BOOTSTRAP_DIR}" apply -auto-approve "${args[@]}"
  ok "ECR repository: $(tf_output "${BOOTSTRAP_DIR}" ecr_repository_url)"
}

# ---------------------------------------------------------------------------
# Stages 2-3: build and push the container image
# ---------------------------------------------------------------------------
stage_image() {
  require_command "${DOCKER}"

  log "stage 2/5: building the Lambda container image"
  # --provenance=false keeps the pushed artifact a plain image manifest; Lambda
  # cannot deploy from an OCI image index with attestations attached.
  "${DOCKER}" build \
    --platform linux/amd64 \
    --provenance=false \
    -t "${REPO_URL}:${IMAGE_TAG}" \
    -t "${REPO_URL}:latest" \
    "${REPO_ROOT}"
  ok "built ${REPO_URL}:${IMAGE_TAG}"

  if (( PLAN_ONLY )); then
    warn "--plan-only: skipping the push"
    return 0
  fi

  log "stage 3/5: pushing to Amazon ECR"
  "${AWS}" ecr get-login-password --region "${REGION}" \
    | "${DOCKER}" login --username AWS --password-stdin "${REGISTRY}"
  "${DOCKER}" push "${REPO_URL}:${IMAGE_TAG}"
  "${DOCKER}" push "${REPO_URL}:latest"
  ok "pushed ${REPO_URL}:${IMAGE_TAG}"
}

# ---------------------------------------------------------------------------
# Stage 4: resolve an immutable digest
# ---------------------------------------------------------------------------
resolve_image_digest() {
  local digest
  digest="$("${AWS}" ecr describe-images \
    --region "${REGION}" \
    --repository-name "${REPO_NAME}" \
    --image-ids "imageTag=${IMAGE_TAG}" \
    --query 'imageDetails[0].imageDigest' \
    --output text 2>/dev/null || true)"

  [[ -n "${digest}" && "${digest}" != "None" ]] \
    || die "no image tagged '${IMAGE_TAG}' in ${REPO_NAME}. Run scripts/deploy.sh --stage image first."
  printf '%s@%s' "${REPO_URL}" "${digest}"
}

# ---------------------------------------------------------------------------
# Stage 5: the main infrastructure
# ---------------------------------------------------------------------------
stage_infra() {
  log "stage 4/5: resolving the immutable image reference"
  local image_uri
  image_uri="$(resolve_image_digest)"
  ok "image: ${image_uri}"

  log "stage 5/5: provisioning the application infrastructure"
  "${TF}" -chdir="${INFRA_DIR}" init -input=false
  "${TF}" -chdir="${INFRA_DIR}" validate

  if (( PLAN_ONLY )); then
    "${TF}" -chdir="${INFRA_DIR}" plan -input=false -var "lambda_image_uri=${image_uri}"
    return 0
  fi

  "${TF}" -chdir="${INFRA_DIR}" apply -auto-approve \
    -input=false -var "lambda_image_uri=${image_uri}"

  # A redeploy of a new digest onto an existing function is applied by
  # Terraform, but the function reports READY asynchronously.
  local function_name
  function_name="$(tf_output "${INFRA_DIR}" lambda_function_name)"
  if [[ -n "${function_name}" ]]; then
    log "waiting for the function to become active"
    "${AWS}" lambda wait function-updated-v2 \
      --region "${REGION}" --function-name "${function_name}"
  fi

  echo
  ok "deployment complete"
  "${TF}" -chdir="${INFRA_DIR}" output
}

case "${STAGE}" in
  bootstrap) stage_bootstrap ;;
  image)     stage_image ;;
  infra)     stage_infra ;;
  all)       stage_bootstrap; stage_image; stage_infra ;;
esac
