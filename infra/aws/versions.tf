# Astra Migrate in a customer's own AWS account (E01.F1.S3). See docs/deployment.md and
# docs/adr/0016-customer-cloud-deployment.md.
#
# Two passes, like the Azure template:
#   1. deploy_platform = false: network, KMS, RDS, EFS, Secrets Manager, ECS cluster, OpenBao, ALB and the
#      bootstrap task definitions. Then run the bootstrap tasks (database, openbao).
#   2. deploy_platform = true: adds the API, worker and web services, the migrate task and the token renewal.
#
# State holds generated database passwords: use an encrypted remote backend with restricted access, e.g.
#   terraform init -backend-config="bucket=..." -backend-config="key=astra/terraform.tfstate" ...
terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = merge({ "app" = "astra-migrate", "astra:deployment" = var.name_prefix }, var.tags)
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  azs        = slice(data.aws_availability_zones.available.names, 0, var.az_count)
  name       = var.name_prefix
}
