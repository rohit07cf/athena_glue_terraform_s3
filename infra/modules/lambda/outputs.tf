output "function_name" {
  description = "Name of the ingestion Lambda function."
  value       = aws_lambda_function.this.function_name
}

output "function_arn" {
  description = "ARN of the ingestion Lambda function."
  value       = aws_lambda_function.this.arn
}

output "function_version" {
  description = "Published version of the function."
  value       = aws_lambda_function.this.version
}

output "image_uri" {
  description = "Container image the function is running."
  value       = aws_lambda_function.this.image_uri
}

output "log_group_name" {
  description = "CloudWatch log group name."
  value       = aws_cloudwatch_log_group.lambda.name
}

output "log_group_arn" {
  description = "CloudWatch log group ARN."
  value       = aws_cloudwatch_log_group.lambda.arn
}
