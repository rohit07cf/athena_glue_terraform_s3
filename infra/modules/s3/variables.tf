variable "name_prefix" {
  description = "Prefix applied to bucket names."
  type        = string
}

variable "bucket_suffix" {
  description = "Suffix that makes the globally unique bucket names unique (usually the account ID)."
  type        = string
}

variable "dataset_prefix" {
  description = "Key prefix the Parquet dataset is written under."
  type        = string
}

variable "force_destroy" {
  description = <<-EOT
    Allow `terraform destroy` to empty the buckets first. Required for a clean
    teardown because the data bucket is versioned: without it, destroy fails on
    the remaining object versions and delete markers.
  EOT
  type        = bool
  default     = false
}

variable "data_bucket_noncurrent_version_expiration_days" {
  description = "Days before non-current object versions in the data bucket are expired."
  type        = number
  default     = 30
}

variable "results_bucket_expiration_days" {
  description = "Days before Athena query results are expired. Athena results are disposable."
  type        = number
  default     = 14
}

variable "abort_incomplete_multipart_days" {
  description = "Days before incomplete multipart uploads are aborted in both buckets."
  type        = number
  default     = 7
}

variable "enable_data_bucket_lifecycle" {
  description = "Enable the lifecycle configuration on the dataset bucket."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Tags applied to the buckets."
  type        = map(string)
  default     = {}
}
