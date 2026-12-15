Describe 'Compiled SWA and Function identity boundaries' {
    BeforeAll {
        $template = bicep build "$PSScriptRoot/../main.bicep" --no-restore --stdout | ConvertFrom-Json -Depth 100 -AsHashtable
        if ($LASTEXITCODE) { throw 'Bicep build failed.' }
        $outputs = $template.outputs
        $worker = $template.resources | Where-Object { $_.type -eq 'Microsoft.Web/sites' }
        $swa = $template.resources | Where-Object { $_.type -eq 'Microsoft.Web/staticSites' }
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
            SPMOVE_JOB_ACTIONS="[string(parameters('enableJobActions'))]"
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
        foreach ($other in 'azureActiveDirectory','apple','facebook','gitHub','google','twitter') {
            $config.identityProviders[$other].enabled | Should -BeFalse
        }
        $config.identityProviders.customOpenIdConnectProviders.Count | Should -Be 0
    }
}
