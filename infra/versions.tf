terraform {
  required_version = ">= 1.9.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0.0, < 7.0.0"
    }
  }

  # Local state is adequate for a single-operator proof of concept. For shared
  # or production use, uncomment and point this at an S3 bucket with a DynamoDB
  # (or S3 native) lock, created out of band:
  #
  # backend "s3" {
  #   bucket       = "my-terraform-state"
  #   key          = "asset-cost-analytics/dev/terraform.tfstate"
  #   region       = "us-east-1"
  #   encrypt      = true
  #   use_lockfile = true
  # }
}
