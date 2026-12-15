Describe 'Compiled SWA and Function identity boundaries' {
    BeforeAll {
        $template = bicep build "$PSScriptRoot/../main.bicep" --no-restore --stdout | ConvertFrom-Json -Depth 100 -AsHashtable
        if ($LASTEXITCODE) { throw 'Bicep build failed.' }
        $app = bicep build "$PSScriptRoot/../application.bicep" --no-restore --stdout | ConvertFrom-Json -Depth 100 -AsHashtable
        if ($LASTEXITCODE) { throw 'Application Bicep build failed.' }
        $outputs = $template.outputs
        $worker = $template.resources | Where-Object { $_.type -eq 'Microsoft.Web/sites' }
        $swa = $template.resources | Where-Object { $_.type -eq 'Microsoft.Web/staticSites' }
    }

    It 'scopes application-only changes to two settings collections and backend authentication' {
        $app.resources.Count | Should -Be 3
        $app.parameters.Keys | Should -Not -Contain 'deploySecrets'
        $app.parameters.Keys | Should -Not -Contain 'deployRbac'
        $app.parameters.Keys | Should -Not -Contain 'warmTransfer'
        $app.parameters.enableJobActions.defaultValue | Should -BeFalse
        $auth = @($app.resources | Where-Object type -eq 'Microsoft.Resources/deployments')
        $auth.Count | Should -Be 1
        $auth[0].properties.mode | Should -BeExactly 'Incremental'
        $auth[0].properties.template.resources.Count | Should -Be 1
        $linked = $auth[0].properties.template.resources[0]
        $linked.type | Should -BeExactly 'Microsoft.Web/sites/config'
        $linked.name | Should -Match 'authsettingsV2'
        $linked.properties.globalValidation.unauthenticatedClientAction | Should -BeExactly 'Return401'
        $linked.properties.identityProviders.legacyMicrosoftAccount.enabled | Should -BeFalse
        $auth[0].properties.parameters.linkedClientId.value | Should -Match 'authsettingsV2.*azureStaticWebApps.registration.clientId'
        $function = $app.resources | Where-Object type -eq 'Microsoft.Web/sites/config'
        $website = $app.resources | Where-Object type -eq 'Microsoft.Web/staticSites/config'
        $function.name | Should -Match 'appsettings'
        $website.name | Should -Match 'appsettings'
        $function.dependsOn -join ' ' | Should -Match 'linked-auth-'
        $website.dependsOn -join ' ' | Should -Match 'Microsoft.Web/sites/config'
        $website.properties.Count | Should -Be 2
        $website.properties.DESTINATION_DELEGATED_CLIENT_ID | Should -BeExactly $app.outputs.delegatedClientId.value
        $website.properties.OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID | Should -BeExactly $app.outputs.swaClientId.value
        ($app.outputs.Keys | Sort-Object) -join ',' | Should -BeExactly (($outputs.Keys | Sort-Object) -join ',')
    }

    It 'matches the source-only settings in the complete template and has no legacy secret handling' {
        $settings = ($app.resources | Where-Object type -eq 'Microsoft.Web/sites/config').properties
        $settings.Count | Should -Be 13
        foreach ($entry in $worker.properties.siteConfig.appSettings) {
            $settings.Contains($entry.name) | Should -BeTrue
        }
        $settings.AZURE_CLIENT_ID | Should -BeExactly $app.outputs.workerClientId.value
        $settings.SOURCE_CLIENT_SECRET | Should -Match 'secrets/source-client-secret'
        $app | ConvertTo-Json -Depth 100 -Compress | Should -Not -Match 'keepLegacyDestinationReference|DESTINATION_DELEGATED_CLIENT_SECRET|destination-delegated-client-secret'
    }

    It 'keeps one different identity on each host and grants only the existing Function identity access' {
        $outputs.workerIdentityResourceId.value | Should -Not -Be $outputs.swaIdentityResourceId.value
        foreach ($hostResource in $worker, $swa) {
            $hostResource.identity.type | Should -BeExactly 'UserAssigned'
            $hostResource.identity.userAssignedIdentities.Count | Should -Be 1
        }
        $worker.dependsOn | Should -Contain $outputs.workerIdentityResourceId.value
        $swa.dependsOn | Should -Contain $outputs.swaIdentityResourceId.value
        $worker.dependsOn | Should -Not -Contain $outputs.swaIdentityResourceId.value
        $swa.dependsOn | Should -Not -Contain $outputs.workerIdentityResourceId.value
        $grants = @($template.resources | Where-Object { $_.type -eq 'Microsoft.Authorization/roleAssignments' })
        $grants.Count | Should -Be 2
        foreach ($grant in $grants) {
            $grant.properties.principalId | Should -BeExactly $outputs.workerPrincipalId.value
            $grant.condition | Should -Match 'deployRbac'
        }
        $template.variables.storageRoles.Count | Should -Be 2
    }

    It 'uses the delegated app for browser sign-in, the SWA identity for its proof and the Function identity for Azure' {
        $swa.sku.name | Should -BeExactly 'Standard'
        $settings = $template.resources | Where-Object { $_.type -eq 'Microsoft.Web/staticSites/config' }
        $settings.name | Should -Match 'appsettings'
        $settings.properties.Count | Should -Be 2
        $settings.properties.DESTINATION_DELEGATED_CLIENT_ID | Should -BeExactly $outputs.delegatedClientId.value
        $settings.properties.OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID | Should -BeExactly $outputs.swaClientId.value
        $settings.properties.DESTINATION_DELEGATED_CLIENT_ID | Should -Not -Be $outputs.swaClientId.value
        $settings = $worker.properties.siteConfig.appSettings
        $expected = @{
            AZURE_CLIENT_ID=$outputs.workerClientId.value
            DESTINATION_DELEGATED_CLIENT_ID=$outputs.delegatedClientId.value
            SPMOVE_INSTANCE=$outputs.deployedInstance.value
            SPMOVE_JOB_ACTIONS="[if(parameters('enableJobActions'), 'true', 'false')]"
        }
        foreach ($key in $expected.Keys) {
            $field = @($settings | Where-Object name -eq $key)
            $field.Count | Should -Be 1
            $field[0].value | Should -BeExactly $expected[$key]
        }
        $template.parameters.enableJobActions.defaultValue | Should -BeFalse
    }

    It 'delivers only a source credential and never deploys a destination secret or fallback' {
        $compiled = $template | ConvertTo-Json -Depth 100 -Compress
        $compiled | Should -Not -Match 'destinationDelegatedClientSecret|keepLegacyDestinationReference|DESTINATION_DELEGATED_CLIENT_SECRET|destination-delegated-client-secret'
        $parameters = Get-Content -Raw -LiteralPath "$PSScriptRoot/../instances/devtestspmove/main.bicepparam"
        $parameters | Should -Not -Match 'destinationDelegatedClientSecret|DESTINATION_DELEGATED_CLIENT_SECRET'
        $settings = $worker.properties.siteConfig.appSettings
        @($settings | Where-Object name -eq 'SOURCE_CLIENT_SECRET').Count | Should -Be 1
        ($settings | Where-Object name -eq 'SOURCE_CLIENT_SECRET').value | Should -Match 'secrets/source-client-secret'
        $credentials = @($template.resources | Where-Object type -eq 'Microsoft.KeyVault/vaults/secrets')
        $credentials.Count | Should -Be 1
        $credentials[0].name | Should -Match 'source-client-secret'
        $credentials[0].properties.value | Should -BeExactly "[parameters('sourceClientSecret')]"
        $template.parameters.sourceClientSecret.type | Should -BeExactly 'securestring'
    }

    It 'retains only the registration created by linking and rejects every anonymous backend route' {
        $auth = $template.resources | Where-Object { $_.properties.parameters.linkedClientId }
        $auth.dependsOn -join ' ' | Should -Match 'Microsoft.Web/staticSites/linkedBackends'
        $auth.properties.parameters.linkedClientId.value | Should -Match 'authsettingsV2.*azureStaticWebApps.registration.clientId'
        $config = $auth.properties.template.resources[0].properties
        $config.platform.enabled | Should -BeTrue
        $config.globalValidation.requireAuthentication | Should -BeTrue
        $config.globalValidation.unauthenticatedClientAction | Should -BeExactly 'Return401'
        $config.globalValidation.excludedPaths.Count | Should -Be 0
        $config.identityProviders.azureStaticWebApps.enabled | Should -BeTrue
        $config.identityProviders.azureStaticWebApps.registration.clientId | Should -Match 'linkedClientId'
        foreach ($other in 'azureActiveDirectory','apple','facebook','gitHub','google','legacyMicrosoftAccount','twitter') {
            $config.identityProviders[$other].enabled | Should -BeFalse
        }
        $config.identityProviders.customOpenIdConnectProviders.Count | Should -Be 0
    }
}
