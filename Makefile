#
# Asset Cost Analytics Data Lake
#
# Local targets (install, lint, format, test, validate) never touch AWS.
# Deployment targets (plan, deploy, seed, verify, destroy) do.
#
# Run `make help` for the full list.
#

SHELL := /usr/bin/env bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

PYTHON        ?= python3
VENV          ?= .venv
VENV_BIN      := $(VENV)/bin
PY            := $(VENV_BIN)/python
# Invoked as a module so the target also works in a virtualenv created without
# pip (for example by `uv venv`).
PIP           := $(PY) -m pip
PYTEST        := $(VENV_BIN)/pytest
RUFF          := $(VENV_BIN)/ruff
TF            ?= terraform
DOCKER        ?= docker

INFRA_DIR     := infra
BOOTSTRAP_DIR := $(INFRA_DIR)/bootstrap

# Reporting period used by the seed/verify/invoke targets.
YEAR          ?= $(shell date -u +%Y)
MONTH         ?= $(shell date -u +%m)
RECORD_COUNT  ?= 1000
SEED          ?= 42

.PHONY: help install lint format test test-cov validate plan deploy deploy-bootstrap \
        deploy-image deploy-infra invoke seed verify integration-test destroy clean \
        lock generate docker-build fmt-check

## help: list the available targets
help:
	@echo "Asset Cost Analytics Data Lake"
	@echo
	@echo "Local (no AWS access required):"
	@grep -E '^## (install|lint|format|fmt-check|test|test-cov|validate|lock|generate|docker-build|clean):' $(MAKEFILE_LIST) \
		| sed 's/## /  make /' | sort
	@echo
	@echo "Deployment (requires AWS credentials and incurs charges):"
	@grep -E '^## (plan|deploy|deploy-bootstrap|deploy-image|deploy-infra|invoke|seed|verify|integration-test|destroy):' $(MAKEFILE_LIST) \
		| sed 's/## /  make /' | sort
	@echo
	@echo "Variables: YEAR=$(YEAR) MONTH=$(MONTH) RECORD_COUNT=$(RECORD_COUNT) SEED=$(SEED)"

# ---------------------------------------------------------------------------
# Local development
# ---------------------------------------------------------------------------
$(VENV_BIN)/activate:
	$(PYTHON) -m venv $(VENV)

## install: create the virtualenv and install the package with dev extras
install: $(VENV_BIN)/activate
	@$(PY) -m pip --version >/dev/null 2>&1 || $(PY) -m ensurepip --upgrade
	$(PIP) install --quiet --upgrade pip
	$(PIP) install --quiet -e ".[dev]"
	@echo "installed. Activate with: source $(VENV_BIN)/activate"

## lint: run ruff checks and the Terraform format check
lint: install fmt-check
	$(RUFF) check src tests
	$(RUFF) format --check src tests

## format: apply ruff and terraform formatting in place
format: install
	$(RUFF) check --fix src tests
	$(RUFF) format src tests
	$(TF) fmt -recursive $(INFRA_DIR)

## fmt-check: verify Terraform formatting without changing files
fmt-check:
	$(TF) fmt -check -recursive $(INFRA_DIR)

## test: run the unit test suite (AWS is mocked; nothing is created)
test: install
	$(PYTEST) tests/unit -q

## test-cov: run the unit tests with a coverage report
test-cov: install
	$(PYTEST) tests/unit --cov=asset_cost --cov-report=term-missing --cov-report=html

## validate: initialise and validate both Terraform stacks
validate: fmt-check
	$(TF) -chdir=$(BOOTSTRAP_DIR) init -backend=false -input=false
	$(TF) -chdir=$(BOOTSTRAP_DIR) validate
	$(TF) -chdir=$(INFRA_DIR) init -backend=false -input=false
	$(TF) -chdir=$(INFRA_DIR) validate

## lock: recompile the hash-pinned requirements.txt used by the image
lock:
	uv pip compile requirements.in --generate-hashes \
		--python-version 3.12 --python-platform x86_64-manylinux2014 \
		--output-file requirements.txt

## generate: write one month of Parquet to ./out for local inspection
generate: install
	$(VENV_BIN)/asset-cost ingest --year $(YEAR) --month $(MONTH) \
		--record-count $(RECORD_COUNT) --random-seed $(SEED) \
		--output out/year=$(YEAR)/month=$(MONTH)/asset_costs.parquet
	$(VENV_BIN)/asset-cost describe --parquet out/year=$(YEAR)/month=$(MONTH)/asset_costs.parquet

## docker-build: build the Lambda container image locally
docker-build:
	$(DOCKER) build --platform linux/amd64 --provenance=false -t asset-cost-analytics:local .

## clean: remove local build, cache and generated artefacts
clean:
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov dist build out
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type d -name '*.egg-info' -prune -exec rm -rf {} +
	@echo "cleaned (the virtualenv and Terraform state were left in place)"

# ---------------------------------------------------------------------------
# Deployment
# ---------------------------------------------------------------------------
## plan: show the Terraform plan for both stacks without applying
plan:
	./scripts/deploy.sh --plan-only

## deploy: full deployment (ECR bootstrap, image build and push, infrastructure)
deploy:
	./scripts/deploy.sh --stage all

## deploy-bootstrap: stage 1 only, create the ECR repository
deploy-bootstrap:
	./scripts/deploy.sh --stage bootstrap

## deploy-image: stages 2-3 only, build and push the container image
deploy-image:
	./scripts/deploy.sh --stage image

## deploy-infra: stages 4-5 only, deploy the infrastructure and Lambda
deploy-infra:
	./scripts/deploy.sh --stage infra

## invoke: invoke the Lambda for one month (YEAR=, MONTH=)
invoke:
	./scripts/invoke.sh --year $(YEAR) --month $(MONTH) \
		--record-count $(RECORD_COUNT) --seed $(SEED)

## seed: populate twelve monthly partitions for YEAR
seed:
	./scripts/seed_data.sh --year $(YEAR) --record-count $(RECORD_COUNT) --seed $(SEED)

## verify: check the deployment against the acceptance criteria
verify:
	./scripts/verify.sh --year $(YEAR) --month $(MONTH) --expect-records $(RECORD_COUNT)

## integration-test: run the live AWS test suite against the deployment
integration-test: install
	set -a; eval "$$(./scripts/verify.sh --export-env --year $(YEAR) --month $(MONTH) \
		--expect-records $(RECORD_COUNT))"; set +a; \
	ASSET_COST_RUN_INTEGRATION=1 $(PYTEST) tests/integration -v

## destroy: tear down all infrastructure (requires typed confirmation)
destroy:
	./scripts/destroy.sh
