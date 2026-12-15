// Configuration-only upgrade for an already provisioned pair of hosts.
// The operator script verifies both identities and the setting names before
// replacing either collection. This template never provisions the hosts.
param instance string
param suffix string
param sourceTenantId string
param sourceClientId string
param sourceSiteId string
param destinationDelegatedClientId string
param enableJobActions bool = false
param keepLegacyDestinationReference bool = false

var resourceStem = 'spmove-${suffix}'
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-${resourceStem}'
}
resource swaIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-swa-${resourceStem}'
}
resource worker 'Microsoft.Web/sites@2024-04-01' existing = {
  name: 'func-${resourceStem}'
}
resource swa 'Microsoft.Web/staticSites@2024-04-01' existing = {
  name: 'swa-${resourceStem}'
}
resource insights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: 'appi-${resourceStem}'
}
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: 'kv-${resourceStem}'
}
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: 'stspmove${suffix}'
}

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
}

resource workerSettings 'Microsoft.Web/sites/config@2024-04-01' = {
  parent: worker
  name: 'appsettings'
  properties: {
    APPLICATIONINSIGHTS_CONNECTION_STRING: insights.properties.ConnectionString
    AzureWebJobsStorage__accountName: storage.name
    AzureWebJobsStorage__credential: 'managedidentity'
    AzureWebJobsStorage__clientId: identity.properties.clientId
    AZURE_CLIENT_ID: identity.properties.clientId
    SPMOVE_INSTANCE: instance
    SPMOVE_JOB_ACTIONS: enableJobActions ? 'true' : 'false'
    SOURCE_TENANT_ID: sourceTenantId
    SOURCE_CLIENT_ID: sourceClientId
    SOURCE_SITE_ID: sourceSiteId
    DESTINATION_TENANT_ID: tenant().tenantId
    DESTINATION_DELEGATED_CLIENT_ID: destinationDelegatedClientId
    SOURCE_CLIENT_SECRET: '@Microsoft.KeyVault(SecretUri=${vault.properties.vaultUri}secrets/source-client-secret)'
    ...(keepLegacyDestinationReference ? {
      DESTINATION_DELEGATED_CLIENT_SECRET: '@Microsoft.KeyVault(SecretUri=${vault.properties.vaultUri}secrets/destination-delegated-client-secret)'
    } : {})
  }
  dependsOn: [backendProtection]
}

resource swaSettings 'Microsoft.Web/staticSites/config@2024-04-01' = {
  parent: swa
  name: 'appsettings'
  properties: {
    DESTINATION_DELEGATED_CLIENT_ID: destinationDelegatedClientId
    OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID: swaIdentity.properties.clientId
  }
  dependsOn: [workerSettings]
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
