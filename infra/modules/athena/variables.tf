variable "workgroup_name" {
  description = "Name of the dedicated Athena workgroup."
  type        = string
}

variable "results_s3_uri" {
  description = "S3 URI the workgroup writes query results to, with a trailing slash."
  type        = string

  validation {
    condition     = can(regex("^s3://[a-z0-9.-]+/.*/$", var.results_s3_uri))
    error_message = "results_s3_uri must be an s3:// URI ending with a trailing slash."
  }
}

variable "engine_version" {
  description = <<-EOT
    Athena engine version. Engine version 3 is required: it reads the Parquet
    TIMESTAMP(MICROS) and DECIMAL logical types this dataset uses and supports
    the window functions in the month-over-month queries.
  EOT
  type        = string
  default     = "Athena engine version 3"
}

variable "bytes_scanned_cutoff_per_query" {
  description = <<-EOT
    Hard per-query data-scan limit in bytes. A query exceeding it is cancelled,
    which is the cheapest guard against an accidental unpartitioned full scan.
    Athena requires at least 10 MB (10485760).
  EOT
  type        = number
  default     = 1073741824 # 1 GiB

  validation {
    condition     = var.bytes_scanned_cutoff_per_query >= 10485760
    error_message = "bytes_scanned_cutoff_per_query must be at least 10485760 (10 MB)."
  }
}

variable "enforce_workgroup_configuration" {
  description = "Force every query to use the workgroup result location and settings."
  type        = bool
  default     = true
}

variable "publish_cloudwatch_metrics" {
  description = "Publish per-query CloudWatch metrics for the workgroup."
  type        = bool
  default     = true
}

variable "requester_pays_enabled" {
  description = "Allow queries against requester-pays buckets."
  type        = bool
  default     = false
}

variable "force_destroy" {
  description = "Allow `terraform destroy` to delete the workgroup together with its named queries."
  type        = bool
  default     = true
}

variable "named_queries" {
  description = "Saved queries registered in the workgroup, keyed by name."
  type = map(object({
    description = string
    sql         = string
  }))
  default = {}
}

variable "database_name" {
  description = "Glue database the named queries are registered against."
  type        = string
}

variable "tags" {
  description = "Tags applied to the workgroup."
  type        = map(string)
  default     = {}
}
