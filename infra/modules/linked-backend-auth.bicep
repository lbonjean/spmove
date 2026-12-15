param workerName string
@minLength(1)
param linkedClientId string

resource worker 'Microsoft.Web/sites@2024-04-01' existing = {
  name: workerName
}

resource authentication 'Microsoft.Web/sites/config@2025-03-01' = {
  parent: worker
  name: 'authsettingsV2'
  properties: {
    platform: { enabled: true }
    httpSettings: { requireHttps: true }
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'Return401'
      excludedPaths: []
    }
    identityProviders: {
      azureStaticWebApps: {
        enabled: true
        registration: { clientId: linkedClientId }
      }
      azureActiveDirectory: { enabled: false }
      apple: { enabled: false }
      facebook: { enabled: false }
      gitHub: { enabled: false }
      google: { enabled: false }
      legacyMicrosoftAccount: { enabled: false }
      twitter: { enabled: false }
      customOpenIdConnectProviders: {}
    }
  }
}
