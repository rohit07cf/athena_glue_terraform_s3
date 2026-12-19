variable "name_prefix" {
  description = "Prefix applied to IAM role and policy names."
  type        = string
}

variable "data_bucket_arn" {
  description = "ARN of the Parquet dataset bucket."
  type        = string
}

variable "results_bucket_arn" {
  description = "ARN of the Athena query results bucket."
  type        = string
}

variable "dataset_prefix" {
  description = "Key prefix the dataset lives under. The Lambda is scoped to this prefix only."
  type        = string
}

variable "log_group_arn" {
  description = <<-EOT
    ARN of the Lambda CloudWatch log group. The caller derives this from the
    function name rather than referencing the log group resource, because the
    Lambda module needs this role's ARN and the two would otherwise form a
    dependency cycle.
  EOT
  type        = string
}

variable "athena_workgroup_arn" {
  description = "ARN of the Athena workgroup the query role may use."
  type        = string
}

variable "glue_database_arn" {
  description = "ARN of the Glue Data Catalog database."
  type        = string
}

variable "glue_table_arn" {
  description = "ARN of the Glue Data Catalog table."
  type        = string
}

variable "glue_catalog_arn" {
  description = "ARN of the account's Glue Data Catalog."
  type        = string
}

variable "create_query_role" {
  description = <<-EOT
    Create an assumable IAM role carrying the Athena querying permissions. Set
    false if the querying principal already exists and you only want to attach
    the managed policy yourself.
  EOT
  type        = bool
  default     = true
}

variable "query_role_trusted_principal_arns" {
  description = <<-EOT
    Principals allowed to assume the query role. Defaults to the account root,
    which delegates the decision to the account's own IAM policies rather than
    hardcoding a user or role ARN here.
  EOT
  type        = list(string)
  default     = []
}

variable "account_id" {
  description = "AWS account ID, resolved by the caller from aws_caller_identity."
  type        = string
}

variable "partition" {
  description = "AWS partition, resolved by the caller from aws_partition (aws, aws-cn, aws-us-gov)."
  type        = string
  default     = "aws"
}

variable "tags" {
  description = "Tags applied to the IAM roles."
  type        = map(string)
  default     = {}
}
