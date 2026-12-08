# ------------------------------------------------------------------------------------------------ security groups
resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Load balancer"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "web" {
  name        = "${local.name}-web"
  description = "Web tier (nginx, reverse proxy to the API)"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "platform" {
  name        = "${local.name}-platform"
  description = "API, worker, migrate and bootstrap tasks"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "openbao" {
  name        = "${local.name}-openbao"
  description = "OpenBao"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "db" {
  name        = "${local.name}-db"
  description = "PostgreSQL"
  vpc_id      = aws_vpc.main.id
}

resource "aws_security_group" "efs" {
  name        = "${local.name}-efs"
  description = "EFS mount targets"
  vpc_id      = aws_vpc.main.id
}

locals {
  # [security group, port, source security group, description]
  sg_ingress = {
    web_from_alb      = [aws_security_group.web.id, 8080, aws_security_group.alb.id, "load balancer to web"]
    api_from_web      = [aws_security_group.platform.id, 8000, aws_security_group.web.id, "web proxy to API"]
    bao_from_platform = [aws_security_group.openbao.id, 8200, aws_security_group.platform.id, "platform to OpenBao"]
    db_from_platform  = [aws_security_group.db.id, 5432, aws_security_group.platform.id, "platform to PostgreSQL"]
    db_from_openbao   = [aws_security_group.db.id, 5432, aws_security_group.openbao.id, "OpenBao storage"]
    efs_from_platform = [aws_security_group.efs.id, 2049, aws_security_group.platform.id, "platform data volume"]
  }
}

resource "aws_vpc_security_group_ingress_rule" "internal" {
  for_each                     = local.sg_ingress
  security_group_id            = each.value[0]
  from_port                    = each.value[1]
  to_port                      = each.value[1]
  ip_protocol                  = "tcp"
  referenced_security_group_id = each.value[2]
  description                  = each.value[3]
}

resource "aws_vpc_security_group_ingress_rule" "alb" {
  for_each          = { for p in setproduct(var.allowed_ingress_cidrs, [80, 443]) : "${p[0]}-${p[1]}" => p }
  security_group_id = aws_security_group.alb.id
  cidr_ipv4         = each.value[0]
  from_port         = each.value[1]
  to_port           = each.value[1]
  ip_protocol       = "tcp"
  description       = "users (port 80 only redirects to 443)"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_web" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.web.id
  from_port                    = 8080
  to_port                      = 8080
  ip_protocol                  = "tcp"
}

# Tasks need outbound HTTPS (identity provider, model providers, AWS endpoints) and their dependencies.
resource "aws_vpc_security_group_egress_rule" "tasks_all" {
  for_each          = { web = aws_security_group.web.id, platform = aws_security_group.platform.id, openbao = aws_security_group.openbao.id }
  security_group_id = each.value
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
  description       = "outbound"
}

# ------------------------------------------------------------------------------------------------ RDS PostgreSQL 17
resource "aws_db_subnet_group" "main" {
  name       = "${local.name}-db"
  subnet_ids = aws_subnet.data[*].id
}

resource "aws_db_parameter_group" "pg17" {
  name   = "${local.name}-pg17"
  family = "postgres17"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name  = "ssl_min_protocol_version"
    value = "TLSv1.2"
  }
  parameter {
    name  = "log_connections"
    value = "1"
  }
  parameter {
    name  = "password_encryption"
    value = "scram-sha-256"
  }
}

resource "aws_db_instance" "main" {
  identifier                            = "${local.name}-pg"
  engine                                = "postgres"
  engine_version                        = "17"
  instance_class                        = var.db_instance_class
  allocated_storage                     = var.db_allocated_storage_gb
  max_allocated_storage                 = var.db_max_allocated_storage_gb
  storage_type                          = "gp3"
  storage_encrypted                     = true
  kms_key_id                            = aws_kms_key.data.arn
  db_subnet_group_name                  = aws_db_subnet_group.main.name
  vpc_security_group_ids                = [aws_security_group.db.id]
  parameter_group_name                  = aws_db_parameter_group.pg17.name
  publicly_accessible                   = false
  multi_az                              = var.db_multi_az
  username                              = "astraadmin"
  manage_master_user_password           = true # RDS keeps the password in Secrets Manager, encrypted with our key
  master_user_secret_kms_key_id         = aws_kms_key.data.arn
  backup_retention_period               = var.db_backup_retention_days
  copy_tags_to_snapshot                 = true
  deletion_protection                   = true
  skip_final_snapshot                   = false
  final_snapshot_identifier             = "${local.name}-pg-final"
  auto_minor_version_upgrade            = true
  performance_insights_enabled          = true
  performance_insights_kms_key_id       = aws_kms_key.data.arn
  performance_insights_retention_period = 7
  enabled_cloudwatch_logs_exports       = ["postgresql", "upgrade"]
  iam_database_authentication_enabled   = false
}

# ------------------------------------------------------------------------------------------------ EFS (ASTRA_DATA_DIR)
resource "aws_efs_file_system" "data" {
  creation_token   = "${local.name}-data"
  encrypted        = true
  kms_key_id       = aws_kms_key.data.arn
  performance_mode = "generalPurpose"
  throughput_mode  = "elastic"
  lifecycle_policy {
    transition_to_ia = "AFTER_30_DAYS"
  }
  tags = { Name = "${local.name}-data" }
}

resource "aws_efs_backup_policy" "data" {
  file_system_id = aws_efs_file_system.data.id
  backup_policy {
    status = "ENABLED"
  }
}

resource "aws_efs_mount_target" "data" {
  count           = var.az_count
  file_system_id  = aws_efs_file_system.data.id
  subnet_id       = aws_subnet.app[count.index].id
  security_groups = [aws_security_group.efs.id]
}

# The image runs as uid/gid 10001; the access point pins that identity and owns its root directory.
resource "aws_efs_access_point" "data" {
  file_system_id = aws_efs_file_system.data.id
  posix_user {
    uid = 10001
    gid = 10001
  }
  root_directory {
    path = "/astra-data"
    creation_info {
      owner_uid   = 10001
      owner_gid   = 10001
      permissions = "0750"
    }
  }
}

resource "aws_efs_file_system_policy" "data" {
  file_system_id = aws_efs_file_system.data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyUnencryptedTransport"
        Effect    = "Deny"
        Principal = { AWS = "*" }
        Action    = "*"
        Resource  = aws_efs_file_system.data.arn
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "PlatformTasksThroughAccessPoint"
        Effect    = "Allow"
        Principal = { AWS = aws_iam_role.task_platform.arn }
        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource  = aws_efs_file_system.data.arn
        Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.data.arn } }
      },
    ]
  })
}

# ------------------------------------------------------------------------------------------------ Secrets Manager
resource "random_password" "db" {
  for_each = toset(["control_owner", "control_app", "provisioner", "openbao"])
  length   = 40
  special  = false # used inside connection URLs
}

locals {
  db_host     = aws_db_instance.main.address
  db_sslmode  = var.db_ca_bundle_pem == "" ? "require" : "verify-full"
  control_url = "postgresql+psycopg://astra_control_app:${random_password.db["control_app"].result}@${local.db_host}:5432/astra_control"
  owner_url   = "postgresql+psycopg://astra_control_owner:${random_password.db["control_owner"].result}@${local.db_host}:5432/astra_control"
  # OpenBao's own TLS check uses its image's CA store, which does not hold the RDS CA: encrypted, not verified.
  openbao_config = jsonencode({
    ui         = false
    log_format = "json"
    storage = {
      postgresql = {
        connection_url = "postgres://astra_openbao:${random_password.db["openbao"].result}@${local.db_host}:5432/astra_openbao?sslmode=require"
        ha_enabled     = "true"
      }
    }
    listener     = [{ tcp = { address = "0.0.0.0:8200", tls_disable = true } }]
    seal         = { awskms = { region = var.region, kms_key_id = aws_kms_key.openbao_seal.key_id } }
    api_addr     = local.vault_url
    cluster_addr = "http://127.0.0.1:8201"
  })
  generated_secrets = {
    "control-owner-password" = random_password.db["control_owner"].result
    "control-app-password"   = random_password.db["control_app"].result
    "provisioner-password"   = random_password.db["provisioner"].result
    "openbao-db-password"    = random_password.db["openbao"].result
    "control-db-url"         = local.control_url
    "control-db-owner-url"   = local.owner_url
    "openbao-config"         = local.openbao_config
  }
  # Written by the bootstrap task, not by Terraform.
  bootstrap_written = ["openbao-init", "openbao-api-token"]
}

resource "aws_secretsmanager_secret" "generated" {
  for_each                = local.generated_secrets
  name                    = "${local.name}/${each.key}"
  kms_key_id              = aws_kms_key.data.arn
  recovery_window_in_days = 30
}

resource "aws_secretsmanager_secret_version" "generated" {
  for_each      = local.generated_secrets
  secret_id     = aws_secretsmanager_secret.generated[each.key].id
  secret_string = each.value
}

resource "aws_secretsmanager_secret" "bootstrap" {
  for_each                = toset(local.bootstrap_written)
  name                    = "${local.name}/${each.value}"
  kms_key_id              = aws_kms_key.data.arn
  recovery_window_in_days = 30
}
