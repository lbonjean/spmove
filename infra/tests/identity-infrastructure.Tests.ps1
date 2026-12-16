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

    It 'maintains the same Worker keys and guarded references in both templates' {
        $settings = ($app.resources | Where-Object type -eq 'Microsoft.Web/sites/config').properties
        $names = [regex]::Matches($worker.properties.siteConfig.appSettings, "'name', '([A-Za-z0-9_]+)', 'value'") |
            ForEach-Object { $_.Groups[1].Value }
        $names.Count | Should -Be 14
        foreach ($key in $names) { $settings.Contains("'$key',") | Should -BeTrue }
        $settings.Contains("'AZURE_CLIENT_ID', $($app.outputs.workerClientId.value.Trim('[]'))") | Should -BeTrue
        $settings.Contains("'SPMOVE_JOB_ACTIONS', if(parameters('enableJobActions'), 'true', 'false')") | Should -BeTrue
        $parts = $settings.Split("if(parameters('keepLegacyDestinationReference'), ")
        $parts.Count | Should -Be 2
        $parts[0] | Should -Match 'SOURCE_CLIENT_SECRET.*secrets/source-client-secret'
        $parts[0] | Should -Not -Match 'DESTINATION_DELEGATED_CLIENT_SECRET|destination-delegated-client-secret'
        $parts[1] | Should -Match 'DESTINATION_DELEGATED_CLIENT_SECRET.*secrets/destination-delegated-client-secret'
        $app.parameters.keepLegacyDestinationReference.defaultValue | Should -BeFalse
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
        # A conditional spread in appSettings compiles to an ARM expression.
        $settings = $worker.properties.siteConfig.appSettings
        $expected = @{
            AZURE_CLIENT_ID=$outputs.workerClientId.value
            DESTINATION_DELEGATED_CLIENT_ID=$outputs.delegatedClientId.value
            SPMOVE_INSTANCE=$outputs.deployedInstance.value
            SPMOVE_JOB_ACTIONS="[if(parameters('enableJobActions'), 'true', 'false')]"
        }
        foreach ($key in $expected.Keys) {
            $settings.Contains("'name', '$key', 'value', $($expected[$key].Trim('[]'))") | Should -BeTrue
        }
        $template.parameters.enableJobActions.defaultValue | Should -BeFalse
    }

    It 'keeps the source reference and omits the destination reference unless preparing a legacy Worker' {
        $template.parameters.keepLegacyDestinationReference.defaultValue | Should -BeFalse
        $settings = $worker.properties.siteConfig.appSettings
        $parts = $settings.Split("if(parameters('keepLegacyDestinationReference'), ")
        $parts.Count | Should -Be 2
        $parts[0] | Should -Match "SOURCE_CLIENT_SECRET.*secrets/source-client-secret\)"
        $parts[0] | Should -Not -Match 'DESTINATION_DELEGATED_CLIENT_SECRET|destination-delegated-client-secret'
        $parts[1] | Should -Match "^createArray\(createObject\('name', 'DESTINATION_DELEGATED_CLIENT_SECRET'.*secrets/destination-delegated-client-secret\).*?, createArray\(\)\)+\]$"
        $settings | Should -Not -Match "parameters\('deploySecrets'\)"
    }

    It 'declares only the source secret for deployment' {
        $template.parameters.Keys | Should -Not -Contain 'destinationDelegatedClientSecret'
        $parameters = Get-Content -Raw -LiteralPath "$PSScriptRoot/../instances/devtestspmove/main.bicepparam"
        $parameters | Should -Not -Match 'destinationDelegatedClientSecret|DESTINATION_DELEGATED_CLIENT_SECRET'
        $credentials = @($template.resources | Where-Object type -eq 'Microsoft.KeyVault/vaults/secrets')
        $credentials.Count | Should -Be 1
        $credentials[0].name | Should -Match 'source-client-secret'
        $credentials[0].properties.value | Should -BeExactly "[parameters('sourceClientSecret')]"
        $template.parameters.sourceClientSecret.type | Should -BeExactly 'securestring'
    }

    It 'uses the Function region in the SWA link even when the static site is in another region' {
        $template.parameters.location.defaultValue | Should -BeExactly '[resourceGroup().location]'
        $swa.location | Should -BeExactly "[parameters('staticSiteLocation')]"
        $worker.location | Should -BeExactly "[parameters('location')]"
        $link = $template.resources | Where-Object type -eq 'Microsoft.Web/staticSites/linkedBackends'
        $link.properties.region | Should -BeExactly $worker.location
        $identities = $template.resources | Where-Object type -eq 'Microsoft.ManagedIdentity/userAssignedIdentities'
        ($identities | Where-Object name -Match 'id-swa-').location | Should -BeExactly $swa.location
        ($identities | Where-Object name -NotMatch 'id-swa-').location | Should -BeExactly $worker.location
    }

    It 'links the Function without evaluating a premature authsettings reference, then scopes protection to its policy' {
        $link = $template.resources | Where-Object type -eq 'Microsoft.Web/staticSites/linkedBackends'
        $link.properties.backendResourceId | Should -Match 'Microsoft.Web/sites'
        ($template | ConvertTo-Json -Depth 100 -Compress) | Should -Not -Match 'authsettingsV2'
        $auth = bicep build "$PSScriptRoot/../modules/linked-backend-auth.bicep" --no-restore --stdout | ConvertFrom-Json -Depth 100 -AsHashtable
        if ($LASTEXITCODE) { throw 'Backend protection build failed.' }
        $auth.resources.Count | Should -Be 1
        $auth.resources[0].type | Should -BeExactly 'Microsoft.Web/sites/config'
        $auth.resources[0].name | Should -Match 'workerName.*authsettingsV2'
        $auth.parameters.linkedClientId.minLength | Should -Be 1
        $config = $auth.resources[0].properties
        $config.platform.enabled | Should -BeTrue
        $config.httpSettings.requireHttps | Should -BeTrue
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
