using '../../main.bicep'

param staticSiteLocation = 'westeurope'
param instance = 'devtestspmove'
param workerUpdateStrategy = 'RollingUpdate'
param storageOperatorIp = '84.196.62.215'
param sourceTenantId = readEnvironmentVariable('SPMOVE_SOURCE_TENANT_ID')
param sourceClientId = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_ID')
param destinationDelegatedClientId = readEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_ID')
param sourceSiteId = readEnvironmentVariable('SPMOVE_SOURCE_SITE_ID')
param sourceClientSecret = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET', '')
param destinationDelegatedClientSecret = readEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET', '')
