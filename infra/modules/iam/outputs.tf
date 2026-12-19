output "lambda_role_arn" {
  description = "ARN of the ingestion Lambda execution role."
  value       = aws_iam_role.lambda.arn
}

output "lambda_role_name" {
  description = "Name of the ingestion Lambda execution role."
  value       = aws_iam_role.lambda.name
}

output "athena_query_policy_arn" {
  description = "ARN of the managed policy granting Athena query access."
  value       = aws_iam_policy.athena_query.arn
}

output "athena_query_role_arn" {
  description = "ARN of the assumable Athena query role, if one was created."
  value       = var.create_query_role ? aws_iam_role.query[0].arn : null
}

output "athena_query_role_name" {
  description = "Name of the assumable Athena query role, if one was created."
  value       = var.create_query_role ? aws_iam_role.query[0].name : null
}
