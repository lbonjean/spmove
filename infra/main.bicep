param instance string
param location string = resourceGroup().location
param staticSiteLocation string
param sourceTenantId string
param sourceClientId string
param destinationDelegatedClientId string
param sourceSiteId string
@description('Single trusted public IPv4 address for storage diagnostics. Empty disables public network access.')
@maxLength(15)
param storageOperatorIp string = ''
param deployRbac bool = false
param deploySecrets bool = false
@description('Keep the legacy runtime reference during infrastructure preparation for a still-deployed password-based Worker.')
param keepLegacyDestinationReference bool = false
@description('Enable job actions only after all older consumers have drained and the instance is reconciled.')
param enableJobActions bool = false
@description('Keep one billed Flex instance ready on each queue from coordination through import. Disable after the transfer.')
param warmTransfer bool = false
@description('Use RollingUpdate for compatible Worker releases that can share queue and checkpoint formats.')
@allowed(['Recreate', 'RollingUpdate'])
param workerUpdateStrategy string = 'Recreate'
@secure()
param sourceClientSecret string = ''
@secure()
param destinationDelegatedClientSecret string = ''

var suffix = uniqueString(resourceGroup().id, instance)
var resourceStem = 'spmove-${suffix}'
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${resourceStem}'
  location: location
}
// This identity proves SWA sign-in only. It receives no Worker or storage permissions.
resource swaIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-swa-${resourceStem}'
  location: staticSiteLocation
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${resourceStem}'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.46.0.0/24'] }
    subnets: [
      {
        name: 'worker'
        properties: {
          addressPrefix: '10.46.0.0/26'
          delegations: [{
            name: 'flex'
            properties: { serviceName: 'Microsoft.App/environments' }
          }]
        }
      }
      {
        name: 'private-endpoints'
        properties: { addressPrefix: '10.46.0.64/26' }
      }
    ]
  }
}
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stspmove${suffix}'
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    publicNetworkAccess: empty(storageOperatorIp) ? 'Disabled' : 'Enabled'
    networkAcls: {
      defaultAction: 'Deny'
      bypass: 'None'
      ipRules: empty(storageOperatorIp) ? [] : [
        {
          action: 'Allow'
          value: storageOperatorIp
        }
      ]
      virtualNetworkRules: []
    }
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}
resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [for name in ['deployment', 'content', 'manifest', 'jobs']: {
  parent: blobs
  name: name
  properties: { publicAccess: 'None' }
}]
resource queues 'Microsoft.Storage/storageAccounts/queueServices@2023-05-01' = {
  parent: storage
  name: 'default'
}
resource work 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-05-01' = {
  parent: queues
  name: 'work'
}
resource pipelineQueues 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-05-01' = [for stage in ['download', 'package', 'import', 'status', 'verify']: {
  parent: queues
  name: 'copy-${stage}'
}]
module fileLog 'modules/file-log.bicep' = {
  name: 'file-log'
  params: {
    storageAccountName: storage.name
    workerIdentityName: identity.name
    deployRbac: deployRbac
  }
}
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-${resourceStem}'
  location: location
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enabledForTemplateDeployment: false
    publicNetworkAccess: 'Disabled'
  }
}
resource secret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (deploySecrets) {
  parent: vault
  name: 'source-client-secret'
  properties: { value: sourceClientSecret }
}
resource destinationSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (deploySecrets) {
  parent: vault
  name: 'destination-delegated-client-secret'
  properties: { value: destinationDelegatedClientSecret }
}
var services = ['blob', 'queue', 'table', 'vault']
module endpoints 'modules/private-endpoint.bicep' = [for service in services: {
  name: 'endpoint-${service}'
  params: {
    location: location
    networkId: network.id
    subnetId: '${network.id}/subnets/private-endpoints'
    targetId: service == 'vault' ? vault.id : storage.id
    groupId: service
    zoneName: service == 'vault' ? 'privatelink.vaultcore.azure.net' : 'privatelink.${service}.core.windows.net'
  }
}]
var storageRoles = [
  'b7e6dc6d-f1e8-4753-8033-0f276bb0955b' // Host storage and staging blobs
  '974c5e8b-45b9-4653-ba55-5f855dd0fb88' // Queue messages
]
resource assignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for role in storageRoles: if (deployRbac) {
  scope: storage
  name: guid(storage.id, identity.id, role)
  properties: {
    principalType: 'ServicePrincipal'
    principalId: identity.properties.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', role)
  }
}]
var secretReader = '4633458b-17de-408a-b874-0445c86b69e6'
resource vaultAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployRbac) {
  scope: vault
  name: guid(vault.id, identity.id, secretReader)
  properties: {
    principalType: 'ServicePrincipal'
    principalId: identity.properties.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretReader)
  }
}
resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan-${resourceStem}'
  location: location
  kind: 'functionapp'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}
module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring-${resourceStem}'
  params: { resourceStem: resourceStem, location: location }
}
resource insights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: 'appi-${resourceStem}'
}
resource worker 'Microsoft.Web/sites@2024-04-01' = {
  name: 'func-${resourceStem}'
  location: location
  kind: 'functionapp,linux'
  tags: { 'hidden-link: /app-insights-resource-id': insights.id }
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    virtualNetworkSubnetId: '${network.id}/subnets/worker'
    keyVaultReferenceIdentity: identity.id
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}deployment'
          authentication: { type: 'UserAssignedIdentity', userAssignedIdentityResourceId: identity.id }
        }
      }
      runtime: { name: 'python', version: '3.12' }
      // Supported by the Flex API since 2023-12-01, absent from the Bicep 0.49.2 type.
      // https://learn.microsoft.com/azure/azure-functions/flex-consumption-site-updates
      #disable-next-line BCP037
      siteUpdateStrategy: { type: workerUpdateStrategy }
      scaleAndConcurrency: {
        maximumInstanceCount: 40
        instanceMemoryMB: 2048
        alwaysReady: warmTransfer ? [
          { name: 'function:process_job', instanceCount: 1 }
          { name: 'function:copy_download', instanceCount: 1 }
          { name: 'function:copy_package', instanceCount: 1 }
          { name: 'function:copy_import', instanceCount: 1 }
        ] : []
      }
    }
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString }
        { name: 'AzureWebJobsStorage__accountName', value: storage.name }
        { name: 'AzureWebJobsStorage__credential', value: 'managedidentity' }
        { name: 'AzureWebJobsStorage__clientId', value: identity.properties.clientId }
        { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
        { name: 'SPMOVE_INSTANCE', value: instance }
        { name: 'SPMOVE_JOB_ACTIONS', value: enableJobActions ? 'true' : 'false' }
        { name: 'SOURCE_TENANT_ID', value: sourceTenantId }
        { name: 'SOURCE_CLIENT_ID', value: sourceClientId }
        { name: 'SOURCE_SITE_ID', value: sourceSiteId }
        { name: 'DESTINATION_TENANT_ID', value: tenant().tenantId }
        { name: 'DESTINATION_DELEGATED_CLIENT_ID', value: destinationDelegatedClientId }
        { name: 'SOURCE_CLIENT_SECRET', value: '@Microsoft.KeyVault(SecretUri=${vault.properties.vaultUri}secrets/source-client-secret)' }
        ...(keepLegacyDestinationReference ? [
          { name: 'DESTINATION_DELEGATED_CLIENT_SECRET', value: '@Microsoft.KeyVault(SecretUri=${vault.properties.vaultUri}secrets/destination-delegated-client-secret)' }
        ] : [])
      ]
    }
  }
  // Secret references use versionless URI strings, so their creation dependency is explicit.
  dependsOn: [monitoring, endpoints, containers, fileLog, assignments, secret, destinationSecret]
}
resource swa 'Microsoft.Web/staticSites@2024-04-01' = {
  name: 'swa-${resourceStem}'
  location: staticSiteLocation
  sku: { name: 'Standard', tier: 'Standard' }
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${swaIdentity.id}': {} }
  }
  properties: {}
}
resource swaSettings 'Microsoft.Web/staticSites/config@2024-04-01' = {
  parent: swa
  name: 'appsettings'
  properties: {
    DESTINATION_DELEGATED_CLIENT_ID: destinationDelegatedClientId
    OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID: swaIdentity.properties.clientId
  }
}
resource backend 'Microsoft.Web/staticSites/linkedBackends@2024-04-01' = {
  parent: swa
  name: 'worker'
  properties: { backendResourceId: worker.id, region: location }
}
// Linking creates the platform provider. Read its own registration after the link
// instead of substituting the Entra app ID used for browser sign-in.
resource linkedAuth 'Microsoft.Web/sites/config@2025-03-01' existing = {
  parent: worker
  name: 'authsettingsV2'
}
module backendProtection 'modules/linked-backend-auth.bicep' = {
  name: 'linked-auth-${resourceStem}'
  params: {
    workerName: worker.name
    linkedClientId: linkedAuth.properties.identityProviders.azureStaticWebApps.registration.clientId
  }
  dependsOn: [backend]
}
output deployedInstance string = instance
output subscriptionId string = subscription().subscriptionId
output destinationTenantId string = tenant().tenantId
output delegatedClientId string = destinationDelegatedClientId
output workerPrincipalId string = identity.properties.principalId
output workerClientId string = identity.properties.clientId
output workerIdentityResourceId string = identity.id
output swaPrincipalId string = swaIdentity.properties.principalId
output swaClientId string = swaIdentity.properties.clientId
output swaIdentityResourceId string = swaIdentity.id
output staticSite string = swa.name
output functionName string = worker.name
output storageAccount string = storage.name
output siteHostname string = swa.properties.defaultHostname
output vaultUri string = vault.properties.vaultUri
