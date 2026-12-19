variable "aws_region" {
  description = "AWS region to create the ECR repository in. Must match the Lambda region."
  type        = string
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

variable "image_tag_mutability" {
  description = <<-EOT
    ECR tag mutability. MUTABLE lets the deploy script re-push a moving tag such as
    `latest`; the Lambda always pins the immutable image digest regardless, so this
    only affects how convenient re-pushes are.
  EOT
  type        = string
  default     = "MUTABLE"

  validation {
    condition     = contains(["MUTABLE", "IMMUTABLE"], var.image_tag_mutability)
    error_message = "image_tag_mutability must be MUTABLE or IMMUTABLE."
  }
}

variable "scan_on_push" {
  description = "Run Amazon ECR basic image scanning on every push."
  type        = bool
  default     = true
}

variable "untagged_image_retention_days" {
  description = "Days to keep untagged images before the lifecycle policy expires them."
  type        = number
  default     = 7

  validation {
    condition     = var.untagged_image_retention_days >= 1 && var.untagged_image_retention_days <= 365
    error_message = "untagged_image_retention_days must be between 1 and 365."
  }
}

variable "max_tagged_images" {
  description = "Number of tagged images to retain before the oldest are expired."
  type        = number
  default     = 10

  validation {
    condition     = var.max_tagged_images >= 1 && var.max_tagged_images <= 100
    error_message = "max_tagged_images must be between 1 and 100."
  }
}

variable "force_delete_repository" {
  description = <<-EOT
    Allow `terraform destroy` to delete the ECR repository while it still contains
    images. Keep true for a proof of concept so teardown is a single command.
  EOT
  type        = bool
  default     = true
}

variable "additional_tags" {
  description = "Extra tags merged into the default tags of every resource."
  type        = map(string)
  default     = {}
}
