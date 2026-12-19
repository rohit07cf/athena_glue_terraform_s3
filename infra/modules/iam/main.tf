# Two distinct principals with deliberately disjoint permissions:
#
#   * the ingestion Lambda may write the dataset prefix and nothing else. It has
#     no Athena and no Glue permissions at all, because it never reads the
#     catalog or runs a query.
#   * the query role may run Athena queries, read the catalog metadata and read
#     the dataset, but may not write to the dataset bucket.
#
# Keeping them separate means a compromised query session cannot corrupt the
# dataset and a compromised ingestion function cannot exfiltrate data through
# Athena.

locals {
  dataset_objects_arn = "${var.data_bucket_arn}/${var.dataset_prefix}/*"

  query_role_trusted_principals = length(var.query_role_trusted_principal_arns) > 0 ? var.query_role_trusted_principal_arns : ["arn:${var.partition}:iam::${var.account_id}:root"]
}

# ---------------------------------------------------------------------------
# Ingestion Lambda execution role
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    sid     = "LambdaAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    # Confused-deputy guard: only this account's Lambda service may assume it.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name                 = "${var.name_prefix}-ingest-lambda"
  description          = "Execution role for the asset cost ingestion Lambda."
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume_role.json
  max_session_duration = 3600

  tags = merge(var.tags, {
    Name = "${var.name_prefix}-ingest-lambda"
  })
}

data "aws_iam_policy_document" "lambda" {
  # Write the monthly snapshot, and sweep stale objects out of the partition so
  # re-processing replaces rather than duplicates.
  statement {
    sid    = "DatasetObjectAccess"
    effect = "Allow"

    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:DeleteObject",
    ]

    resources = [local.dataset_objects_arn]
  }

  # Listing is a bucket-level action, so it is constrained with a prefix
  # condition instead of a resource path.
  statement {
    sid    = "DatasetPrefixListing"
    effect = "Allow"

    actions   = ["s3:ListBucket"]
    resources = [var.data_bucket_arn]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values = [
        "${var.dataset_prefix}/*",
        "${var.dataset_prefix}",
      ]
    }
  }

  statement {
    sid    = "CloudWatchLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    # Scoped to this function's log group; the group itself is created by
    # Terraform, so logs:CreateLogGroup is deliberately not granted.
    resources = ["${var.log_group_arn}:*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "${var.name_prefix}-ingest-lambda"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# ---------------------------------------------------------------------------
# Athena querying principal
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "athena_query" {
  statement {
    sid    = "AthenaQueryExecution"
    effect = "Allow"

    actions = [
      "athena:StartQueryExecution",
      "athena:StopQueryExecution",
      "athena:GetQueryExecution",
      "athena:GetQueryResults",
      "athena:GetQueryResultsStream",
      "athena:GetWorkGroup",
      "athena:ListQueryExecutions",
      "athena:BatchGetQueryExecution",
      "athena:GetNamedQuery",
      "athena:ListNamedQueries",
    ]

    resources = [var.athena_workgroup_arn]
  }

  # Athena resolves the table schema and the projected partitions through Glue.
  statement {
    sid    = "GlueCatalogRead"
    effect = "Allow"

    actions = [
      "glue:GetDatabase",
      "glue:GetDatabases",
      "glue:GetTable",
      "glue:GetTables",
      "glue:GetPartition",
      "glue:GetPartitions",
    ]

    resources = [
      var.glue_catalog_arn,
      var.glue_database_arn,
      var.glue_table_arn,
    ]
  }

  statement {
    sid    = "DatasetReadOnly"
    effect = "Allow"

    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
    ]

    resources = [local.dataset_objects_arn]
  }

  statement {
    sid    = "DatasetListing"
    effect = "Allow"

    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [var.data_bucket_arn]
  }

  # Athena writes the result set, its metadata and manifests here on the
  # caller's behalf, so this needs read and write.
  statement {
    sid    = "AthenaResultsAccess"
    effect = "Allow"

    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:AbortMultipartUpload",
      "s3:ListMultipartUploadParts",
    ]

    resources = ["${var.results_bucket_arn}/*"]
  }

  statement {
    sid    = "AthenaResultsListing"
    effect = "Allow"

    actions   = ["s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]
    resources = [var.results_bucket_arn]
  }
}

resource "aws_iam_policy" "athena_query" {
  name        = "${var.name_prefix}-athena-query"
  description = "Least-privilege Athena query access to the asset cost dataset."
  policy      = data.aws_iam_policy_document.athena_query.json

  tags = var.tags
}

data "aws_iam_policy_document" "query_role_assume" {
  count = var.create_query_role ? 1 : 0

  statement {
    sid     = "TrustedPrincipalsMayQuery"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = local.query_role_trusted_principals
    }
  }
}

resource "aws_iam_role" "query" {
  count = var.create_query_role ? 1 : 0

  name                 = "${var.name_prefix}-athena-query"
  description          = "Assumable role for running asset cost analytics queries."
  assume_role_policy   = data.aws_iam_policy_document.query_role_assume[0].json
  max_session_duration = 3600

  tags = merge(var.tags, {
    Name = "${var.name_prefix}-athena-query"
  })
}

resource "aws_iam_role_policy_attachment" "query" {
  count = var.create_query_role ? 1 : 0

  role       = aws_iam_role.query[0].name
  policy_arn = aws_iam_policy.athena_query.arn
}
