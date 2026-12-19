# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
output "data_bucket_name" {
  description = "Name of the Parquet dataset bucket."
  value       = module.s3.data_bucket_name
}

output "results_bucket_name" {
  description = "Name of the Athena query results bucket."
  value       = module.s3.results_bucket_name
}

output "dataset_s3_uri" {
  description = "S3 URI of the dataset root."
  value       = module.s3.dataset_s3_uri
}

output "dataset_prefix" {
  description = "Key prefix the Parquet dataset is written under."
  value       = local.dataset_prefix
}

output "athena_results_s3_uri" {
  description = "S3 URI Athena writes query results to."
  value       = module.s3.athena_results_s3_uri
}

# ---------------------------------------------------------------------------
# Catalog and query engine
# ---------------------------------------------------------------------------
output "glue_database_name" {
  description = "Glue Data Catalog database name."
  value       = module.glue.database_name
}

output "glue_table_name" {
  description = "Glue Data Catalog table name."
  value       = module.glue.table_name
}

output "qualified_table_name" {
  description = "Fully qualified table reference for Athena SQL."
  value       = module.glue.qualified_table_name
}

output "physical_column_count" {
  description = "Physical columns in each Parquet file."
  value       = module.glue.physical_column_count
}

output "queryable_column_count" {
  description = "Columns Athena exposes, including the two partition keys."
  value       = module.glue.queryable_column_count
}

output "partition_projection_template" {
  description = "Partition projection storage location template."
  value       = module.glue.storage_location_template
}

output "projection_year_range" {
  description = "Reporting years Athena partition projection materialises."
  value       = "${var.projection_year_start}-${var.projection_year_end}"
}

output "athena_workgroup_name" {
  description = "Name of the Athena workgroup."
  value       = module.athena.workgroup_name
}

# ---------------------------------------------------------------------------
# Compute and identity
# ---------------------------------------------------------------------------
output "lambda_function_name" {
  description = "Name of the ingestion Lambda function."
  value       = module.lambda.function_name
}

output "lambda_function_arn" {
  description = "ARN of the ingestion Lambda function."
  value       = module.lambda.function_arn
}

output "lambda_image_uri" {
  description = "Container image the Lambda is running."
  value       = module.lambda.image_uri
}

output "lambda_log_group_name" {
  description = "CloudWatch log group for the ingestion Lambda."
  value       = module.lambda.log_group_name
}

output "lambda_role_arn" {
  description = "ARN of the ingestion Lambda execution role."
  value       = module.iam.lambda_role_arn
}

output "athena_query_role_arn" {
  description = "ARN of the assumable Athena query role, if created."
  value       = module.iam.athena_query_role_arn
}

output "athena_query_policy_arn" {
  description = "ARN of the managed policy granting Athena query access."
  value       = module.iam.athena_query_policy_arn
}

output "ecr_repository_url" {
  description = "URL of the ECR repository holding the Lambda image."
  value       = data.aws_ecr_repository.lambda.repository_url
}

# ---------------------------------------------------------------------------
# Convenience: environment for the local CLI
# ---------------------------------------------------------------------------
output "cli_environment" {
  description = "Environment variables that point the local CLI at this deployment."
  value = {
    ASSET_COST_DATA_BUCKET           = module.s3.data_bucket_name
    ASSET_COST_RESULTS_BUCKET        = module.s3.results_bucket_name
    ASSET_COST_DATASET_PREFIX        = local.dataset_prefix
    ASSET_COST_GLUE_DATABASE         = module.glue.database_name
    ASSET_COST_GLUE_TABLE            = module.glue.table_name
    ASSET_COST_ATHENA_WORKGROUP      = module.athena.workgroup_name
    ASSET_COST_AWS_REGION            = local.region
    ASSET_COST_ENVIRONMENT           = var.environment
    ASSET_COST_PROJECTION_YEAR_START = tostring(var.projection_year_start)
    ASSET_COST_PROJECTION_YEAR_END   = tostring(var.projection_year_end)
  }
}
