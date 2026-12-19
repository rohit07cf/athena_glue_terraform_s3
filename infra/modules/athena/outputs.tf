output "workgroup_name" {
  description = "Name of the Athena workgroup."
  value       = aws_athena_workgroup.this.name
}

output "workgroup_arn" {
  description = "ARN of the Athena workgroup."
  value       = aws_athena_workgroup.this.arn
}

output "engine_version" {
  description = "Athena engine version in effect for the workgroup."
  value       = var.engine_version
}

output "named_query_ids" {
  description = "IDs of the saved queries registered in the workgroup."
  value       = { for key, query in aws_athena_named_query.this : key => query.id }
}
