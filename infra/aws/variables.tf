# ------------------------------------------------------------------------------------------------ general
variable "region" {
  description = "AWS region for every resource. Customer data stays in this region (see data residency notes)."
  type        = string
}

variable "name_prefix" {
  description = "Short prefix for resource names: lowercase letters, digits and hyphens."
  type        = string
  default     = "astra"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,15}$", var.name_prefix))
    error_message = "name_prefix: 3-16 characters, lowercase letters, digits and hyphens, starting with a letter."
  }
}

variable "tags" {
  description = "Extra tags for every resource."
  type        = map(string)
  default     = {}
}

variable "deploy_platform" {
  description = "Second pass: deploy the API, worker and web services, the migrate task and token renewal."
  type        = bool
  default     = false
}

variable "platform_version" {
  description = "Platform version reported by the API (ASTRA_VERSION)."
  type        = string
  default     = "0.1.0"
}

variable "environment_name" {
  description = "Deployment environment name reported in traces (ASTRA_ENVIRONMENT)."
  type        = string
  default     = "production"
}

# ------------------------------------------------------------------------------------------------ images
variable "api_image" {
  description = "API image (also runs the worker, migrate and bootstrap roles), e.g. <account>.dkr.ecr.<region>.amazonaws.com/astra-migrate-api:0.1.0"
  type        = string
}

variable "web_image" {
  description = "Web image, e.g. <account>.dkr.ecr.<region>.amazonaws.com/astra-migrate-web:0.1.0"
  type        = string
}

variable "openbao_image" {
  description = "OpenBao server image, pinned by digest (keep in step with infra/local/compose.yaml). Mirror it to ECR for private-only pulls."
  type        = string
  default     = "openbao/openbao:2.1.0@sha256:7de07aa6df3937d44c96c2d65c188b2d4a70546f2a764ad4510301305af6a223"
}

variable "cpu_architecture" {
  description = "Fargate CPU architecture of the images (X86_64 or ARM64)."
  type        = string
  default     = "X86_64"
}

# ------------------------------------------------------------------------------------------------ network
variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}

variable "az_count" {
  description = "Availability zones to spread over (2 or 3)."
  type        = number
  default     = 2
}

variable "single_nat_gateway" {
  description = "One NAT gateway for all zones (cheaper, not zone-resilient)."
  type        = bool
  default     = false
}

variable "internal_load_balancer" {
  description = "true: the load balancer has no public address; users reach the app over the customer's network."
  type        = bool
  default     = false
}

variable "allowed_ingress_cidrs" {
  description = "Source ranges allowed to reach the load balancer."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "certificate_arn" {
  description = "ACM certificate for the app's host name (HTTPS listener)."
  type        = string
}

variable "app_hostname" {
  description = "Host name users open (covered by certificate_arn); point its DNS record at the load balancer."
  type        = string
}

variable "alb_access_logs_bucket" {
  description = "Existing S3 bucket for load balancer access logs (empty: off)."
  type        = string
  default     = ""
}

# ------------------------------------------------------------------------------------------------ identity
variable "oidc_issuers" {
  description = "Comma-separated OIDC issuer URLs the API trusts, exactly as in the tokens' iss claim."
  type        = string
}

variable "oidc_audience" {
  type    = string
  default = "astra-api"
}

variable "oidc_mfa_amr_values" {
  type    = string
  default = "mfa,otp,hwk,swk,fido"
}

variable "web_oidc_authority" {
  description = "Authority the browser signs in with."
  type        = string
}

variable "web_oidc_client_id" {
  description = "Client id of the web app's public (SPA, PKCE) registration."
  type        = string
}

variable "web_oidc_mfa_acr_values" {
  type    = string
  default = ""
}

variable "bootstrap_admin_emails" {
  description = "Comma-separated e-mail addresses that become platform administrators on first sign-in."
  type        = string
}

# ------------------------------------------------------------------------------------------------ region and models
variable "region_code" {
  description = "Hosting region code offered to tenants (default: the AWS region)."
  type        = string
  default     = ""
}

variable "region_display_name" {
  type    = string
  default = ""
}

variable "region_jurisdiction" {
  description = "Legal jurisdiction of the region (for example eu, us, uk)."
  type        = string
}

variable "model_endpoints" {
  description = "Model endpoints serving tenants in this region, as in infra/local/regions.yaml."
  type        = map(object({ base_url = optional(string), region_pinned = bool }))
  default     = {}
}

variable "otlp_endpoint" {
  description = "OTLP/HTTP collector base URL for traces (empty: traces go only to the platform's own span store)."
  type        = string
  default     = ""
}

# ------------------------------------------------------------------------------------------------ database
variable "db_instance_class" {
  type    = string
  default = "db.m7g.large"
}

variable "db_allocated_storage_gb" {
  type    = number
  default = 100
}

variable "db_max_allocated_storage_gb" {
  type    = number
  default = 1000
}

variable "db_multi_az" {
  type    = bool
  default = true
}

variable "db_backup_retention_days" {
  type    = number
  default = 35
}

variable "db_ca_bundle_pem" {
  description = "PEM of the RDS regional CA bundle (https://truststore.pki.rds.amazonaws.com/<region>/<region>-bundle.pem). Set: connections use sslmode=verify-full. Empty: sslmode=require (encrypted, server not authenticated)."
  type        = string
  default     = ""
}

# ------------------------------------------------------------------------------------------------ scale
variable "api_desired_count" {
  type    = number
  default = 2
}

variable "worker_desired_count" {
  type    = number
  default = 2
}

variable "worker_threads" {
  type    = number
  default = 2
}

variable "web_desired_count" {
  type    = number
  default = 2
}

variable "log_retention_days" {
  type    = number
  default = 365
}

variable "enable_execute_command" {
  description = "Allow ECS Exec into the containers (operator break-glass). Every session is logged."
  type        = bool
  default     = false
}
