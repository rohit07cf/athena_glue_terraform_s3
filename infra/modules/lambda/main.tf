# The log group is created by Terraform rather than implicitly by the first
# invocation, so retention is managed as code from the start and the execution
# role does not need `logs:CreateLogGroup`.

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.function_name}"
  retention_in_days = var.log_retention_days

  tags = merge(var.tags, {
    Name = "/aws/lambda/${var.function_name}"
  })
}

resource "aws_lambda_function" "this" {
  function_name = var.function_name
  description   = "Generates one reporting month of mock asset cost data as Parquet in S3."
  role          = var.role_arn

  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = [var.architecture]

  memory_size = var.memory_size
  timeout     = var.timeout

  reserved_concurrent_executions = var.reserved_concurrent_executions

  ephemeral_storage {
    size = var.ephemeral_storage_size
  }

  environment {
    variables = var.environment_variables
  }

  tracing_config {
    mode = var.tracing_mode
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.lambda.name
  }

  tags = merge(var.tags, {
    Name = var.function_name
  })

  # Without this the first invocation can race the log group and create it
  # implicitly with no retention policy.
  depends_on = [aws_cloudwatch_log_group.lambda]
}
