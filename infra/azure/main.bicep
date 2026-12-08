// Astra Migrate in a customer's own Azure subscription (E01.F1.S3). See docs/deployment.md for the full procedure
// and docs/adr/0016-customer-cloud-deployment.md for the choices made here.
//
// Two passes over the same template:
//   1. deployPlatform = false: network, monitoring, Key Vault, PostgreSQL, file storage, the Container Apps
//      environment, OpenBao and the bootstrap jobs. Then run the bootstrap jobs (database, openbao).
//   2. deployPlatform = true: adds the API, worker, web app, the migrate job and the token-renewal schedule.
//      The second pass needs the OpenBao token that the bootstrap job wrote to Key Vault.
//
// Nothing is reachable from the internet except the web app's ingress (and that only when publicIngress = true).
targetScope = 'resourceGroup'

// ------------------------------------------------------------------------------------------------ parameters
@description('Short prefix for resource names: lowercase letters, digits and hyphens.')
@minLength(3)
@maxLength(16)
param namePrefix string = 'astra'

@description('Azure region for every resource. Customer data stays in this region (see data residency notes).')
param location string = resourceGroup().location

@description('Tags applied to every resource.')
param tags object = {}

@description('Second pass: deploy the API, worker, web app, migrate job and token renewal.')
param deployPlatform bool = false

@description('Platform version reported by the API (ASTRA_VERSION).')
param platformVersion string = '0.1.0'

@description('Deployment environment name reported in traces (ASTRA_ENVIRONMENT).')
param environmentName string = 'production'

// Images
@description('API image (also runs the worker, migrate and bootstrap roles), e.g. myregistry.azurecr.io/astra-migrate-api:0.1.0')
param apiImage string

@description('Web image, e.g. myregistry.azurecr.io/astra-migrate-web:0.1.0')
param webImage string

@description('OpenBao server image. Pinned by digest; keep in step with infra/local/compose.yaml.')
param openbaoImage string = 'openbao/openbao:2.1.0@sha256:7de07aa6df3937d44c96c2d65c188b2d4a70546f2a764ad4510301305af6a223'

@description('OpenTelemetry Collector (contrib) image that forwards traces to Application Insights.')
param otelCollectorImage string = 'otel/opentelemetry-collector-contrib:0.116.1'

@description('Login server of the registry holding the images (empty: public images, no registry credentials).')
param registryServer string = ''

@description('Resource id of that registry when it is an Azure Container Registry: the apps\' identities get AcrPull.')
param registryResourceId string = ''

// Network
@description('Address space of the deployment\'s virtual network.')
param vnetAddressPrefix string = '10.40.0.0/16'

@description('Subnet for the Container Apps environment (at least /27; /23 recommended).')
param appsSubnetPrefix string = '10.40.0.0/23'

@description('Subnet for private endpoints (Key Vault, PostgreSQL, Storage).')
param privateEndpointSubnetPrefix string = '10.40.2.0/24'

@description('true: the web app has a public endpoint. false: the environment is internal and users reach the app over the customer\'s own network (VPN, ExpressRoute, Application Gateway).')
param publicIngress bool = true

@description('Source address ranges (CIDR) allowed to reach the web app. Empty: any.')
param allowedIngressCidrs array = []

@description('Spread the Container Apps environment over availability zones (needs a /23 or larger subnet).')
param zoneRedundant bool = false

// Identity (customer OIDC provider: Microsoft Entra ID or Okta)
@description('Comma-separated OIDC issuer URLs the API trusts, exactly as they appear in the tokens\' iss claim.')
param oidcIssuers string

@description('Audience the API requires in access tokens.')
param oidcAudience string = 'astra-api'

@description('amr values that count as multi-factor sign-in.')
param oidcMfaAmrValues string = 'mfa,otp,hwk,swk,fido'

@description('Authority the browser signs in with (usually the same issuer).')
param webOidcAuthority string

@description('Client id of the web app\'s public (SPA, PKCE) registration.')
param webOidcClientId string

@description('acr_values requested on step-up sign-in (optional).')
param webOidcMfaAcrValues string = ''

@description('Comma-separated e-mail addresses that become platform administrators on first sign-in.')
param bootstrapAdminEmails string

// Region and models
@description('Hosting region code offered to tenants (usually the Azure region name).')
param regionCode string = location

@description('Display name of the hosting region.')
param regionName string = location

@description('Legal jurisdiction of the region (for example eu, us, uk).')
param regionJurisdiction string

@description('Model endpoints serving tenants in this region, as in infra/local/regions.yaml (provider kind -> {base_url, region_pinned}). Empty: no model provider may serve this region.')
param modelEndpoints object = {}

// PostgreSQL
@description('PostgreSQL administrator login (not a reserved name such as postgres or admin).')
param postgresAdminLogin string = 'astraadmin'

@secure()
@description('PostgreSQL administrator password (only the bootstrap job uses it).')
param postgresAdminPassword string

@secure()
@description('Password of astra_control_owner (runs migrations).')
param controlOwnerPassword string

@secure()
@description('Password of astra_control_app (the running platform).')
param controlAppPassword string

@secure()
@description('Password of astra_provisioner (creates tenant databases and roles).')
param provisionerPassword string

@secure()
@description('Password of astra_openbao (OpenBao storage).')
param openbaoDbPassword string

@description('Compute SKU of the PostgreSQL server.')
param postgresSkuName string = 'Standard_D2ds_v5'

@allowed(['Burstable', 'GeneralPurpose', 'MemoryOptimized'])
param postgresSkuTier string = 'GeneralPurpose'

@description('Storage size in GiB (grows automatically).')
param postgresStorageGb int = 128

@allowed(['Disabled', 'ZoneRedundant', 'SameZone'])
param postgresHighAvailability string = 'ZoneRedundant'

@minValue(7)
@maxValue(35)
param postgresBackupRetentionDays int = 35

@description('Geo-redundant backups copy data to the paired region. Disabled by default for data residency.')
@allowed(['Disabled', 'Enabled'])
param postgresGeoRedundantBackup string = 'Disabled'

// OpenBao
@description('azurekeyvault: OpenBao unseals itself with a Key Vault key. shamir: operators unseal it after every restart.')
@allowed(['azurekeyvault', 'shamir'])
param openbaoSeal string = 'azurekeyvault'

// Scale
param apiMinReplicas int = 2
param apiMaxReplicas int = 6
param workerReplicas int = 2
@description('Job worker threads in each worker replica.')
param workerThreads int = 2
param webMinReplicas int = 2
param webMaxReplicas int = 4

@description('Days Log Analytics keeps logs.')
param logRetentionDays int = 90

// ------------------------------------------------------------------------------------------------ names
var suffix = uniqueString(resourceGroup().id)
var kvName = '${take(namePrefix, 12)}-kv-${take(suffix, 8)}'
var storageName = toLower('${take(replace(namePrefix, '-', ''), 10)}${take(suffix, 12)}')
var pgName = '${namePrefix}-pg-${suffix}'
var envName = '${namePrefix}-env'
var appNames = {
  api: '${namePrefix}-api'
  worker: '${namePrefix}-worker'
  web: '${namePrefix}-web'
  openbao: '${namePrefix}-openbao'
  otel: '${namePrefix}-otel'
  migrate: '${namePrefix}-migrate'
  bootstrapDb: '${namePrefix}-bootstrap-db'
  bootstrapBao: '${namePrefix}-bootstrap-bao'
  renewToken: '${namePrefix}-renew-token'
}
var pgFqdn = '${pgName}.postgres.database.azure.com'
var dataShareName = 'astra-data'
var envStorageName = 'astra-data'
// libpq (psycopg) verifies the server certificate against the image's CA bundle (Azure's roots are public CAs).
var pgTlsEnv = [
  { name: 'PGSSLMODE', value: 'verify-full' }
  { name: 'PGSSLROOTCERT', value: '/etc/ssl/certs/ca-certificates.crt' }
]
var roles = {
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  kvSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  kvCryptoUser: '12338af0-0e69-4776-bea7-57ae8d297424'
}

// ------------------------------------------------------------------------------------------------ network
resource nsgApps 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${namePrefix}-nsg-apps'
  location: location
  tags: tags
}

resource nsgPe 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${namePrefix}-nsg-pe'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'allow-vnet-inbound'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourceAddressPrefix: 'VirtualNetwork'
          sourcePortRange: '*'
          destinationAddressPrefix: 'VirtualNetwork'
          destinationPortRange: '*'
        }
      }
      {
        name: 'deny-all-inbound'
        properties: {
          priority: 4000
          direction: 'Inbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: '*'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '*'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${namePrefix}-vnet'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [vnetAddressPrefix] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: appsSubnetPrefix
          networkSecurityGroup: { id: nsgApps.id }
          delegations: [{ name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'private-endpoints'
        properties: {
          addressPrefix: privateEndpointSubnetPrefix
          networkSecurityGroup: { id: nsgPe.id }
          privateEndpointNetworkPolicies: 'Enabled'
        }
      }
    ]
  }
}

var appsSubnetId = '${vnet.id}/subnets/apps'
var peSubnetId = '${vnet.id}/subnets/private-endpoints'

// Private DNS zones (Azure public cloud names) linked to the VNet so the services' public names resolve privately.
var dnsZones = {
  vault: 'privatelink.vaultcore.azure.net'
  postgres: 'privatelink.postgres.database.azure.com'
  file: 'privatelink.file.${environment().suffixes.storage}'
}

resource zones 'Microsoft.Network/privateDnsZones@2024-06-01' = [for z in items(dnsZones): {
  name: z.value
  location: 'global'
  tags: tags
}]

resource zoneLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [for (z, i) in items(dnsZones): {
  parent: zones[i]
  name: '${namePrefix}-vnet-link'
  location: 'global'
  tags: tags
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}]

// ------------------------------------------------------------------------------------------------ monitoring
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${namePrefix}-logs'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: logRetentionDays
    features: { enableLogAccessUsingOnlyResourcePermissions: true }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${namePrefix}-appi'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logs.id
    DisableLocalAuth: false
    IngestionMode: 'LogAnalytics'
  }
}

// ------------------------------------------------------------------------------------------------ identities
resource idPlatform 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-id-platform'
  location: location
  tags: tags
}

resource idOpenbao 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-id-openbao'
  location: location
  tags: tags
}

resource idBootstrap 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-id-bootstrap'
  location: location
  tags: tags
}

var registryRg = empty(registryResourceId) ? resourceGroup().name : split(registryResourceId, '/')[4]
var registrySub = empty(registryResourceId) ? subscription().subscriptionId : split(registryResourceId, '/')[2]
var registryName = empty(registryResourceId) ? '' : last(split(registryResourceId, '/'))

module acrPullPlatform 'modules/acr-pull.bicep' = if (!empty(registryResourceId)) {
  name: 'acr-pull-platform'
  scope: resourceGroup(registrySub, registryRg)
  params: { registryName: registryName, principalId: idPlatform.properties.principalId }
}

module acrPullOpenbao 'modules/acr-pull.bicep' = if (!empty(registryResourceId)) {
  name: 'acr-pull-openbao'
  scope: resourceGroup(registrySub, registryRg)
  params: { registryName: registryName, principalId: idOpenbao.properties.principalId }
}

module acrPullBootstrap 'modules/acr-pull.bicep' = if (!empty(registryResourceId)) {
  name: 'acr-pull-bootstrap'
  scope: resourceGroup(registrySub, registryRg)
  params: { registryName: registryName, principalId: idBootstrap.properties.principalId }
}

// ------------------------------------------------------------------------------------------------ Key Vault
resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: kvName
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'premium' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
  }
}

// Bootstrap secrets: written through the control plane (ARM), so the vault's data plane stays private.
var controlDbUrl = 'postgresql+psycopg://astra_control_app:${uriComponent(controlAppPassword)}@${pgFqdn}:5432/astra_control'
var controlDbOwnerUrl = 'postgresql+psycopg://astra_control_owner:${uriComponent(controlOwnerPassword)}@${pgFqdn}:5432/astra_control'
var openbaoSealConfig = openbaoSeal == 'azurekeyvault'
  ? {
      azurekeyvault: {
        tenant_id: tenant().tenantId
        vault_name: kvName
        key_name: 'openbao-unseal'
        environment: 'AzurePublicCloud'
      }
    }
  : null
var openbaoConfig = union(
  {
    ui: false
    log_format: 'json'
    storage: {
      postgresql: {
        connection_url: 'postgres://astra_openbao:${uriComponent(openbaoDbPassword)}@${pgFqdn}:5432/astra_openbao?sslmode=verify-full'
        ha_enabled: 'true'
      }
    }
    listener: [{ tcp: { address: '0.0.0.0:8200', tls_disable: true } }]
    api_addr: 'http://${appNames.openbao}'
    cluster_addr: 'http://127.0.0.1:8201'
  },
  openbaoSealConfig == null ? {} : { seal: openbaoSealConfig }
)
var bootstrapSecrets = {
  'pg-admin-password': postgresAdminPassword
  'control-owner-password': controlOwnerPassword
  'control-app-password': controlAppPassword
  'provisioner-password': provisionerPassword
  'openbao-db-password': openbaoDbPassword
  'control-db-url': controlDbUrl
  'control-db-owner-url': controlDbOwnerUrl
  'openbao-config': string(openbaoConfig)
}

resource kvSecrets 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = [for s in items(bootstrapSecrets): {
  parent: kv
  name: s.key
  properties: {
    value: s.value
    contentType: 'text/plain'
  }
}]

resource unsealKey 'Microsoft.KeyVault/vaults/keys@2023-07-01' = if (openbaoSeal == 'azurekeyvault') {
  parent: kv
  name: 'openbao-unseal'
  properties: {
    kty: 'RSA-HSM'
    keySize: 3072
    keyOps: ['wrapKey', 'unwrapKey']
  }
}

resource kvPe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: '${namePrefix}-pe-kv'
  location: location
  tags: tags
  properties: {
    subnet: { id: peSubnetId }
    privateLinkServiceConnections: [{ name: 'kv', properties: { privateLinkServiceId: kv.id, groupIds: ['vault'] } }]
  }
}

resource kvPeDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: kvPe
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'vault', properties: { privateDnsZoneId: zones[0].id } }] }
}

resource raPlatformSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, idPlatform.id, roles.kvSecretsUser)
  scope: kv
  properties: {
    principalId: idPlatform.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser)
  }
}

resource raOpenbaoSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, idOpenbao.id, roles.kvSecretsUser)
  scope: kv
  properties: {
    principalId: idOpenbao.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser)
  }
}

resource raOpenbaoKey 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (openbaoSeal == 'azurekeyvault') {
  name: guid(kv.id, idOpenbao.id, roles.kvCryptoUser)
  scope: unsealKey
  properties: {
    principalId: idOpenbao.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvCryptoUser)
  }
}

resource raBootstrapSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, idBootstrap.id, roles.kvSecretsOfficer)
  scope: kv
  properties: {
    principalId: idBootstrap.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsOfficer)
  }
}

// ------------------------------------------------------------------------------------------------ PostgreSQL
resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: pgName
  location: location
  tags: tags
  sku: { name: postgresSkuName, tier: postgresSkuTier }
  properties: {
    version: '17'
    administratorLogin: postgresAdminLogin
    administratorLoginPassword: postgresAdminPassword
    authConfig: { passwordAuth: 'Enabled', activeDirectoryAuth: 'Disabled' }
    storage: { storageSizeGB: postgresStorageGb, autoGrow: 'Enabled' }
    backup: { backupRetentionDays: postgresBackupRetentionDays, geoRedundantBackup: postgresGeoRedundantBackup }
    highAvailability: { mode: postgresHighAvailability }
    network: { publicNetworkAccess: 'Disabled' }
  }
}

// Server parameters are applied one at a time (the service rejects concurrent changes).
resource pgExtensions 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: pg
  name: 'azure.extensions'
  properties: { value: 'VECTOR', source: 'user-override' }
}

resource pgSecureTransport 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: pg
  name: 'require_secure_transport'
  properties: { value: 'on', source: 'user-override' }
  dependsOn: [pgExtensions]
}

resource pgTlsMin 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: pg
  name: 'ssl_min_protocol_version'
  properties: { value: 'TLSv1.2', source: 'user-override' }
  dependsOn: [pgSecureTransport]
}

resource pgLogConnections 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: pg
  name: 'log_connections'
  properties: { value: 'on', source: 'user-override' }
  dependsOn: [pgTlsMin]
}

resource pgPe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: '${namePrefix}-pe-pg'
  location: location
  tags: tags
  properties: {
    subnet: { id: peSubnetId }
    privateLinkServiceConnections: [
      { name: 'pg', properties: { privateLinkServiceId: pg.id, groupIds: ['postgresqlServer'] } }
    ]
  }
}

resource pgPeDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pgPe
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'postgres', properties: { privateDnsZoneId: zones[1].id } }] }
}

resource pgDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: pg
  properties: {
    workspaceId: logs.id
    logs: [{ categoryGroup: 'allLogs', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

resource kvDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: kv
  properties: {
    workspaceId: logs.id
    logs: [{ categoryGroup: 'audit', enabled: true }]
    metrics: [{ category: 'AllMetrics', enabled: true }]
  }
}

// ------------------------------------------------------------------------------------------------ file storage
// Tenant blueprint repositories (ASTRA_DATA_DIR), shared by the API and the workers.
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_ZRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    // Container Apps mounts Azure Files with the account key.
    allowSharedKeyAccess: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
    encryption: {
      requireInfrastructureEncryption: true
      services: { file: { enabled: true, keyType: 'Account' }, blob: { enabled: true, keyType: 'Account' } }
      keySource: 'Microsoft.Storage'
    }
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    shareDeleteRetentionPolicy: { enabled: true, days: 30 }
    protocolSettings: {
      smb: {
        versions: 'SMB3.1.1'
        channelEncryption: 'AES-256-GCM'
        authenticationMethods: 'NTLMv2;Kerberos'
      }
    }
  }
}

resource dataShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: dataShareName
  properties: { shareQuota: 1024, enabledProtocols: 'SMB' }
}

resource storagePe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: '${namePrefix}-pe-file'
  location: location
  tags: tags
  properties: {
    subnet: { id: peSubnetId }
    privateLinkServiceConnections: [{ name: 'file', properties: { privateLinkServiceId: storage.id, groupIds: ['file'] } }]
  }
}

resource storagePeDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: storagePe
  name: 'default'
  properties: { privateDnsZoneConfigs: [{ name: 'file', properties: { privateDnsZoneId: zones[2].id } }] }
}

// ------------------------------------------------------------------------------------------------ Container Apps environment
resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  tags: tags
  properties: {
    vnetConfiguration: {
      infrastructureSubnetId: appsSubnetId
      internal: !publicIngress
    }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    zoneRedundant: zoneRedundant
    peerTrafficConfiguration: { encryption: { enabled: true } }
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
  dependsOn: [zoneLinks, kvPeDns, pgPeDns, storagePeDns]
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: envStorageName
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: dataShare.name
      accessMode: 'ReadWrite'
    }
  }
}

var registries = empty(registryServer) ? [] : [{ server: registryServer, identity: idPlatform.id }]
var registriesOpenbao = empty(registryServer) ? [] : [{ server: registryServer, identity: idOpenbao.id }]
var registriesBootstrap = empty(registryServer) ? [] : [{ server: registryServer, identity: idBootstrap.id }]
var kvUri = kv.properties.vaultUri

// ------------------------------------------------------------------------------------------------ OpenBao
resource openbao 'Microsoft.App/containerApps@2024-03-01' = {
  name: appNames.openbao
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idOpenbao.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      // Internal to the environment only; envoy-to-envoy traffic is encrypted (peerTrafficConfiguration).
      ingress: { external: false, targetPort: 8200, transport: 'http', allowInsecure: true }
      registries: registriesOpenbao
      secrets: [
        { name: 'openbao-config', keyVaultUrl: '${kvUri}secrets/openbao-config', identity: idOpenbao.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'openbao'
          image: openbaoImage
          args: ['server']
          env: [
            { name: 'BAO_LOCAL_CONFIG', secretRef: 'openbao-config' }
            { name: 'AZURE_CLIENT_ID', value: idOpenbao.properties.clientId }
            { name: 'AZURE_TENANT_ID', value: tenant().tenantId }
          ]
          resources: { cpu: json('0.5'), memory: '1Gi' }
          probes: [
            { type: 'Liveness', tcpSocket: { port: 8200 }, periodSeconds: 20, failureThreshold: 3 }
            {
              // Ready while sealed or uninitialised too, so the bootstrap job can reach it through the ingress.
              type: 'Readiness'
              httpGet: { path: '/v1/sys/health?standbyok=true&sealedcode=200&uninitcode=200', port: 8200 }
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
  dependsOn: [raOpenbaoSecrets, raOpenbaoKey, kvSecrets, acrPullOpenbao, pgLogConnections]
}

// ------------------------------------------------------------------------------------------------ OpenTelemetry Collector
var otelConfig = {
  receivers: { otlp: { protocols: { http: { endpoint: '0.0.0.0:4318' } } } }
  processors: { batch: {} }
  exporters: { azuremonitor: { connection_string: '\${env:APPLICATIONINSIGHTS_CONNECTION_STRING}' } }
  service: { pipelines: { traces: { receivers: ['otlp'], processors: ['batch'], exporters: ['azuremonitor'] } } }
}

resource otel 'Microsoft.App/containerApps@2024-03-01' = {
  name: appNames.otel
  location: location
  tags: tags
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: false, targetPort: 4318, transport: 'http', allowInsecure: true }
      secrets: [{ name: 'appinsights-connection-string', value: appInsights.properties.ConnectionString }]
    }
    template: {
      containers: [
        {
          name: 'otel'
          image: otelCollectorImage
          args: ['--config=env:OTELCOL_CONFIG']
          env: [
            { name: 'OTELCOL_CONFIG', value: string(otelConfig) }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'appinsights-connection-string' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

// ------------------------------------------------------------------------------------------------ bootstrap jobs (pass 1)
resource jobBootstrapDb 'Microsoft.App/jobs@2024-03-01' = {
  name: appNames.bootstrapDb
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idBootstrap.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 900
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: registriesBootstrap
      secrets: [for s in ['pg-admin-password', 'control-owner-password', 'control-app-password', 'provisioner-password', 'openbao-db-password']: {
        name: s
        keyVaultUrl: '${kvUri}secrets/${s}'
        identity: idBootstrap.id
      }]
    }
    template: {
      containers: [
        {
          name: 'bootstrap'
          image: apiImage
          args: ['bootstrap', 'database']
          env: concat(pgTlsEnv, [
            { name: 'ASTRA_BOOTSTRAP_DB_HOST', value: pgFqdn }
            { name: 'ASTRA_BOOTSTRAP_DB_ADMIN_USER', value: postgresAdminLogin }
            { name: 'ASTRA_BOOTSTRAP_DB_ADMIN_PASSWORD', secretRef: 'pg-admin-password' }
            { name: 'ASTRA_BOOTSTRAP_CONTROL_OWNER_PASSWORD', secretRef: 'control-owner-password' }
            { name: 'ASTRA_BOOTSTRAP_CONTROL_APP_PASSWORD', secretRef: 'control-app-password' }
            { name: 'ASTRA_PROVISIONER_PASSWORD', secretRef: 'provisioner-password' }
            { name: 'ASTRA_BOOTSTRAP_OPENBAO_DB_PASSWORD', secretRef: 'openbao-db-password' }
          ])
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
    }
  }
  dependsOn: [raBootstrapSecrets, kvSecrets, acrPullBootstrap, pgLogConnections]
}

resource jobBootstrapBao 'Microsoft.App/jobs@2024-03-01' = {
  name: appNames.bootstrapBao
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idBootstrap.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 900
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: registriesBootstrap
    }
    template: {
      containers: [
        {
          name: 'bootstrap'
          image: apiImage
          args: ['bootstrap', 'openbao']
          env: [
            { name: 'ASTRA_VAULT_URL', value: 'http://${appNames.openbao}' }
            { name: 'ASTRA_BOOTSTRAP_SECRET_STORE', value: 'azure-keyvault' }
            { name: 'ASTRA_BOOTSTRAP_KEYVAULT_NAME', value: kv.name }
            { name: 'AZURE_CLIENT_ID', value: idBootstrap.properties.clientId }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
    }
  }
  dependsOn: [raBootstrapSecrets, acrPullBootstrap, openbao]
}

// ------------------------------------------------------------------------------------------------ platform (pass 2)
var regionsDocument = {
  regions: [
    {
      code: regionCode
      name: regionName
      jurisdiction: regionJurisdiction
      tenant_db: { host: pgFqdn, port: 5432 }
      model_endpoints: modelEndpoints
    }
  ]
}

var platformSecrets = [
  { name: 'control-db-url', keyVaultUrl: '${kvUri}secrets/control-db-url', identity: idPlatform.id }
  { name: 'control-db-owner-url', keyVaultUrl: '${kvUri}secrets/control-db-owner-url', identity: idPlatform.id }
  { name: 'provisioner-password', keyVaultUrl: '${kvUri}secrets/provisioner-password', identity: idPlatform.id }
  { name: 'openbao-api-token', keyVaultUrl: '${kvUri}secrets/openbao-api-token', identity: idPlatform.id }
]

var platformEnv = concat(pgTlsEnv, [
  { name: 'ASTRA_ENVIRONMENT', value: environmentName }
  { name: 'ASTRA_VERSION', value: platformVersion }
  { name: 'ASTRA_CONTROL_DB_URL', secretRef: 'control-db-url' }
  { name: 'ASTRA_CONTROL_DB_OWNER_URL', secretRef: 'control-db-owner-url' }
  { name: 'ASTRA_PROVISIONER_PASSWORD', secretRef: 'provisioner-password' }
  { name: 'ASTRA_VAULT_URL', value: 'http://${appNames.openbao}' }
  { name: 'ASTRA_VAULT_TOKEN', secretRef: 'openbao-api-token' }
  { name: 'ASTRA_OIDC_ISSUERS', value: oidcIssuers }
  { name: 'ASTRA_OIDC_AUDIENCE', value: oidcAudience }
  { name: 'ASTRA_OIDC_MFA_AMR_VALUES', value: oidcMfaAmrValues }
  { name: 'ASTRA_BOOTSTRAP_ADMIN_EMAILS', value: bootstrapAdminEmails }
  { name: 'ASTRA_REGIONS_YAML', value: string(regionsDocument) }
  { name: 'ASTRA_DATA_DIR', value: '/data' }
  { name: 'ASTRA_OTLP_ENDPOINT', value: 'http://${appNames.otel}' }
  { name: 'ASTRA_CORS_ORIGINS', value: 'https://${appNames.web}.${env.properties.defaultDomain}' }
  { name: 'ASTRA_JOB_WORKERS', value: '0' }
  { name: 'AZURE_CLIENT_ID', value: idPlatform.properties.clientId }
])

var dataVolume = [
  {
    name: 'data'
    storageType: 'AzureFile'
    storageName: envStorageName
    // The image runs as uid/gid 10001. nobrl: git's byte-range locks are not needed on this share.
    mountOptions: 'uid=10001,gid=10001,dir_mode=0750,file_mode=0640,nobrl'
  }
]

resource api 'Microsoft.App/containerApps@2024-03-01' = if (deployPlatform) {
  name: appNames.api
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idPlatform.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      // Reached only through the web app's reverse proxy.
      ingress: { external: false, targetPort: 8000, transport: 'http', allowInsecure: true }
      registries: registries
      secrets: platformSecrets
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          args: ['api']
          env: concat(platformEnv, [{ name: 'ASTRA_FORWARDED_ALLOW_IPS', value: '*' }])
          resources: { cpu: json('1.0'), memory: '2Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
          probes: [
            { type: 'Startup', httpGet: { path: '/api/v1/health', port: 8000 }, periodSeconds: 5, failureThreshold: 24 }
            { type: 'Liveness', httpGet: { path: '/api/v1/health', port: 8000 }, periodSeconds: 30, timeoutSeconds: 10 }
            { type: 'Readiness', httpGet: { path: '/api/v1/health', port: 8000 }, periodSeconds: 15, timeoutSeconds: 10 }
          ]
        }
      ]
      volumes: dataVolume
      scale: {
        minReplicas: apiMinReplicas
        maxReplicas: apiMaxReplicas
        rules: [{ name: 'http', http: { metadata: { concurrentRequests: '40' } } }]
      }
    }
  }
  dependsOn: [raPlatformSecrets, acrPullPlatform, envStorage]
}

resource worker 'Microsoft.App/containerApps@2024-03-01' = if (deployPlatform) {
  name: appNames.worker
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idPlatform.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: registries
      secrets: platformSecrets
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: apiImage
          args: ['worker']
          env: concat(platformEnv, [{ name: 'ASTRA_WORKER_THREADS', value: string(workerThreads) }])
          resources: { cpu: json('1.0'), memory: '2Gi' }
          volumeMounts: [{ volumeName: 'data', mountPath: '/data' }]
        }
      ]
      volumes: dataVolume
      scale: { minReplicas: workerReplicas, maxReplicas: workerReplicas }
    }
  }
  dependsOn: [raPlatformSecrets, acrPullPlatform, envStorage]
}

resource web 'Microsoft.App/containerApps@2024-03-01' = if (deployPlatform) {
  name: appNames.web
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idPlatform.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: [for (cidr, i) in allowedIngressCidrs: {
          name: 'allow-${i}'
          action: 'Allow'
          ipAddressRange: cidr
        }]
      }
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'web'
          image: webImage
          env: [
            { name: 'ASTRA_OIDC_AUTHORITY', value: webOidcAuthority }
            { name: 'ASTRA_OIDC_CLIENT_ID', value: webOidcClientId }
            { name: 'ASTRA_OIDC_MFA_ACR_VALUES', value: webOidcMfaAcrValues }
            { name: 'ASTRA_API_UPSTREAM', value: 'http://${appNames.api}' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          probes: [
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8080 }, periodSeconds: 20 }
            { type: 'Readiness', httpGet: { path: '/healthz', port: 8080 }, periodSeconds: 10 }
          ]
        }
      ]
      scale: {
        minReplicas: webMinReplicas
        maxReplicas: webMaxReplicas
        rules: [{ name: 'http', http: { metadata: { concurrentRequests: '100' } } }]
      }
    }
  }
  dependsOn: [acrPullPlatform]
}

resource jobMigrate 'Microsoft.App/jobs@2024-03-01' = if (deployPlatform) {
  name: appNames.migrate
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idPlatform.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: registries
      secrets: platformSecrets
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: apiImage
          args: ['migrate']
          env: platformEnv
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
    }
  }
  dependsOn: [raPlatformSecrets, acrPullPlatform]
}

resource jobRenewToken 'Microsoft.App/jobs@2024-03-01' = if (deployPlatform) {
  name: appNames.renewToken
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${idPlatform.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 300
      replicaRetryLimit: 2
      scheduleTriggerConfig: { cronExpression: '17 3 * * *', parallelism: 1, replicaCompletionCount: 1 }
      registries: registries
      secrets: [platformSecrets[3]]
    }
    template: {
      containers: [
        {
          name: 'renew'
          image: apiImage
          args: ['bootstrap', 'renew-token']
          env: [
            { name: 'ASTRA_VAULT_URL', value: 'http://${appNames.openbao}' }
            { name: 'ASTRA_VAULT_TOKEN', secretRef: 'openbao-api-token' }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
    }
  }
  dependsOn: [raPlatformSecrets, acrPullPlatform]
}

// ------------------------------------------------------------------------------------------------ outputs
output webUrl string = deployPlatform ? 'https://${web!.properties.configuration.ingress.fqdn}' : ''
output environmentDefaultDomain string = env.properties.defaultDomain
output environmentStaticIp string = env.properties.staticIp
output keyVaultName string = kv.name
output postgresServerFqdn string = pgFqdn
output bootstrapJobs array = [jobBootstrapDb.name, jobBootstrapBao.name]
output migrateJob string = deployPlatform ? appNames.migrate : ''
output applicationInsightsName string = appInsights.name
