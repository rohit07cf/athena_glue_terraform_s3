# ---------------------------------------------------------------------------
# Naming and placement
# ---------------------------------------------------------------------------
variable "aws_region" {
  description = "AWS region for all resources. Must match the bootstrap stack's region."
  type        = string

  validation {
    condition     = can(regex("^[a-z]{2}(-gov)?-[a-z]+-[0-9]$", var.aws_region))
    error_message = "aws_region must be a valid AWS region identifier, e.g. us-east-1."
  }
}

variable "project_name" {
  description = "Project name used as the prefix for all resource names."
  type        = string
  default     = "asset-cost-analytics"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric with hyphens, 3-32 characters."
  }
}

variable "environment" {
  description = "Deployment environment identifier (dev, test, prod)."
  type        = string
  default     = "dev"

  validation {
    condition     = can(regex("^[a-z0-9-]{2,16}$", var.environment))
    error_message = "environment must be lowercase alphanumeric with hyphens, 2-16 characters."
  }
}

variable "additional_tags" {
  description = "Extra tags merged into the default tags of every resource."
  type        = map(string)
  default     = {}
}

# ---------------------------------------------------------------------------
# Container image
# ---------------------------------------------------------------------------
variable "lambda_image_uri" {
  description = <<-EOT
    Container image the Lambda runs, normally an immutable digest reference
    produced by `scripts/deploy.sh` (`<repo-url>@sha256:...`). The bootstrap
    stack must be applied and the image pushed before this stack is applied.
  EOT
  type        = string
}

variable "ecr_repository_name" {
  description = <<-EOT
    Name of the ECR repository created by the bootstrap stack. Defaults to the
    bootstrap stack's naming convention; override only if you renamed it.
  EOT
  type        = string
  default     = null
}

# ---------------------------------------------------------------------------
# Dataset and catalog
# ---------------------------------------------------------------------------
variable "schema_file" {
  description = "Path to the canonical schema document, relative to this directory."
  type        = string
  default     = "../schemas/asset_cost_schema.json"
}

variable "glue_database_name" {
  description = "Glue Data Catalog database name. Defaults to the canonical schema's value."
  type        = string
  default     = null
}

variable "glue_table_name" {
  description = "Glue Data Catalog table name. Defaults to the canonical schema's value."
  type        = string
  default     = null
}

variable "projection_year_start" {
  description = <<-EOT
    First reporting year Athena partition projection materialises. The
    application refuses to ingest a year outside this range, because such a file
    would sit in S3 and never appear in query results.
  EOT
  type        = number
  default     = 2024

  validation {
    condition     = var.projection_year_start >= 1970 && var.projection_year_start <= 9999
    error_message = "projection_year_start must be between 1970 and 9999."
  }
}

variable "projection_year_end" {
  description = "Last reporting year Athena partition projection materialises."
  type        = number
  default     = 2030

  validation {
    condition     = var.projection_year_end >= 1970 && var.projection_year_end <= 9999
    error_message = "projection_year_end must be between 1970 and 9999."
  }
}

# ---------------------------------------------------------------------------
# S3
# ---------------------------------------------------------------------------
variable "force_destroy_buckets" {
  description = <<-EOT
    Allow `terraform destroy` to empty the buckets first. The data bucket is
    versioned, so without this a destroy fails on the remaining object versions
    and delete markers. Keep true for a proof of concept.
  EOT
  type        = bool
  default     = true
}

variable "data_bucket_noncurrent_version_expiration_days" {
  description = "Days before non-current dataset object versions are expired."
  type        = number
  default     = 30
}

variable "results_bucket_expiration_days" {
  description = "Days before Athena query results are expired."
  type        = number
  default     = 14
}

# ---------------------------------------------------------------------------
# Athena
# ---------------------------------------------------------------------------
variable "athena_engine_version" {
  description = "Athena engine version. Engine version 3 is required by this dataset."
  type        = string
  default     = "Athena engine version 3"
}

variable "athena_bytes_scanned_cutoff_per_query" {
  description = "Hard per-query data-scan limit in bytes (minimum 10485760)."
  type        = number
  default     = 1073741824
}

variable "register_named_queries" {
  description = "Register the repository's SQL files as Athena saved queries."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------------------
# Lambda
# ---------------------------------------------------------------------------
variable "lambda_memory_size" {
  description = "Lambda memory in MB."
  type        = number
  default     = 1024
}

variable "lambda_timeout" {
  description = "Lambda timeout in seconds."
  type        = number
  default     = 300
}

variable "lambda_architecture" {
  description = "Lambda architecture. Must match the architecture the image was built for."
  type        = string
  default     = "x86_64"
}

variable "lambda_reserved_concurrency" {
  description = <<-EOT
    Reserved concurrency for the ingestion function. 1 serialises invocations so
    two runs for the same reporting month cannot race on the same S3 key. Use -1
    to leave concurrency unreserved.
  EOT
  type        = number
  default     = 1
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days for the Lambda log group."
  type        = number
  default     = 30
}

variable "log_level" {
  description = "Application log level passed to the Lambda."
  type        = string
  default     = "INFO"

  validation {
    condition     = contains(["DEBUG", "INFO", "WARNING", "ERROR"], var.log_level)
    error_message = "log_level must be DEBUG, INFO, WARNING or ERROR."
  }
}

variable "default_record_count" {
  description = "Default number of assets generated per reporting month."
  type        = number
  default     = 1000

  validation {
    condition     = var.default_record_count >= 1 && var.default_record_count <= 1000000
    error_message = "default_record_count must be between 1 and 1000000."
  }
}

variable "default_random_seed" {
  description = "Default deterministic generation seed."
  type        = number
  default     = 42
}

variable "currency" {
  description = "ISO 4217 currency code for all monetary columns."
  type        = string
  default     = "USD"

  validation {
    condition     = can(regex("^[A-Z]{3}$", var.currency))
    error_message = "currency must be a three-letter uppercase ISO 4217 code."
  }
}

# ---------------------------------------------------------------------------
# IAM
# ---------------------------------------------------------------------------
variable "create_athena_query_role" {
  description = "Create an assumable IAM role carrying the Athena query permissions."
  type        = bool
  default     = true
}

variable "query_role_trusted_principal_arns" {
  description = <<-EOT
    Principals allowed to assume the Athena query role. Empty means the account
    root, which delegates the decision to the account's own IAM policies instead
    of hardcoding a principal here.
  EOT
  type        = list(string)
  default     = []
}
