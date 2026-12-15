@description('Storage account already used by the copy Worker.')
param storageAccountName string
@description('Name of the existing user-assigned Worker identity in this resource group.')
param workerIdentityName string
param deployRbac bool = false

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageAccountName
}
resource tables 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' existing = {
  parent: storage
  name: 'default'
}
resource log 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = {
  parent: tables
  name: 'SpmoveFileLog'
}
resource worker 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: workerIdentityName
}
var tableContributor = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
resource writer 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (deployRbac) {
  scope: log
  name: guid(log.id, worker.id, tableContributor)
  properties: {
    principalType: 'ServicePrincipal'
    principalId: worker.properties.principalId
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', tableContributor)
  }
}
