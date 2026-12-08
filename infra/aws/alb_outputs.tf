# ------------------------------------------------------------------------------------------------ load balancer
# Only the web tier is behind the load balancer; the web tier proxies /api/ to the API, so every response passes
# through the same security headers.
resource "aws_lb" "main" {
  name                       = "${local.name}-alb"
  load_balancer_type         = "application"
  internal                   = var.internal_load_balancer
  subnets                    = var.internal_load_balancer ? aws_subnet.app[*].id : aws_subnet.public[*].id
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  enable_deletion_protection = true
  idle_timeout               = 310 # longer than the web tier's 300 s proxy timeout

  dynamic "access_logs" {
    for_each = var.alb_access_logs_bucket == "" ? [] : [1]
    content {
      bucket  = var.alb_access_logs_bucket
      prefix  = local.name
      enabled = true
    }
  }
}

resource "aws_lb_target_group" "web" {
  name                 = "${local.name}-web"
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.main.id
  deregistration_delay = 30
  health_check {
    path                = "/healthz"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

resource "aws_lb_listener" "http_redirect" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"
  default_action {
    type = "redirect"
    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

# ------------------------------------------------------------------------------------------------ outputs
output "app_url" {
  description = "Open this once the DNS record for app_hostname points at load_balancer_dns_name."
  value       = "https://${var.app_hostname}"
}

output "load_balancer_dns_name" {
  value = aws_lb.main.dns_name
}

output "cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "db_endpoint" {
  value = aws_db_instance.main.address
}

output "task_network_configuration" {
  description = "--network-configuration value for aws ecs run-task (bootstrap and migrate tasks)."
  value       = "awsvpcConfiguration={subnets=[${join(",", aws_subnet.app[*].id)}],securityGroups=[${aws_security_group.platform.id}],assignPublicIp=DISABLED}"
}

output "bootstrap_task_definition" {
  value = aws_ecs_task_definition.bootstrap.family
}

output "migrate_task_definition" {
  value = var.deploy_platform ? aws_ecs_task_definition.migrate[0].family : ""
}

output "openbao_init_secret_arn" {
  description = "Holds the OpenBao recovery keys and root token after bootstrap: hand them to their custodians, then delete it."
  value       = aws_secretsmanager_secret.bootstrap["openbao-init"].arn
}
