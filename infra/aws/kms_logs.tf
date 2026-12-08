# Customer-managed KMS keys: one for data at rest (RDS, EFS, Secrets Manager, CloudWatch Logs), one that only
# OpenBao may use to seal and unseal itself.
resource "aws_kms_key" "data" {
  description             = "${local.name}: data at rest"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:${local.partition}:iam::${local.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "CloudWatchLogs"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.region}.amazonaws.com" }
        Action    = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
        Resource  = "*"
        Condition = {
          ArnLike = { "kms:EncryptionContext:aws:logs:arn" = "arn:${local.partition}:logs:${var.region}:${local.account_id}:log-group:/astra/${local.name}/*" }
        }
      },
    ]
  })
}

resource "aws_kms_alias" "data" {
  name          = "alias/${local.name}-data"
  target_key_id = aws_kms_key.data.key_id
}

resource "aws_kms_key" "openbao_seal" {
  description             = "${local.name}: OpenBao auto-unseal"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "openbao_seal" {
  name          = "alias/${local.name}-openbao-seal"
  target_key_id = aws_kms_key.openbao_seal.key_id
}

locals {
  log_groups = ["api", "worker", "web", "openbao", "bootstrap", "migrate", "flow", "ecs-exec"]
}

resource "aws_cloudwatch_log_group" "svc" {
  for_each          = toset([for g in local.log_groups : g if g != "flow"])
  name              = "/astra/${local.name}/${each.value}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.data.arn
}

resource "aws_cloudwatch_log_group" "flow" {
  name              = "/astra/${local.name}/flow"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.data.arn
}
