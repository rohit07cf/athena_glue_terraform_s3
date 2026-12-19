# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# AWS Lambda container image for the asset cost ingestion function.
#
# Built in two stages so that build tooling (pip, wheels, caches) never reaches
# the published image. The runtime stage is the official AWS base image, which
# already contains the Lambda Runtime Interface Client and Emulator.
# ---------------------------------------------------------------------------

ARG PYTHON_VERSION=3.12
ARG BASE_IMAGE=public.ecr.aws/lambda/python:${PYTHON_VERSION}

# ---------------------------------------------------------------------------
# Stage 1: resolve and install dependencies
# ---------------------------------------------------------------------------
FROM ${BASE_IMAGE} AS builder

# Pinned, hash-free but fully constrained dependency set. Keeping the install in
# its own layer means a source-only change does not re-download PyArrow.
COPY requirements.txt /tmp/requirements.txt

# --require-hashes makes the build reproducible: every wheel must match a hash
# recorded in requirements.txt. --no-deps is safe because requirements.txt is a
# fully resolved closure (see `make lock`). The base image's own pip is used
# as-is; reproducibility comes from the pinned hashes, not from pip's version.
RUN python -m pip install --no-cache-dir \
        --target /opt/python-deps \
        --require-hashes \
        --no-deps \
        -r /tmp/requirements.txt

# ---------------------------------------------------------------------------
# Stage 2: runtime
# ---------------------------------------------------------------------------
FROM ${BASE_IMAGE} AS runtime

# Dependencies first, then application code: the application layer is tiny and
# is the only one that changes on a normal redeploy.
COPY --from=builder /opt/python-deps ${LAMBDA_TASK_ROOT}

COPY src/asset_cost ${LAMBDA_TASK_ROOT}/asset_cost

# The canonical schema travels with the image so the running function and the
# Glue table are built from the same document.
COPY schemas/asset_cost_schema.json ${LAMBDA_TASK_ROOT}/asset_cost/resources/asset_cost_schema.json

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=${LAMBDA_TASK_ROOT}

# Fail the build rather than the first invocation if the package or its schema
# cannot be imported inside the image.
RUN python -c "\
from asset_cost.handler import lambda_handler; \
from asset_cost.schema import DatasetSchema; \
from asset_cost.config import AppConfig; \
s = DatasetSchema.from_path(AppConfig().schema_path); \
assert len(s.columns) == 26, s.columns; \
assert len(s.queryable_column_names) == 28; \
print('image self-check ok:', s.schema_version)"

CMD ["asset_cost.handler.lambda_handler"]
