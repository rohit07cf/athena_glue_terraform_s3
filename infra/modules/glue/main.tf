# Glue Data Catalog database and external table.
#
# The column list and partition keys are passed in from
# `schemas/asset_cost_schema.json`, which the Python application also loads, so
# there is exactly one schema definition in the repository.
#
# Partitions are resolved by Athena partition projection rather than by a
# crawler or by registered partition metadata. A projected partition needs no
# catalog write at all, which is why a freshly uploaded Parquet file is
# queryable immediately and why MSCK REPAIR TABLE is never required.

locals {
  year_key  = [for key in var.partition_keys : key if key.name == "year"]
  month_key = [for key in var.partition_keys : key if key.name == "month"]

  # The projection template must match the S3 layout byte for byte:
  #   <dataset_location>year=YYYY/month=MM/
  # `$${...}` escapes the Terraform interpolation so Athena receives a literal
  # `${year}` / `${month}` placeholder.
  storage_location_template = "${var.dataset_location}year=$${year}/month=$${month}/"
}

resource "aws_glue_catalog_database" "this" {
  name        = var.database_name
  description = var.database_description
}

resource "aws_glue_catalog_table" "this" {
  name          = var.table_name
  database_name = aws_glue_catalog_database.this.name
  description   = "One record per unique asset per reporting month."
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    EXTERNAL              = "TRUE"
    classification        = var.classification
    "parquet.compression" = upper(var.compression)
    has_encrypted_data    = "false"
    schema_version        = var.schema_version

    # ---------------------------------------------------------------
    # Athena partition projection
    # ---------------------------------------------------------------
    "projection.enabled" = "true"

    "projection.year.type"   = "integer"
    "projection.year.range"  = "${var.projection_year_start},${var.projection_year_end}"
    "projection.year.digits" = "4"

    "projection.month.type"   = "integer"
    "projection.month.range"  = "1,12"
    "projection.month.digits" = "2"

    "storage.location.template" = local.storage_location_template
  }

  partition_keys {
    name    = "year"
    type    = one(local.year_key).type
    comment = one(local.year_key).comment
  }

  partition_keys {
    name    = "month"
    type    = one(local.month_key).type
    comment = one(local.month_key).comment
  }

  storage_descriptor {
    location      = var.dataset_location
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"
    compressed    = true

    ser_de_info {
      name                  = "ParquetHiveSerDe"
      serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"

      parameters = {
        "serialization.format" = "1"
      }
    }

    dynamic "columns" {
      for_each = var.columns

      content {
        name    = columns.value.name
        type    = columns.value.type
        comment = columns.value.comment
      }
    }
  }

  lifecycle {
    # The projection templates above are written against these exact key names;
    # fail at plan time rather than producing a table that silently returns no
    # rows if the canonical schema ever renames them.
    precondition {
      condition     = length(local.year_key) == 1 && length(local.month_key) == 1
      error_message = "partition_keys must contain exactly one 'year' key and one 'month' key."
    }

    # Projection only materialises partitions whose year falls inside the
    # configured range; a projected year of 0 would make the table unqueryable.
    precondition {
      condition     = var.projection_year_start >= 1970 && var.projection_year_end <= 9999
      error_message = "projection years must be between 1970 and 9999."
    }
  }
}
