# Root configuration.
#
# Order of operations (see scripts/deploy.sh):
#   1. infra/bootstrap  -> ECR repository
#   2. docker build/push -> container image
#   3. infra (this stack) -> S3, Glue, Athena, IAM, Lambda, CloudWatch
#
# The ECR repository is read through a data source, so this stack never tries to
# create it and never needs the bootstrap stack's state.

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

data "aws_ecr_repository" "lambda" {
  name = local.ecr_repository_name
}

locals {
  name_prefix = "${var.project_name}-${var.environment}"

  common_tags = merge(
    {
      Project     = var.project_name
      Environment = var.environment
      ManagedBy   = "terraform"
      Application = "asset-cost-analytics"
    },
    var.additional_tags,
  )

  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  # The provider is configured from var.aws_region, so this is the region every
  # resource lands in. Using the variable rather than the aws_region data source
  # also keeps the ARNs below free of a provider-version-specific attribute.
  region = var.aws_region

  ecr_repository_name = coalesce(var.ecr_repository_name, "${local.name_prefix}-ingest")

  # -------------------------------------------------------------------
  # Canonical schema: the single source of truth, shared with Python.
  # -------------------------------------------------------------------
  schema = jsondecode(file("${path.module}/${var.schema_file}"))

  dataset_prefix = trim(local.schema.dataset.prefix, "/")

  glue_database_name = coalesce(var.glue_database_name, local.schema.dataset.database)
  glue_table_name    = coalesce(var.glue_table_name, local.schema.dataset.table)

  glue_columns = [
    for column in local.schema.columns : {
      name    = column.name
      type    = column.type
      comment = try(column.comment, "")
    }
  ]

  glue_partition_keys = [
    for column in local.schema.partition_keys : {
      name    = column.name
      type    = column.type
      comment = try(column.comment, "")
    }
  ]

  # -------------------------------------------------------------------
  # Lambda naming. The log group ARN is derived from the function name
  # rather than from the log group resource: the IAM module needs it, and
  # the Lambda module needs the IAM role, so referencing the resource
  # would create a dependency cycle.
  # -------------------------------------------------------------------
  lambda_function_name  = "${local.name_prefix}-ingest"
  lambda_log_group_name = "/aws/lambda/${local.name_prefix}-ingest"
  lambda_log_group_arn  = "arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:${local.lambda_log_group_name}"

  glue_catalog_arn  = "arn:${local.partition}:glue:${local.region}:${local.account_id}:catalog"
  glue_database_arn = "arn:${local.partition}:glue:${local.region}:${local.account_id}:database/${local.glue_database_name}"
  glue_table_arn    = "arn:${local.partition}:glue:${local.region}:${local.account_id}:table/${local.glue_database_name}/${local.glue_table_name}"

  # -------------------------------------------------------------------
  # Saved Athena queries, read from the repository's SQL files so the
  # console and the CLI always run identical statements.
  # -------------------------------------------------------------------
  query_files = var.register_named_queries ? fileset("${path.module}/../queries", "*.sql") : toset([])

  named_queries = {
    for file_name in local.query_files :
    trimsuffix(file_name, ".sql") => {
      description = "queries/${file_name}"
      sql         = file("${path.module}/../queries/${file_name}")
    }
  }
}

# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
module "s3" {
  source = "./modules/s3"

  name_prefix    = local.name_prefix
  bucket_suffix  = local.account_id
  dataset_prefix = local.dataset_prefix
  force_destroy  = var.force_destroy_buckets

  data_bucket_noncurrent_version_expiration_days = var.data_bucket_noncurrent_version_expiration_days
  results_bucket_expiration_days                 = var.results_bucket_expiration_days

  tags = local.common_tags
}

# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------
module "glue" {
  source = "./modules/glue"

  database_name    = local.glue_database_name
  table_name       = local.glue_table_name
  dataset_location = module.s3.dataset_s3_uri

  columns        = local.glue_columns
  partition_keys = local.glue_partition_keys

  projection_year_start = var.projection_year_start
  projection_year_end   = var.projection_year_end

  schema_version = local.schema.schema_version
  classification = local.schema.dataset.classification
  compression    = local.schema.dataset.compression

  tags = local.common_tags
}

# ---------------------------------------------------------------------------
# Query engine
# ---------------------------------------------------------------------------
module "athena" {
  source = "./modules/athena"

  workgroup_name = "${local.name_prefix}-wg"
  results_s3_uri = module.s3.athena_results_s3_uri
  database_name  = module.glue.database_name

  engine_version                 = var.athena_engine_version
  bytes_scanned_cutoff_per_query = var.athena_bytes_scanned_cutoff_per_query
  named_queries                  = local.named_queries

  tags = local.common_tags
}

# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------
module "iam" {
  source = "./modules/iam"

  name_prefix    = local.name_prefix
  account_id     = local.account_id
  partition      = local.partition
  dataset_prefix = local.dataset_prefix

  data_bucket_arn    = module.s3.data_bucket_arn
  results_bucket_arn = module.s3.results_bucket_arn
  log_group_arn      = local.lambda_log_group_arn

  athena_workgroup_arn = module.athena.workgroup_arn
  glue_catalog_arn     = local.glue_catalog_arn
  glue_database_arn    = local.glue_database_arn
  glue_table_arn       = local.glue_table_arn

  create_query_role                 = var.create_athena_query_role
  query_role_trusted_principal_arns = var.query_role_trusted_principal_arns

  tags = local.common_tags
}

# ---------------------------------------------------------------------------
# Compute
# ---------------------------------------------------------------------------
module "lambda" {
  source = "./modules/lambda"

  function_name = local.lambda_function_name
  role_arn      = module.iam.lambda_role_arn
  image_uri     = var.lambda_image_uri

  memory_size                    = var.lambda_memory_size
  timeout                        = var.lambda_timeout
  architecture                   = var.lambda_architecture
  reserved_concurrent_executions = var.lambda_reserved_concurrency
  log_retention_days             = var.log_retention_days

  environment_variables = {
    ASSET_COST_DATA_BUCKET           = module.s3.data_bucket_name
    ASSET_COST_RESULTS_BUCKET        = module.s3.results_bucket_name
    ASSET_COST_DATASET_PREFIX        = local.dataset_prefix
    ASSET_COST_GLUE_DATABASE         = module.glue.database_name
    ASSET_COST_GLUE_TABLE            = module.glue.table_name
    ASSET_COST_ATHENA_WORKGROUP      = module.athena.workgroup_name
    ASSET_COST_ENVIRONMENT           = var.environment
    ASSET_COST_LOG_LEVEL             = var.log_level
    ASSET_COST_RECORD_COUNT          = tostring(var.default_record_count)
    ASSET_COST_RANDOM_SEED           = tostring(var.default_random_seed)
    ASSET_COST_CURRENCY              = var.currency
    ASSET_COST_PROJECTION_YEAR_START = tostring(var.projection_year_start)
    ASSET_COST_PROJECTION_YEAR_END   = tostring(var.projection_year_end)
  }

  tags = local.common_tags

  # The image must already exist in the repository the bootstrap stack created.
  depends_on = [data.aws_ecr_repository.lambda]
}

# ---------------------------------------------------------------------------
# Deployment-time assertions
# ---------------------------------------------------------------------------
check "schema_shape" {
  assert {
    condition     = length(local.glue_columns) == 26
    error_message = "The canonical schema must declare exactly 26 physical columns, found ${length(local.glue_columns)}."
  }

  assert {
    condition     = length(local.glue_columns) + length(local.glue_partition_keys) == 28
    error_message = "Athena must expose exactly 28 columns, found ${length(local.glue_columns) + length(local.glue_partition_keys)}."
  }
}

check "image_is_immutable" {
  assert {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.lambda_image_uri))
    error_message = "lambda_image_uri is a mutable tag. Prefer an @sha256 digest so a redeploy cannot silently change the running code; scripts/deploy.sh resolves it for you."
  }
}

check "projection_covers_configured_years" {
  assert {
    condition     = var.projection_year_end >= var.projection_year_start
    error_message = "projection_year_end must be greater than or equal to projection_year_start."
  }
}
