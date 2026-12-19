variable "function_name" {
  description = "Name of the ingestion Lambda function."
  type        = string
}

variable "role_arn" {
  description = "ARN of the Lambda execution role."
  type        = string
}

variable "image_uri" {
  description = <<-EOT
    Fully qualified container image reference. Prefer an immutable digest
    (`<repo>@sha256:...`) so a redeploy of the same tag cannot silently change
    the running code; the deploy script resolves the digest for you.
  EOT
  type        = string

  validation {
    condition     = can(regex("^[0-9]+\\.dkr\\.ecr\\.[a-z0-9-]+\\.amazonaws\\.com/[^:@]+(@sha256:[a-f0-9]{64}|:[A-Za-z0-9._-]+)$", var.image_uri))
    error_message = "image_uri must be an ECR reference with either an @sha256 digest or a tag."
  }
}

variable "memory_size" {
  description = "Function memory in MB. Also determines the CPU share available to PyArrow."
  type        = number
  default     = 1024

  validation {
    condition     = var.memory_size >= 512 && var.memory_size <= 10240
    error_message = "memory_size must be between 512 and 10240 MB."
  }
}

variable "timeout" {
  description = "Function timeout in seconds."
  type        = number
  default     = 300

  validation {
    condition     = var.timeout >= 10 && var.timeout <= 900
    error_message = "timeout must be between 10 and 900 seconds."
  }
}

variable "ephemeral_storage_size" {
  description = "Size of /tmp in MB. The writer buffers in memory, so the default is sufficient."
  type        = number
  default     = 512

  validation {
    condition     = var.ephemeral_storage_size >= 512 && var.ephemeral_storage_size <= 10240
    error_message = "ephemeral_storage_size must be between 512 and 10240 MB."
  }
}

variable "environment_variables" {
  description = "Environment variables passed to the function."
  type        = map(string)
  default     = {}
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days."
  type        = number
  default     = 30

  validation {
    condition = contains(
      [0, 1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653],
      var.log_retention_days
    )
    error_message = "log_retention_days must be a value CloudWatch Logs accepts (0 means never expire)."
  }
}

variable "reserved_concurrent_executions" {
  description = <<-EOT
    Reserved concurrency. 1 serialises invocations, which is the safe default for
    a snapshot-replacing writer: two concurrent runs for the same month would
    race on the same S3 key. -1 leaves concurrency unreserved.
  EOT
  type        = number
  default     = 1

  validation {
    condition     = var.reserved_concurrent_executions == -1 || var.reserved_concurrent_executions >= 1
    error_message = "reserved_concurrent_executions must be -1 (unreserved) or at least 1."
  }
}

variable "architecture" {
  description = "Lambda instruction set architecture. Must match the image you built."
  type        = string
  default     = "x86_64"

  validation {
    condition     = contains(["x86_64", "arm64"], var.architecture)
    error_message = "architecture must be x86_64 or arm64."
  }
}

variable "tracing_mode" {
  description = "AWS X-Ray tracing mode (PassThrough or Active)."
  type        = string
  default     = "PassThrough"

  validation {
    condition     = contains(["PassThrough", "Active"], var.tracing_mode)
    error_message = "tracing_mode must be PassThrough or Active."
  }
}

variable "tags" {
  description = "Tags applied to the function and log group."
  type        = map(string)
  default     = {}
}
