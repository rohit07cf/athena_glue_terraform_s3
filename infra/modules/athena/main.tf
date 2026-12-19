# A dedicated workgroup keeps this proof of concept isolated from the account's
# `primary` workgroup: it pins the engine version, forces its own encrypted
# result location, and caps the bytes a single query may scan.

resource "aws_athena_workgroup" "this" {
  name          = var.workgroup_name
  description   = "Asset cost analytics queries."
  state         = "ENABLED"
  force_destroy = var.force_destroy

  configuration {
    enforce_workgroup_configuration    = var.enforce_workgroup_configuration
    publish_cloudwatch_metrics_enabled = var.publish_cloudwatch_metrics
    bytes_scanned_cutoff_per_query     = var.bytes_scanned_cutoff_per_query
    requester_pays_enabled             = var.requester_pays_enabled

    engine_version {
      selected_engine_version = var.engine_version
    }

    result_configuration {
      output_location = var.results_s3_uri

      encryption_configuration {
        encryption_option = "SSE_S3"
      }
    }
  }

  tags = merge(var.tags, {
    Name = var.workgroup_name
  })
}

# Saved queries make the repository's SQL discoverable from the Athena console
# without anyone having to copy and paste it.
resource "aws_athena_named_query" "this" {
  for_each = var.named_queries

  name        = "${var.workgroup_name}-${each.key}"
  description = each.value.description
  workgroup   = aws_athena_workgroup.this.id
  database    = var.database_name
  query       = each.value.sql
}
