provider "aws" {
  region = var.aws_region

  # Every resource is tagged consistently; module-level `tags` add the Name and
  # Purpose on top of these.
  default_tags {
    tags = local.common_tags
  }
}
