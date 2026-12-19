# Bootstrap stack.
#
# Terraform cannot create a Lambda function from a container image that does not
# yet exist, and the image cannot be pushed before a repository exists. That
# ordering constraint is resolved by splitting the ECR repository into this small
# stack with its own state:
#
#   1. terraform -chdir=infra/bootstrap apply   (creates the repository)
#   2. docker build && docker push              (creates the image)
#   3. terraform -chdir=infra apply             (creates the Lambda)
#
# The main stack reads this repository through a data source rather than remote
# state, so the two stacks stay loosely coupled and the bootstrap stack can be
# applied, inspected and destroyed independently.

locals {
  name_prefix = "${var.project_name}-${var.environment}"

  common_tags = merge(
    {
      Project     = var.project_name
      Environment = var.environment
      Component   = "bootstrap"
      ManagedBy   = "terraform"
    },
    var.additional_tags,
  )
}

resource "aws_ecr_repository" "lambda" {
  name                 = "${local.name_prefix}-ingest"
  image_tag_mutability = var.image_tag_mutability
  force_delete         = var.force_delete_repository

  image_scanning_configuration {
    scan_on_push = var.scan_on_push
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${local.name_prefix}-ingest"
  }
}

resource "aws_ecr_lifecycle_policy" "lambda" {
  repository = aws_ecr_repository.lambda.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Expire untagged images after ${var.untagged_image_retention_days} day(s)"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = var.untagged_image_retention_days
        }
        action = { type = "expire" }
      },
      {
        rulePriority = 2
        description  = "Retain only the ${var.max_tagged_images} most recent tagged images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = var.max_tagged_images
        }
        action = { type = "expire" }
      },
    ]
  })
}
