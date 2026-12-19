variable "database_name" {
  description = "Glue Data Catalog database name."
  type        = string
}

variable "table_name" {
  description = "Glue Data Catalog table name."
  type        = string
}

variable "database_description" {
  description = "Description recorded on the Glue database."
  type        = string
  default     = "Serverless asset cost analytics data lake."
}

variable "dataset_location" {
  description = "S3 URI of the dataset root, with a trailing slash."
  type        = string

  validation {
    condition     = can(regex("^s3://[a-z0-9.-]+/.*/$", var.dataset_location))
    error_message = "dataset_location must be an s3:// URI ending with a trailing slash."
  }
}

variable "columns" {
  description = <<-EOT
    Physical (non-partition) columns, taken verbatim from the canonical schema
    document so that the catalog and the Parquet writer cannot drift apart.
  EOT
  type = list(object({
    name    = string
    type    = string
    comment = optional(string, "")
  }))

  validation {
    condition     = length(var.columns) > 0
    error_message = "columns must not be empty."
  }
}

variable "partition_keys" {
  description = "Hive partition keys, taken verbatim from the canonical schema document."
  type = list(object({
    name    = string
    type    = string
    comment = optional(string, "")
  }))

  validation {
    condition     = length(var.partition_keys) == 2
    error_message = "This table is designed for exactly two partition keys: year and month."
  }
}

variable "projection_year_start" {
  description = "First reporting year Athena partition projection materialises."
  type        = number
}

variable "projection_year_end" {
  description = "Last reporting year Athena partition projection materialises."
  type        = number

  validation {
    condition     = var.projection_year_end >= var.projection_year_start
    error_message = "projection_year_end must be greater than or equal to projection_year_start."
  }
}

variable "schema_version" {
  description = "Version of the canonical schema document, recorded as a table parameter."
  type        = string
}

variable "classification" {
  description = "Glue classification parameter."
  type        = string
  default     = "parquet"
}

variable "compression" {
  description = "Parquet compression codec, recorded as a table parameter."
  type        = string
  default     = "snappy"
}

variable "tags" {
  description = "Tags applied to the Glue catalog table."
  type        = map(string)
  default     = {}
}
