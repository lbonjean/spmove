using '../../main.bicep'

param staticSiteLocation = 'westeurope'
param instance = 'devtestspmove'
param sourceTenantId = readEnvironmentVariable('SPMOVE_SOURCE_TENANT_ID')
param sourceClientId = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_ID')
param sourceSiteId = readEnvironmentVariable('SPMOVE_SOURCE_SITE_ID')
param sourceClientSecret = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET', '')
