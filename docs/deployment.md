# Deploying Astra Migrate into a customer's own cloud

Story E01.F1.S3. Choices and their reasons: [ADR 0016](adr/0016-customer-cloud-deployment.md).

This guide is for the platform administrator who installs Astra Migrate in a customer's own **Azure subscription**
(`infra/azure`, Bicep) or **AWS account** (`infra/aws`, Terraform). All data — the control database, every tenant
database, secrets and keys, tenant files, logs and traces — stays in the customer's account, in the one region you
deploy to.

> **Status.** The templates compile and validate (`az bicep build`, `terraform validate`), the images build, and the
> whole bootstrap order below has been rehearsed with the real images on one machine (`tools/smoke/rehearse.py`).
> No deployment into a real Azure subscription or AWS account has been run yet. Treat the first customer
> installation as the end-to-end test of the templates, and record what you change.

## What gets deployed

| | Azure | AWS |
|---|---|---|
| Network | VNet: apps subnet (Container Apps), private-endpoint subnet; private DNS zones | VPC over 2–3 zones: public (load balancer, NAT), app, data subnets; VPC endpoints for AWS APIs; flow logs |
| API, worker | Container Apps (internal only) | ECS Fargate services (private subnets) |
| Web app (entry point, proxies `/api/`) | Container App with the only ingress | ECS Fargate behind an Application Load Balancer (TLS 1.2+, your ACM certificate) |
| Migrations, bootstrap | Container Apps jobs | ECS task definitions (`aws ecs run-task`) |
| PostgreSQL 17 + pgvector | Flexible Server, private endpoint, TLS enforced, zone-redundant HA | RDS, data subnets, `rds.force_ssl`, Multi-AZ |
| Secrets and keys | OpenBao container on PostgreSQL storage, auto-unsealed with a Key Vault key; Key Vault for bootstrap secrets | OpenBao on Fargate, PostgreSQL storage, auto-unsealed with a KMS key; Secrets Manager |
| Tenant files (`ASTRA_DATA_DIR`) | Azure Files (private endpoint) | EFS (encrypted, access point) |
| Logs and traces | Log Analytics; App Insights via an OpenTelemetry Collector | CloudWatch Logs (KMS); traces to an OTLP endpoint you supply |
| Encryption at rest | Platform-managed keys (Key Vault HSM key for OpenBao) | Customer-managed KMS keys |

Users sign in with the **customer's OIDC provider** (Microsoft Entra ID or Okta). Keycloak is not deployed.

## Prerequisites

- An Azure subscription with Owner (or Contributor + User Access Administrator) on the target resource group, the
  Azure CLI 2.60+ with Bicep; or an AWS account with administrator rights for the deployment, Terraform 1.6+ and
  the AWS CLI v2, an S3 bucket (and lock table) for Terraform state, encrypted.
- A container registry in the customer's account (Azure Container Registry / Amazon ECR) holding the two images,
  and a copy of the pinned OpenBao image (`openbao/openbao:2.1.0@sha256:7de07aa6…`) if tasks must not pull from
  Docker Hub.
- A host name for the app (AWS: with an ACM certificate in the same region; Azure: optional custom domain).
- Two registrations in the customer's identity provider:
  - **API** — the audience the API checks (`oidcAudience` / `oidc_audience`). Entra ID: an app registration that
    exposes an API (`api://…`), access tokens version 2 (`requestedAccessTokenVersion: 2`) so `iss` is the
    `…/v2.0` issuer. Okta: a custom authorization server whose audience is that value.
  - **Web app** — a public SPA client using authorization code + PKCE, redirect URI `https://<host>/auth/callback`,
    post-logout redirect `https://<host>/sign-in`, permitted to request the API scope. Tokens must carry `email`
    (or `preferred_username` with the e-mail address) and `email_verified`; multi-factor sign-in must show in `amr`
    (`mfa` for Entra ID) for tenants that require it.
- The e-mail address of the first platform administrator (`bootstrapAdminEmails`).
- For the rehearsal and the tests: Python 3.13 and the platform environment (`cd platform && py -3.13 -m uv sync`).

## 1. Build and publish the images

From the repository root:

```
docker build -f infra/docker/api.Dockerfile -t <registry>/astra-migrate-api:<version> .
docker build -f infra/docker/web.Dockerfile -t <registry>/astra-migrate-web:<version> .
docker push <registry>/astra-migrate-api:<version>
docker push <registry>/astra-migrate-web:<version>
```

The API image runs as uid 10001 and has four roles: `api`, `worker`, `migrate`, `bootstrap <database|openbao|
renew-token>`. The web image runs unprivileged nginx on port 8080; its sign-in settings are filled in when the
container starts (`ASTRA_OIDC_AUTHORITY`, `ASTRA_OIDC_CLIENT_ID`, optional `ASTRA_OIDC_REDIRECT_URI`,
`ASTRA_OIDC_MFA_ACR_VALUES`) and it proxies `/api/` to `ASTRA_API_UPSTREAM`. It refuses to start with a missing or
malformed setting.

## 2. Rehearse locally (optional, recommended before the first customer)

```
py -3.13 tools/smoke/rehearse.py
```

Runs the whole sequence below on a private Docker network with the images tagged `:dev` (no TLS, Shamir unseal,
secrets in a temporary directory) and finishes with the smoke test and the remote security tests. `--keep` leaves
it running at `http://localhost:18088`.

## 3. Azure

### Parameters
Copy `infra/azure/main.example.bicepparam` and fill it in. The five database passwords are read from environment
variables at deployment time and written into Key Vault through Azure Resource Manager (the vault's data plane is
never opened to the network). Generate them once and keep them in the customer's own secret manager:

```
export ASTRA_PG_ADMIN_PASSWORD=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
# … likewise ASTRA_CONTROL_OWNER_PASSWORD, ASTRA_CONTROL_APP_PASSWORD, ASTRA_PROVISIONER_PASSWORD, ASTRA_OPENBAO_DB_PASSWORD
```

Main parameters: `apiImage`, `webImage`, `registryServer`, `registryResourceId` (the apps' identities get AcrPull),
`oidcIssuers`, `oidcAudience`, `webOidcAuthority`, `webOidcClientId`, `bootstrapAdminEmails`, `regionCode`,
`regionJurisdiction`, `modelEndpoints`, `publicIngress` (false: internal environment, users come over the
customer's network), `allowedIngressCidrs`, `postgresHighAvailability`, `openbaoSeal`.

### Bootstrap order
```
az group create -n <rg> -l <region>
# 1. Infrastructure, OpenBao and bootstrap jobs (deployPlatform = false)
az deployment group create -g <rg> -f infra/azure/main.bicep -p <your>.bicepparam
# 2. Database roles, databases, pgvector
az containerapp job start -g <rg> -n astra-bootstrap-db
# 3. OpenBao: initialise, engines, policy, API token (written to Key Vault)
az containerapp job start -g <rg> -n astra-bootstrap-bao
#    follow each with: az containerapp job execution list -g <rg> -n <job> -o table   (status Succeeded)
#    logs: az monitor log-analytics query, or the job's "Execution history" in the portal
# 4. Platform (deployPlatform = true)
az deployment group create -g <rg> -f infra/azure/main.bicep -p <your>.bicepparam -p deployPlatform=true
# 5. Control-database migrations (again after every platform upgrade, before the new API revision takes traffic)
az containerapp job start -g <rg> -n astra-migrate
```
The API, worker and web app start with step 4; until step 5 has run the API answers health checks but its control
database is empty. Then:

6. **OpenBao recovery keys.** Key Vault secret `openbao-init` holds the recovery keys and the initial root token.
   Hand each key share to its custodian, revoke the root token (`bao token revoke`), then delete the secret
   (`az keyvault secret delete` + purge). Re-running the bootstrap later needs a root token generated by the key
   custodians (`bao operator generate-root`), passed as `ASTRA_BOOTSTRAP_BAO_TOKEN`.
7. **Identity.** Add `https://<web app host>/auth/callback` to the web app registration (the deployment output
   `webUrl` gives the host; for a custom domain, bind it with `az containerapp hostname add` and a managed or Key
   Vault certificate first).
8. **Smoke test** and **security tests** (sections 5 and 6).

The token-renewal job (`astra-renew-token`) runs daily at 03:17 UTC; the API's OpenBao token expires after 32 days
without renewal, so alert on its failures.

## 4. AWS

### Parameters
Copy `infra/aws/terraform.tfvars.example` to `terraform.tfvars` (gitignored). Database passwords are generated by
Terraform (`random_password`) and stored in Secrets Manager; the RDS master password is managed by RDS. They are
also in the Terraform state, so the state bucket must be encrypted and access-restricted. For `sslmode=verify-full`
to RDS, export the regional CA bundle: `export TF_VAR_db_ca_bundle_pem="$(cat <region>-bundle.pem)"` (from
`https://truststore.pki.rds.amazonaws.com/<region>/<region>-bundle.pem`); without it connections are encrypted
(`sslmode=require`) but the server is not authenticated.

### Bootstrap order
```
cd infra/aws
terraform init -backend-config="bucket=<state bucket>" -backend-config="key=astra/terraform.tfstate" \
               -backend-config="region=<region>" -backend-config="encrypt=true"
# 1. Infrastructure, OpenBao, bootstrap task (deploy_platform = false)
terraform apply
NET=$(terraform output -raw task_network_configuration); CL=$(terraform output -raw cluster_name)
TD=$(terraform output -raw bootstrap_task_definition)
# 2. Database roles, databases, pgvector
aws ecs run-task --cluster $CL --launch-type FARGATE --task-definition $TD --network-configuration "$NET"
# 3. OpenBao
aws ecs run-task --cluster $CL --launch-type FARGATE --task-definition $TD --network-configuration "$NET" \
  --overrides '{"containerOverrides":[{"name":"bootstrap","command":["bootstrap","openbao"]}]}'
#    wait: aws ecs wait tasks-stopped --cluster $CL --tasks <arn>; check exit code 0 with describe-tasks
#    logs: CloudWatch log group /astra/<prefix>/bootstrap
# 4. Platform
terraform apply -var deploy_platform=true
# 5. Migrations (again after every upgrade)
aws ecs run-task --cluster $CL --launch-type FARGATE --task-definition $(terraform output -raw migrate_task_definition) \
  --network-configuration "$NET"
```
Then point the DNS record of `app_hostname` at `load_balancer_dns_name`, handle the OpenBao recovery keys as in the
Azure step 6 (secret `openbao_init_secret_arn`), and run the smoke and security tests. An EventBridge schedule renews
the OpenBao token daily.

## 5. Smoke test

```
python tools/smoke/smoke.py https://<host> --oidc-issuer <issuer URL>
```

Checks TLS (https only, http redirects, TLS 1.1 refused, certificate valid for 14+ days), that the web app is served
with its sign-in settings filled in, `/api/v1/health` (version and every dependency: control database, OpenBao,
identity provider, the region's database server), the identity provider's discovery and keys, that API calls
without a token get 401, security headers, and CORS. Exit code 0 = all passed. Run it after every deployment.

## 6. Security tests (same as the shared service)

```
cd platform
ASTRA_REMOTE_BASE_URL=https://<host> ASTRA_REMOTE_OIDC_ISSUER=<issuer URL> \
ASTRA_REMOTE_TOKEN=<access token of any user> ASTRA_REMOTE_TOKEN_UNPRIVILEGED=<token of a user without audit rights> \
  .venv/bin/python -m pytest tests/remote --confcutdir=tests/remote -m remote -v
```

`tests/remote/test_remote_security.py` runs the HTTP-level checks of `tests/test_access.py` against the deployment:
missing, malformed, unsigned, expired, wrong-audience, wrong-key, untrusted-issuer and algorithm-confusion tokens
are refused with 401; a genuine token is accepted and the same token with a changed claim, a stripped signature or
an extended lifetime is refused; every operation in the OpenAPI document except health and the API description
refuses anonymous callers with 401 (the digital-worker telemetry endpoint, which takes its own worker token,
refuses an empty anonymous request with 422 before reading anything); a forged token reads no list; audit verification needs the permission (403 for a
signed-in user without it); CORS allows no foreign origin; security headers and CSP are present; http is
redirected; errors leak no internals. Tokens are optional — without them the tests that need them are skipped and
say so. Get a token for a test user from the identity provider (for example the browser's network tab after
signing in to the app). The tests write nothing except what a first sign-in writes (the token users' records
and their sign-in audit events); every other request is refused before it reaches any data.

The integration suite (`pytest -m integration`) still covers what cannot be tested from outside: tenant database
isolation, crypto-shredding, the write-once audit triggers and role scope rules. It runs in CI against the same
code.

## Upgrades
Push the new images, deploy the template with the new image tags (`apiImage`/`webImage`, `api_image`/`web_image`),
run the migrate job, then the smoke test. Migrations are written to be compatible with the previous API version
during the switch.

## Data residency
- Everything is created in the one region you deploy to; the regions file offers tenants only that region.
- Azure: geo-redundant backups are **off** by default (`postgresGeoRedundantBackup`), as they copy data to the paired
  region; Azure Files uses zone-redundant storage within the region. Log Analytics and Application Insights stay
  in the region of the workspace.
- AWS: RDS snapshots, EFS backups (AWS Backup) and logs stay in the region; nothing replicates cross-region.
- Outbound calls leave the network only to the customer's identity provider and to the model providers configured
  for the region (`modelEndpoints` / `model_endpoints`). With no model endpoint configured, no tenant data is sent
  to any model. A provider without a regional endpoint is marked `region_pinned: false`, and residency controls can
  block projects on that basis.

## What this does not cover (yet)
- **No real-cloud run.** The templates are validated and the sequence is rehearsed locally; the first customer
  installation is the first full run.
- **Key Vault / KMS as the secret store.** OpenBao remains the secret store and key service (single replica,
  periodic token renewed by a schedule) until a cloud implementation of `SecretStore` and `KeyService` exists.
- **Azure specifics not proven:** Key Vault references from Container Apps to a vault with public access disabled
  (works when the environment's VNet resolves the vault privately, per Microsoft Q&A; not documented),
  OpenBao's `azurekeyvault` seal with a Container Apps managed identity (the wrapper uses the Azure SDK's managed
  identity credential, which supports the Container Apps identity endpoint; set `openbaoSeal = 'shamir'` to fall
  back to manual unsealing), and the internal app-to-app hops over plain HTTP inside the environment (peer traffic
  encryption enabled).
- **TLS between services on AWS** (web → API → OpenBao) is plain HTTP inside private subnets, restricted by
  security groups; OpenBao's connection to RDS is `sslmode=require` (not verified).
- **Traces on AWS** need an OTLP endpoint you provide (`otlp_endpoint`); without one they go only to the platform's
  own span store (the time-and-cost dashboard still works).
- **Custom domains on Azure** and a **web application firewall** in front of either cloud are left to the
  customer's standard (Application Gateway / Front Door, AWS WAF).
- **Per-tenant compute isolation** (ADR 0001: tenant jobs in separate jobs with per-tenant identities) is not
  built; tenant jobs run in the shared worker service.
- The API sets no security headers itself; they come from the web tier, which is the only way in.
