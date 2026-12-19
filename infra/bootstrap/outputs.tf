output "ecr_repository_name" {
  description = "Name of the Lambda container image repository."
  value       = aws_ecr_repository.lambda.name
}

output "ecr_repository_url" {
  description = "Repository URL used as the docker push target."
  value       = aws_ecr_repository.lambda.repository_url
}

output "ecr_repository_arn" {
  description = "ARN of the Lambda container image repository."
  value       = aws_ecr_repository.lambda.arn
}

output "ecr_registry_id" {
  description = "Registry (AWS account) ID that owns the repository."
  value       = aws_ecr_repository.lambda.registry_id
}
