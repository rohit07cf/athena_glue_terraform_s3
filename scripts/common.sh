#!/usr/bin/env bash
# Shared helpers for the deployment scripts. Sourced, not executed.

set -euo pipefail

# These are consumed by the scripts that source this file, not by it.
# shellcheck disable=SC2034
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC2034
INFRA_DIR="${REPO_ROOT}/infra"
# shellcheck disable=SC2034
BOOTSTRAP_DIR="${INFRA_DIR}/bootstrap"

: "${TF:=terraform}"
: "${AWS:=aws}"
: "${DOCKER:=docker}"

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
if [[ -t 1 ]]; then
  _C_RESET=$'\033[0m'; _C_BLUE=$'\033[34m'; _C_GREEN=$'\033[32m'
  _C_YELLOW=$'\033[33m'; _C_RED=$'\033[31m'
else
  _C_RESET=''; _C_BLUE=''; _C_GREEN=''; _C_YELLOW=''; _C_RED=''
fi

log()  { printf '%s==>%s %s\n' "${_C_BLUE}"   "${_C_RESET}" "$*"; }
ok()   { printf '%s  ok%s %s\n' "${_C_GREEN}"  "${_C_RESET}" "$*"; }
warn() { printf '%swarn%s %s\n' "${_C_YELLOW}" "${_C_RESET}" "$*" >&2; }
die()  { printf '%serror%s %s\n' "${_C_RED}"   "${_C_RESET}" "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# Preconditions
# ---------------------------------------------------------------------------
require_command() {
  command -v "$1" >/dev/null 2>&1 || die "required command not found on PATH: $1"
}

require_aws_credentials() {
  # Relies on the standard AWS credential provider chain: environment
  # variables, shared config/credentials, SSO, instance or container role.
  require_command "${AWS}"
  "${AWS}" sts get-caller-identity >/dev/null 2>&1 \
    || die "no usable AWS credentials. Configure the AWS credential provider chain (aws configure, AWS_PROFILE, SSO, or an instance role) and retry."
}

aws_account_id() {
  "${AWS}" sts get-caller-identity --query Account --output text
}

# ---------------------------------------------------------------------------
# Terraform
# ---------------------------------------------------------------------------
tf_output() {
  # tf_output <dir> <name>; empty string if the output is absent.
  "${TF}" -chdir="$1" output -raw "$2" 2>/dev/null || true
}

tfvars_region() {
  # Read aws_region from infra/terraform.tfvars so every script agrees on it
  # without the caller having to pass it twice.
  local tfvars="${INFRA_DIR}/terraform.tfvars"
  if [[ -f "${tfvars}" ]]; then
    sed -n 's/^[[:space:]]*aws_region[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "${tfvars}" | head -1
  fi
}

resolve_region() {
  local region="${AWS_REGION:-}"
  [[ -n "${region}" ]] || region="$(tfvars_region)"
  [[ -n "${region}" ]] || region="${AWS_DEFAULT_REGION:-}"
  [[ -n "${region}" ]] || region="$("${AWS}" configure get region 2>/dev/null || true)"
  [[ -n "${region}" ]] || die "cannot determine the AWS region. Set aws_region in infra/terraform.tfvars or export AWS_REGION."
  printf '%s' "${region}"
}

project_name() {
  local tfvars="${INFRA_DIR}/terraform.tfvars" value=''
  if [[ -f "${tfvars}" ]]; then
    value="$(sed -n 's/^[[:space:]]*project_name[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "${tfvars}" | head -1)"
  fi
  printf '%s' "${value:-asset-cost-analytics}"
}

environment_name() {
  local tfvars="${INFRA_DIR}/terraform.tfvars" value=''
  if [[ -f "${tfvars}" ]]; then
    value="$(sed -n 's/^[[:space:]]*environment[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "${tfvars}" | head -1)"
  fi
  printf '%s' "${value:-dev}"
}

ecr_repository_name() {
  printf '%s-%s-ingest' "$(project_name)" "$(environment_name)"
}

require_tfvars() {
  [[ -f "${INFRA_DIR}/terraform.tfvars" ]] \
    || die "infra/terraform.tfvars not found. Copy infra/terraform.tfvars.example and edit it."
}

confirm() {
  # confirm <prompt> <expected-word>; aborts unless the user types the word.
  local prompt="$1" expected="$2" answer=''
  if [[ "${ASSET_COST_ASSUME_YES:-}" == "1" ]]; then
    warn "ASSET_COST_ASSUME_YES=1: proceeding without confirmation"
    return 0
  fi
  printf '%s\n' "${prompt}"
  printf 'Type %s to continue: ' "${expected}"
  read -r answer || true
  [[ "${answer}" == "${expected}" ]] || die "aborted (got '${answer}', expected '${expected}')"
}
