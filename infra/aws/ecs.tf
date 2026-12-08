# ------------------------------------------------------------------------------------------------ IAM
data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:ecs:${var.region}:${local.account_id}:*"]
    }
  }
}

# Execution role: pulls images, writes logs, injects the secrets each container is given (and nothing else).
resource "aws_iam_role" "execution" {
  name               = "${local.name}-ecs-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_managed" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["secretsmanager:GetSecretValue"]
        Resource = concat(
          [for s in aws_secretsmanager_secret.generated : s.arn],
          [aws_secretsmanager_secret.bootstrap["openbao-api-token"].arn],
          [aws_db_instance.main.master_user_secret[0].secret_arn],
        )
      },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [aws_kms_key.data.arn] },
    ]
  })
}

# Task role of the API, worker and migrate tasks: EFS through the access point, ECS Exec when enabled.
resource "aws_iam_role" "task_platform" {
  name               = "${local.name}-task-platform"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "task_platform" {
  role = aws_iam_role.task_platform.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [{
        Effect    = "Allow"
        Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource  = aws_efs_file_system.data.arn
        Condition = { StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.data.arn } }
      }],
      var.enable_execute_command ? [{
        Effect   = "Allow"
        Action   = ["ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel", "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel"]
        Resource = "*"
      }] : [],
    )
  })
}

# OpenBao: uses only its seal key.
resource "aws_iam_role" "task_openbao" {
  name               = "${local.name}-task-openbao"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "task_openbao" {
  role = aws_iam_role.task_openbao.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["kms:Encrypt", "kms:Decrypt", "kms:DescribeKey"]
      Resource = aws_kms_key.openbao_seal.arn
    }]
  })
}

# Bootstrap: writes the OpenBao init material and the API token, nothing else.
resource "aws_iam_role" "task_bootstrap" {
  name               = "${local.name}-task-bootstrap"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "task_bootstrap" {
  role = aws_iam_role.task_bootstrap.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"]
        Resource = [for s in aws_secretsmanager_secret.bootstrap : s.arn]
      },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = [aws_kms_key.data.arn] },
    ]
  })
}

# ------------------------------------------------------------------------------------------------ cluster
resource "aws_ecs_cluster" "main" {
  name = "${local.name}-cluster"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  configuration {
    execute_command_configuration {
      kms_key_id = aws_kms_key.data.arn
      logging    = "OVERRIDE"
      log_configuration {
        cloud_watch_encryption_enabled = true
        cloud_watch_log_group_name     = aws_cloudwatch_log_group.svc["ecs-exec"].name
      }
    }
  }
}

# Private DNS names for the services (Cloud Map): openbao.<ns> and api.<ns>. DNS, not Service Connect, so that
# one-off tasks (bootstrap, migrate, scheduled renewal) resolve them too. Traffic between services is plain HTTP
# inside private subnets, limited by security groups.
resource "aws_service_discovery_private_dns_namespace" "main" {
  name        = local.namespace
  description = "Service names of ${local.name}"
  vpc         = aws_vpc.main.id
}

resource "aws_service_discovery_service" "svc" {
  for_each = toset(["openbao", "api"])
  name     = each.value
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.main.id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 10
      type = "A"
    }
  }
  health_check_custom_config {
    failure_threshold = 1
  }
}

# ------------------------------------------------------------------------------------------------ shared container settings
locals {
  region_code = var.region_code != "" ? var.region_code : var.region
  regions_document = jsonencode({
    regions = [{
      code         = local.region_code
      name         = var.region_display_name != "" ? var.region_display_name : var.region
      jurisdiction = var.region_jurisdiction
      tenant_db    = { host = local.db_host, port = 5432 }
      model_endpoints = { for k, v in var.model_endpoints : k => merge(
        { region_pinned = v.region_pinned }, v.base_url == null ? {} : { base_url = v.base_url }
      ) }
    }]
  })
  secret_arn = merge(
    { for k, s in aws_secretsmanager_secret.generated : k => s.arn },
    { for k, s in aws_secretsmanager_secret.bootstrap : k => s.arn },
  )
  pg_tls_env = concat(
    [{ name = "PGSSLMODE", value = local.db_sslmode }],
    var.db_ca_bundle_pem == "" ? [] : [{ name = "ASTRA_DB_CA_PEM", value = var.db_ca_bundle_pem }],
  )
  platform_env = concat(local.pg_tls_env, [
    { name = "ASTRA_ENVIRONMENT", value = var.environment_name },
    { name = "ASTRA_VERSION", value = var.platform_version },
    { name = "ASTRA_VAULT_URL", value = local.vault_url },
    { name = "ASTRA_OIDC_ISSUERS", value = var.oidc_issuers },
    { name = "ASTRA_OIDC_AUDIENCE", value = var.oidc_audience },
    { name = "ASTRA_OIDC_MFA_AMR_VALUES", value = var.oidc_mfa_amr_values },
    { name = "ASTRA_BOOTSTRAP_ADMIN_EMAILS", value = var.bootstrap_admin_emails },
    { name = "ASTRA_REGIONS_YAML", value = local.regions_document },
    { name = "ASTRA_DATA_DIR", value = "/data" },
    { name = "ASTRA_CORS_ORIGINS", value = "https://${var.app_hostname}" },
    { name = "ASTRA_JOB_WORKERS", value = "0" },
    { name = "AWS_REGION", value = var.region },
    ], var.otlp_endpoint == "" ? [] : [{ name = "ASTRA_OTLP_ENDPOINT", value = var.otlp_endpoint }]
  )
  platform_secrets = [
    { name = "ASTRA_CONTROL_DB_URL", valueFrom = local.secret_arn["control-db-url"] },
    { name = "ASTRA_CONTROL_DB_OWNER_URL", valueFrom = local.secret_arn["control-db-owner-url"] },
    { name = "ASTRA_PROVISIONER_PASSWORD", valueFrom = local.secret_arn["provisioner-password"] },
    { name = "ASTRA_VAULT_TOKEN", valueFrom = local.secret_arn["openbao-api-token"] },
  ]
  tmp_mount  = [{ sourceVolume = "tmp", containerPath = "/tmp", readOnly = false }]
  data_mount = [{ sourceVolume = "data", containerPath = "/data", readOnly = false }]
  log_config = { for g in local.log_groups : g => {
    logDriver = "awslogs"
    options = {
      "awslogs-group"         = "/astra/${local.name}/${g}"
      "awslogs-region"        = var.region
      "awslogs-stream-prefix" = g
    }
  } }
  hardening = {
    readonlyRootFilesystem = true
    privileged             = false
    linuxParameters        = { initProcessEnabled = true, capabilities = { drop = ["ALL"] } }
  }
  runtime_platform = { operating_system_family = "LINUX", cpu_architecture = var.cpu_architecture }
  namespace        = "${local.name}.internal"
  vault_url        = "http://openbao.${local.name}.internal:8200"
}

# ------------------------------------------------------------------------------------------------ OpenBao (pass 1)
resource "aws_ecs_task_definition" "openbao" {
  family                   = "${local.name}-openbao"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task_openbao.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  container_definitions = jsonencode([{
    name         = "openbao"
    image        = var.openbao_image
    essential    = true
    command      = ["server"]
    portMappings = [{ name = "openbao", containerPort = 8200, protocol = "tcp", appProtocol = "http" }]
    secrets      = [{ name = "BAO_LOCAL_CONFIG", valueFrom = local.secret_arn["openbao-config"] }]
    environment  = [{ name = "AWS_REGION", value = var.region }]
    # The image's entrypoint writes BAO_LOCAL_CONFIG to /openbao/config and drops to the openbao user,
    # so the root file system stays writable here; it holds no data (storage is PostgreSQL).
    linuxParameters  = { initProcessEnabled = true, capabilities = { drop = ["ALL"], add = ["SETUID", "SETGID", "CHOWN", "DAC_OVERRIDE", "FOWNER"] } }
    logConfiguration = local.log_config["openbao"]
    healthCheck = {
      command     = ["CMD-SHELL", "wget -q -O /dev/null 'http://127.0.0.1:8200/v1/sys/health?standbyok=true&sealedcode=200&uninitcode=200' || exit 1"]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 20
    }
  }])
}

resource "aws_ecs_service" "openbao" {
  name                   = "openbao"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.openbao.arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = var.enable_execute_command
  # One active node; a replacement starts only after the old one stopped (single writer of the seal state).
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.openbao.id]
    assign_public_ip = false
  }
  service_registries {
    registry_arn = aws_service_discovery_service.svc["openbao"].arn
  }
  depends_on = [aws_db_instance.main]
}

# ------------------------------------------------------------------------------------------------ one-off tasks
resource "aws_ecs_task_definition" "bootstrap" {
  family                   = "${local.name}-bootstrap"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task_bootstrap.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  # Run with: aws ecs run-task ... --overrides '{"containerOverrides":[{"name":"bootstrap","command":["bootstrap","database"]}]}'
  container_definitions = jsonencode([merge(local.hardening, {
    name        = "bootstrap"
    image       = var.api_image
    essential   = true
    command     = ["bootstrap", "database"]
    mountPoints = local.tmp_mount
    environment = concat(local.pg_tls_env, [
      { name = "AWS_REGION", value = var.region },
      { name = "ASTRA_BOOTSTRAP_DB_HOST", value = local.db_host },
      { name = "ASTRA_BOOTSTRAP_DB_ADMIN_USER", value = aws_db_instance.main.username },
      { name = "ASTRA_VAULT_URL", value = local.vault_url },
      { name = "ASTRA_BOOTSTRAP_SECRET_STORE", value = "aws-secretsmanager" },
      { name = "ASTRA_BOOTSTRAP_SECRET_ID_OPENBAO_INIT", value = local.secret_arn["openbao-init"] },
      { name = "ASTRA_BOOTSTRAP_SECRET_ID_OPENBAO_API_TOKEN", value = local.secret_arn["openbao-api-token"] },
    ])
    secrets = [
      { name = "ASTRA_BOOTSTRAP_DB_ADMIN_PASSWORD", valueFrom = "${aws_db_instance.main.master_user_secret[0].secret_arn}:password::" },
      { name = "ASTRA_BOOTSTRAP_CONTROL_OWNER_PASSWORD", valueFrom = local.secret_arn["control-owner-password"] },
      { name = "ASTRA_BOOTSTRAP_CONTROL_APP_PASSWORD", valueFrom = local.secret_arn["control-app-password"] },
      { name = "ASTRA_PROVISIONER_PASSWORD", valueFrom = local.secret_arn["provisioner-password"] },
      { name = "ASTRA_BOOTSTRAP_OPENBAO_DB_PASSWORD", valueFrom = local.secret_arn["openbao-db-password"] },
    ]
    logConfiguration = local.log_config["bootstrap"]
  })])
}

resource "aws_ecs_task_definition" "migrate" {
  count                    = var.deploy_platform ? 1 : 0
  family                   = "${local.name}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task_platform.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  container_definitions = jsonencode([merge(local.hardening, {
    name             = "migrate"
    image            = var.api_image
    essential        = true
    command          = ["migrate"]
    mountPoints      = local.tmp_mount
    environment      = local.platform_env
    secrets          = local.platform_secrets
    logConfiguration = local.log_config["migrate"]
  })])
}

# ------------------------------------------------------------------------------------------------ platform services (pass 2)
resource "aws_ecs_task_definition" "api" {
  count                    = var.deploy_platform ? 1 : 0
  family                   = "${local.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task_platform.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  volume {
    name = "data"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.data.id
      transit_encryption = "ENABLED"
      authorization_config {
        access_point_id = aws_efs_access_point.data.id
        iam             = "ENABLED"
      }
    }
  }
  container_definitions = jsonencode([merge(local.hardening, {
    name         = "api"
    image        = var.api_image
    essential    = true
    command      = ["api"]
    portMappings = [{ name = "api", containerPort = 8000, protocol = "tcp", appProtocol = "http" }]
    mountPoints  = concat(local.tmp_mount, local.data_mount)
    # The API is reached only through the web tier (security group), so forwarded headers are trusted.
    environment      = concat(local.platform_env, [{ name = "ASTRA_FORWARDED_ALLOW_IPS", value = "*" }])
    secrets          = local.platform_secrets
    logConfiguration = local.log_config["api"]
    healthCheck = {
      command     = ["CMD", "python", "/usr/local/bin/astra-healthcheck"]
      interval    = 30
      timeout     = 10
      retries     = 3
      startPeriod = 60
    }
  })])
}

resource "aws_ecs_service" "api" {
  count                  = var.deploy_platform ? 1 : 0
  name                   = "api"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.api[0].arn
  desired_count          = var.api_desired_count
  launch_type            = "FARGATE"
  enable_execute_command = var.enable_execute_command
  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.platform.id]
    assign_public_ip = false
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  service_registries {
    registry_arn = aws_service_discovery_service.svc["api"].arn
  }
  depends_on = [aws_ecs_service.openbao, aws_efs_mount_target.data]
}

resource "aws_ecs_task_definition" "worker" {
  count                    = var.deploy_platform ? 1 : 0
  family                   = "${local.name}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task_platform.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  volume {
    name = "data"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.data.id
      transit_encryption = "ENABLED"
      authorization_config {
        access_point_id = aws_efs_access_point.data.id
        iam             = "ENABLED"
      }
    }
  }
  container_definitions = jsonencode([merge(local.hardening, {
    name             = "worker"
    image            = var.api_image
    essential        = true
    command          = ["worker"]
    mountPoints      = concat(local.tmp_mount, local.data_mount)
    environment      = concat(local.platform_env, [{ name = "ASTRA_WORKER_THREADS", value = tostring(var.worker_threads) }])
    secrets          = local.platform_secrets
    logConfiguration = local.log_config["worker"]
  })])
}

resource "aws_ecs_service" "worker" {
  count                  = var.deploy_platform ? 1 : 0
  name                   = "worker"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.worker[0].arn
  desired_count          = var.worker_desired_count
  launch_type            = "FARGATE"
  enable_execute_command = var.enable_execute_command
  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.platform.id]
    assign_public_ip = false
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  depends_on = [aws_ecs_service.openbao, aws_efs_mount_target.data]
}

resource "aws_ecs_task_definition" "web" {
  count                    = var.deploy_platform ? 1 : 0
  family                   = "${local.name}-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  container_definitions = jsonencode([merge(local.hardening, {
    name         = "web"
    image        = var.web_image
    essential    = true
    portMappings = [{ name = "web", containerPort = 8080, protocol = "tcp", appProtocol = "http" }]
    mountPoints  = local.tmp_mount
    environment = [
      { name = "ASTRA_OIDC_AUTHORITY", value = var.web_oidc_authority },
      { name = "ASTRA_OIDC_CLIENT_ID", value = var.web_oidc_client_id },
      { name = "ASTRA_OIDC_MFA_ACR_VALUES", value = var.web_oidc_mfa_acr_values },
      { name = "ASTRA_API_UPSTREAM", value = "http://api.${local.namespace}:8000" },
    ]
    logConfiguration = local.log_config["web"]
    healthCheck = {
      command     = ["CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1"]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 15
    }
  })])
}

resource "aws_ecs_service" "web" {
  count                  = var.deploy_platform ? 1 : 0
  name                   = "web"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.web[0].arn
  desired_count          = var.web_desired_count
  launch_type            = "FARGATE"
  enable_execute_command = var.enable_execute_command
  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.web.id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.web.arn
    container_name   = "web"
    container_port   = 8080
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  depends_on = [aws_lb_listener.https, aws_ecs_service.api]
}

# ------------------------------------------------------------------------------------------------ daily token renewal
resource "aws_ecs_task_definition" "renew_token" {
  count                    = var.deploy_platform ? 1 : 0
  family                   = "${local.name}-renew-token"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  runtime_platform {
    operating_system_family = local.runtime_platform.operating_system_family
    cpu_architecture        = local.runtime_platform.cpu_architecture
  }
  volume {
    name = "tmp"
  }
  container_definitions = jsonencode([merge(local.hardening, {
    name             = "renew"
    image            = var.api_image
    essential        = true
    command          = ["bootstrap", "renew-token"]
    mountPoints      = local.tmp_mount
    environment      = [{ name = "ASTRA_VAULT_URL", value = local.vault_url }]
    secrets          = [{ name = "ASTRA_VAULT_TOKEN", valueFrom = local.secret_arn["openbao-api-token"] }]
    logConfiguration = local.log_config["bootstrap"]
  })])
}

resource "aws_iam_role" "scheduler" {
  count = var.deploy_platform ? 1 : 0
  name  = "${local.name}-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole", Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } } }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  count = var.deploy_platform ? 1 : 0
  role  = aws_iam_role.scheduler[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecs:RunTask"], Resource = [aws_ecs_task_definition.renew_token[0].arn_without_revision, "${aws_ecs_task_definition.renew_token[0].arn_without_revision}:*"] },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = [aws_iam_role.execution.arn] },
    ]
  })
}

resource "aws_scheduler_schedule" "renew_token" {
  count               = var.deploy_platform ? 1 : 0
  name                = "${local.name}-renew-openbao-token"
  schedule_expression = "cron(17 3 * * ? *)"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_ecs_cluster.main.arn
    role_arn = aws_iam_role.scheduler[0].arn
    retry_policy {
      maximum_retry_attempts = 3
    }
    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.renew_token[0].arn_without_revision
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = aws_subnet.app[*].id
        security_groups  = [aws_security_group.platform.id]
        assign_public_ip = false
      }
    }
  }
}
