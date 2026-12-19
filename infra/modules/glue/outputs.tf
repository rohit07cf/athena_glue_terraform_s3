output "database_name" {
  description = "Glue Data Catalog database name."
  value       = aws_glue_catalog_database.this.name
}

output "database_arn" {
  description = "ARN of the Glue Data Catalog database."
  value       = aws_glue_catalog_database.this.arn
}

output "table_name" {
  description = "Glue Data Catalog table name."
  value       = aws_glue_catalog_table.this.name
}

output "table_arn" {
  description = "ARN of the Glue Data Catalog table."
  value       = aws_glue_catalog_table.this.arn
}

output "qualified_table_name" {
  description = "Fully qualified table reference used in Athena SQL."
  value       = "${aws_glue_catalog_database.this.name}.${aws_glue_catalog_table.this.name}"
}

output "physical_column_count" {
  description = "Number of physical columns registered in the catalog."
  value       = length(var.columns)
}

output "queryable_column_count" {
  description = "Number of columns Athena exposes, including partition keys."
  value       = length(var.columns) + length(var.partition_keys)
}

output "storage_location_template" {
  description = "Partition projection storage location template."
  value       = local.storage_location_template
}
