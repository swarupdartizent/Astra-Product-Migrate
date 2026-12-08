// Example parameters for infra/azure/main.bicep. Copy to a file outside the repository (or keep the copy free of
// secrets, as this one is): every password is read from an environment variable at deployment time.
//
//   Generate the passwords once and keep them in your own secret manager, e.g.
//     export ASTRA_PG_ADMIN_PASSWORD=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
//   then: az deployment group create -g <rg> -f infra/azure/main.bicep -p <your copy>.bicepparam
using './main.bicep'

param namePrefix = 'astra'
param environmentName = 'production'
param platformVersion = '0.1.0'

// Pass 1: false. Run the bootstrap jobs, then deploy again with true.
param deployPlatform = false

param apiImage = 'myregistry.azurecr.io/astra-migrate-api:0.1.0'
param webImage = 'myregistry.azurecr.io/astra-migrate-web:0.1.0'
param registryServer = 'myregistry.azurecr.io'
param registryResourceId = '/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-registry/providers/Microsoft.ContainerRegistry/registries/myregistry'

param publicIngress = true
param allowedIngressCidrs = []

// Microsoft Entra ID: v2.0 issuer of the customer's tenant. The API app registration exposes the audience
// (api://astra-api or its client id); the web app registration is a SPA with redirect URI <web url>/auth/callback.
param oidcIssuers = 'https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0'
param oidcAudience = 'api://astra-api'
param webOidcAuthority = 'https://login.microsoftonline.com/00000000-0000-0000-0000-000000000000/v2.0'
param webOidcClientId = '00000000-0000-0000-0000-000000000000'
param webOidcMfaAcrValues = ''
param bootstrapAdminEmails = 'platform.admin@customer.example'

param regionCode = 'westeurope'
param regionName = 'West Europe'
param regionJurisdiction = 'eu'
param modelEndpoints = {}

param postgresAdminLogin = 'astraadmin'
param postgresAdminPassword = readEnvironmentVariable('ASTRA_PG_ADMIN_PASSWORD')
param controlOwnerPassword = readEnvironmentVariable('ASTRA_CONTROL_OWNER_PASSWORD')
param controlAppPassword = readEnvironmentVariable('ASTRA_CONTROL_APP_PASSWORD')
param provisionerPassword = readEnvironmentVariable('ASTRA_PROVISIONER_PASSWORD')
param openbaoDbPassword = readEnvironmentVariable('ASTRA_OPENBAO_DB_PASSWORD')
param postgresHighAvailability = 'ZoneRedundant'
param postgresGeoRedundantBackup = 'Disabled'

param openbaoSeal = 'azurekeyvault'
