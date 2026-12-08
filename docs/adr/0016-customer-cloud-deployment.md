# ADR 0016: Deployment into a customer's own cloud account

Status: accepted (8 Dec 2026) · Story: E01.F1.S3

## Context
Regulated customers want the whole platform, and so all of their data, inside their own Azure subscription or AWS
account. The platform runs today as a local stack (`infra/local`): PostgreSQL 17 with pgvector, OpenBao for secrets
and per-tenant keys, an OIDC provider, the FastAPI API with its job workers, and the React web app. A customer
deployment must be repeatable from code, must keep data in one cloud region, and must pass the same HTTP security
checks as the shared service.

## Decision
- **Same images everywhere.** One API image runs four roles chosen by its first argument (`api`, `worker`,
  `migrate`, `bootstrap`); one web image serves the static build behind unprivileged nginx and reverse-proxies
  `/api/` to the API, so the browser sees a single origin (the app calls same-origin `/api/v1`) and every response,
  API included, carries the same security headers and Content Security Policy. Images are non-root, pinned by
  digest, and run with read-only root file systems where the cloud supports it (AWS); `/tmp` and `/data` are the only
  writable paths. Settings the web app reads at build time (OIDC authority and client id) are built as placeholders
  and filled in at container start, so a customer never rebuilds an image.
- **Infrastructure as code: Bicep for Azure, Terraform for AWS.** Bicep is Azure's native language (no state file,
  what Azure customers' platform teams review); Terraform is the most common choice for AWS (CloudFormation was the
  alternative). Both templates have the same shape and two passes (`deployPlatform` / `deploy_platform`): first the
  network, data services, OpenBao and the bootstrap jobs; then, once bootstrap has written the OpenBao token, the API,
  worker, web app and the migrate job.
- **Azure mapping:** Container Apps (workload-profile environment in the customer VNet, peer traffic encrypted;
  only the web app has ingress beyond the environment, and none from the internet when `publicIngress = false`),
  Azure Database for PostgreSQL Flexible Server 17 behind a private endpoint with `VECTOR` allow-listed and TLS
  enforced, Key Vault (RBAC, purge protection, private endpoint) holding the bootstrap secrets as Container Apps
  Key Vault references read with user-assigned managed identities, Azure Files (private endpoint) for tenant
  blueprint repositories, Log Analytics and Application Insights (an OpenTelemetry Collector forwards the platform's
  OTLP traces).
- **AWS mapping:** ECS on Fargate in private subnets, RDS for PostgreSQL 17 (pgvector, `rds.force_ssl`, Multi-AZ,
  master password managed by RDS), Secrets Manager, EFS with an access point for the data directory, an Application
  Load Balancer with TLS 1.2/1.3 and an ACM certificate supplied by the customer, CloudWatch Logs, one
  customer-managed KMS key for everything at rest and a second one that only OpenBao may use. Services find each
  other through Cloud Map private DNS so that one-off tasks resolve them too.
- **OpenBao stays, as a container, until a cloud `SecretStore`/`KeyService` exists.** The platform talks to a
  Vault-compatible API (`astra_migrate/vault.py`); no Key Vault or KMS implementation of those interfaces exists yet,
  and pretending otherwise would break tenant keys and signing. OpenBao runs as a single replica whose storage is the
  managed PostgreSQL server (its `postgresql` backend, database `astra_openbao`), so it inherits the server's
  encryption, backups and high availability instead of needing a network file system. It unseals itself with a key
  in the cloud key service (Key Vault key with managed identity on Azure, KMS on AWS); Shamir unsealing remains an
  option on Azure. The bootstrap job initialises it, writes the recovery keys and root token to the cloud secret
  store for the customer's key custodians to take and delete, mounts the engines, writes the same least-privilege
  `astra-api` policy as `tools/dev.py`, and issues a periodic API token that a scheduled job renews daily.
- **Identity is the customer's OIDC provider** (Microsoft Entra ID or Okta), configured by issuer, audience and the
  web app's public client id. Keycloak is not deployed.
- **Database roles are created by a bootstrap job, not by the API.** The managed server's administrator (CREATEROLE
  and CREATEDB, not superuser) creates the same roles as the local stack: `astra_control_owner` (migrations),
  `astra_control_app` (runtime), `astra_provisioner` (CREATEDB, CREATEROLE: creates one database and role per tenant
  at runtime, ADR 0001) and `astra_openbao`. The administrator password is used by nothing else.
- **One region per deployment.** The regions file is generated from template parameters (one region whose tenant
  database server is the deployment's server) and passed to the containers as `ASTRA_REGIONS_YAML`.
- **Verification:** `tools/smoke/smoke.py` (is it up and locked down) and `platform/tests/remote` (the HTTP-level
  security tests, run against the deployment's URL).

## Consequences
- A customer runs two IaC passes, three one-off jobs and two test commands (docs/deployment.md); nothing needs
  access to the private network except those jobs.
- The OpenBao container is a single replica: a restart makes secrets and tenant keys unavailable for the seconds it
  takes to start and auto-unseal. Replacing it with a Key Vault / KMS implementation of `SecretStore` and
  `KeyService` (and cloud auth methods instead of a periodic token) is the follow-up.
- Traffic between services inside the private network is plain HTTP on AWS (limited by security groups) and
  envoy-encrypted on Azure; TLS between services on AWS would need an internal CA.
- Generated database passwords sit in Terraform state on AWS: the state backend must be encrypted and restricted.
