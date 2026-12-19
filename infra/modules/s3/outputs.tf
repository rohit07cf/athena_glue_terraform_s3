output "data_bucket_name" {
  description = "Name of the Parquet dataset bucket."
  value       = aws_s3_bucket.data.id
}

output "data_bucket_arn" {
  description = "ARN of the Parquet dataset bucket."
  value       = aws_s3_bucket.data.arn
}

output "data_bucket_regional_domain_name" {
  description = "Regional domain name of the dataset bucket."
  value       = aws_s3_bucket.data.bucket_regional_domain_name
}

output "results_bucket_name" {
  description = "Name of the Athena query results bucket."
  value       = aws_s3_bucket.results.id
}

output "results_bucket_arn" {
  description = "ARN of the Athena query results bucket."
  value       = aws_s3_bucket.results.arn
}

output "dataset_s3_uri" {
  description = "S3 URI of the dataset root, used as the Glue table location."
  value       = "s3://${aws_s3_bucket.data.id}/${var.dataset_prefix}/"
}

output "athena_results_s3_uri" {
  description = "S3 URI Athena writes query results to."
  value       = "s3://${aws_s3_bucket.results.id}/athena-results/"
}
