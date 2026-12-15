Describe 'Bicep secret deployment inputs' {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
        # A local command surface keeps these tests entirely offline.
        function az { param([Parameter(ValueFromRemainingArguments)][string[]]$Arguments) }
        $instancePath = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/instances/test"
        $scripts = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/deploy.ps1","$PSScriptRoot/../scripts/deployment-handoff.ps1" -Destination $scripts
        $entry = Join-Path $scripts 'deploy.ps1'
        $subscription = [guid]::NewGuid().ToString()
        $tenant = [guid]::NewGuid().ToString()
        $destinationClient = [guid]::NewGuid().ToString()
        $sourceTenant = [guid]::NewGuid().ToString()
        $sourceClient = [guid]::NewGuid().ToString()
        $variableNames=@('CI','SPMOVE_SOURCE_CLIENT_SECRET','SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET',
                         'SPMOVE_SOURCE_TENANT_ID','SPMOVE_SOURCE_CLIENT_ID','SPMOVE_SOURCE_SITE_ID',
                         'SPMOVE_DESTINATION_DELEGATED_CLIENT_ID')
    }
    BeforeEach {
        $savedEnvironment=@{}
        foreach ($variable in $variableNames) { $savedEnvironment[$variable]=[Environment]::GetEnvironmentVariable($variable) }
        $env:CI='true'
        # Synthetic special characters must survive environment transfer and JSON readback literally.
        $env:SPMOVE_SOURCE_CLIENT_SECRET='Synthetic "quotes" $() `literal` \\ Unicode ' + [char]0x00e9 + ' 123!'
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET="Synthetic destination `nvalue '$' 456!"
        $fixture=@{
            source=$env:SPMOVE_SOURCE_CLIENT_SECRET; destination=$env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET
            captured=$null; failDeployment=$false; mismatch=$false; denyReadback=$false; backend=New-TestLinkedBackend
            readbackError='ERROR: (Forbidden) Private diagnostic text that must not be echoed.'
            deployment=New-TestDeployment -SourceTenantId $sourceTenant -DestinationTenantId $tenant -DestinationClientId $destinationClient -SubscriptionId $subscription
        }
        $fixture.actual = $fixture.deployment.Clone()
        $record = Join-Path $instancePath 'deployment.json'
        if (Test-Path -LiteralPath $record) { Remove-Item -LiteralPath $record }
        @{
            instance='test'; sourceTenantId=$sourceTenant;destinationTenantId=$tenant
            sourceClientId=$sourceClient;sourceSiteId='fixture.sharepoint.com,site,web'
            destinationDelegatedClientId=$destinationClient;destinationDelegatedApplicationObjectId=[guid]::NewGuid().ToString()
        } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'predeploy.json')
        $parameters=@{Instance='test';ResourceGroup='test-rg';SubscriptionId=[guid]$subscription;NoGhContext=$true}
        Mock Read-Host { throw 'Unexpected prompt.' }
        Mock Write-Host { }
        Mock az {
            $global:LASTEXITCODE=0
            if ($Arguments[0] -eq 'account') { return (@{id=$subscription;tenantId=$tenant} | ConvertTo-Json) }
            if ($Arguments[0] -eq 'deployment') {
                $fixture.captured=@{
                    source=[Environment]::GetEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET')
                    destination=[Environment]::GetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET')
                    client=[Environment]::GetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_ID')
                    arguments=$Arguments
                }
                if ($fixture.failDeployment) { $global:LASTEXITCODE=1;return }
                $outputs = @{unrelated=@{value='synthetic-field-excluded-from-handoff'}}
                foreach ($key in $fixture.deployment.Keys) { $outputs[$key] = @{value=$fixture.deployment[$key]} }
                $outputs.deployedInstance = $outputs.instance
                $outputs.delegatedClientId = $outputs.destinationDelegatedClientId
                return ($outputs | ConvertTo-Json -Depth 4)
            }
            if ($Arguments[0] -eq 'resource') {
                $workload = if ($Arguments -contains 'Microsoft.Web/sites' -and $Arguments -contains $fixture.actual.functionName) { 'worker' }
                            elseif ($Arguments -contains 'Microsoft.Web/staticSites' -and $Arguments -contains $fixture.actual.staticSite) { 'swa' }
                            else { throw 'Unexpected resource lookup.' }
                $resourceId = $fixture.actual[$workload + 'IdentityResourceId']
                $identity = @{clientId=$fixture.actual[$workload + 'ClientId']; principalId=$fixture.actual[$workload + 'PrincipalId']}
                return (@{type='UserAssigned';userAssignedIdentities=@{$resourceId=$identity}} | ConvertTo-Json -Depth 4)
            }
            if ($Arguments[0] -eq 'rest' -and $Arguments[2] -eq 'get') {
                $webId = "/subscriptions/$subscription/resourceGroups/test-rg/providers/Microsoft.Web"
                if ($Arguments -contains "https://management.azure.com$webId/staticSites/swa-spmove-fixture/linkedBackends?api-version=2025-03-01") {
                    return (@{value=@(@{properties=@{backendResourceId="$webId/sites/func-spmove-fixture"}})} | ConvertTo-Json -Depth 6)
                }
                $expected = "https://management.azure.com/subscriptions/$subscription/resourceGroups/test-rg/providers/Microsoft.Web/sites/func-spmove-fixture/config/authsettingsV2?api-version=2025-03-01"
                if ($Arguments -notcontains $expected) { throw 'Unexpected authentication readback.' }
                return ($fixture.backend | ConvertTo-Json -Depth 6)
            }
            if ($Arguments[0] -eq 'keyvault') {
                if ($fixture.denyReadback) { $global:LASTEXITCODE=1;return $fixture.readbackError }
                $secretUri=$Arguments[[array]::IndexOf($Arguments,'--id')+1]
                if ($fixture.mismatch) { return ('mismatch' | ConvertTo-Json) }
                $value=if ($secretUri.EndsWith('/source-client-secret')) { $fixture.source } else { $fixture.destination }
                return ($value | ConvertTo-Json)
            }
            throw 'Unexpected CLI operation.'
        }
    }
    AfterEach {
        foreach ($variable in $variableNames) { [Environment]::SetEnvironmentVariable($variable,$savedEnvironment[$variable]) }
    }

    It 'keeps normal deployments free of secret input and readback' {
        & $entry @parameters
        $fixture.captured.source | Should -BeNullOrEmpty
        $fixture.captured.destination | Should -BeNullOrEmpty
        $fixture.captured.arguments | Should -Contain 'deploySecrets=false'
        $fixture.captured.arguments | Should -Contain 'deployRbac=false'
        $fixture.captured.arguments | Should -Contain 'warmTransfer=false'
        $fixture.captured.arguments | Should -Contain 'enableJobActions=false'
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=false'
        $fixture.captured.client | Should -Be $destinationClient
        Should -Invoke Read-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'allows the previous Worker reference during preparation without delivering or reading a vault credential' {
        & $entry @parameters -KeepLegacyDestinationReference
        (Get-Content -Raw -LiteralPath $record | ConvertFrom-Json).keepLegacyDestinationReference | Should -BeTrue
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=true'
        $fixture.captured.arguments | Should -Contain 'enableJobActions=false'
        $fixture.captured.arguments | Should -Contain 'deploySecrets=false'
        $fixture.captured.destination | Should -BeNullOrEmpty
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
        Should -Invoke Read-Host -Times 0 -Exactly
        & $entry @parameters
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=false'
        (Get-Content -Raw -LiteralPath $record | ConvertFrom-Json).keepLegacyDestinationReference | Should -BeNullOrEmpty
    }

    It 'rejects enabling job actions during legacy preparation before any Azure operation' {
        { & $entry @parameters -KeepLegacyDestinationReference -EnableJobActions } | Should -Throw '*legacy Worker*'
        Should -Invoke az -Times 0 -Exactly
    }

    It 'writes just the verified non-sensitive host and identity bindings and allows explicit job action opt-in' {
        & $entry @parameters -EnableJobActions
        $fixture.captured.arguments | Should -Contain 'enableJobActions=true'
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=false'
        $saved = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json -AsHashtable
        $saved.Count | Should -Be $fixture.actual.Count
        foreach ($key in $fixture.actual.Keys) { $saved[$key] | Should -BeExactly $fixture.actual[$key] }
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'resource' } -Times 2 -Exactly
    }

    It 'requires private linked backend readback before replacing the handoff' {
        $fixture.actual | ConvertTo-Json | Set-Content -LiteralPath $record
        $original = Get-Content -Raw -LiteralPath $record
        $fixture.backend.globalValidation.requireAuthentication = $false
        { & $entry @parameters } | Should -Throw '*linked backend authentication*'
        Get-Content -Raw -LiteralPath $record | Should -BeExactly $original
    }

    It 'rejects a conflicting existing subscription before deployment' {
        $fixture.actual.subscriptionId = [guid]::NewGuid().ToString()
        $fixture.actual | ConvertTo-Json | Set-Content -LiteralPath $record
        { & $entry @parameters } | Should -Throw '*different subscription*'
        $fixture.captured | Should -BeNullOrEmpty
    }

    It 'rejects a published result for another subscription or binding without replacing the prior handoff' {
        $fixture.actual | ConvertTo-Json | Set-Content -LiteralPath $record
        $original = Get-Content -Raw -LiteralPath $record
        foreach ($key in 'subscriptionId','destinationTenantId','destinationDelegatedClientId','instance',
                         'workerIdentityResourceId','swaIdentityResourceId','siteHostname','storageAccount') {
            $fixture.deployment = $fixture.actual.Clone()
            $fixture.deployment[$key] = 'wrong'
            { & $entry @parameters } | Should -Throw
            Get-Content -Raw -LiteralPath $record | Should -BeExactly $original
        }
    }

    It 'rejects missing, duplicate and swapped managed identity IDs before first handoff' {
        foreach ($key in 'workerClientId','swaClientId','workerPrincipalId','swaPrincipalId') {
            $fixture.deployment = $fixture.actual.Clone()
            $fixture.deployment.Remove($key)
            { & $entry @parameters } | Should -Throw '*deployment ID*'
        }
        $fixture.deployment = $fixture.actual.Clone()
        $fixture.deployment.swaClientId = $fixture.deployment.workerClientId
        { & $entry @parameters } | Should -Throw '*duplicate deployment ID*'
        foreach ($field in 'ClientId','PrincipalId') {
            $fixture.deployment['worker' + $field] = $fixture.actual['swa' + $field]
            $fixture.deployment['swa' + $field] = $fixture.actual['worker' + $field]
        }
        { & $entry @parameters } | Should -Throw '*identity readback mismatch*'
        Test-Path -LiteralPath $record | Should -BeFalse
    }

    It 'enables ready workers independently of secret and role updates' {
        & $entry @parameters -WarmTransfer
        $fixture.captured.arguments | Should -Contain 'warmTransfer=true'
        $fixture.captured.arguments | Should -Contain 'deploySecrets=false'
        $fixture.captured.arguments | Should -Contain 'deployRbac=false'
        Should -Invoke Read-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
    }

    It 'preserves both supplied secrets literally and keeps values out of CLI arguments' {
        & $entry @parameters -DeploySecrets
        $fixture.captured.source | Should -BeExactly $fixture.source
        $fixture.captured.destination | Should -BeExactly $fixture.destination
        $fixture.captured.arguments | Should -Contain 'deploySecrets=true'
        $fixture.captured.arguments | Should -Not -Contain $fixture.source
        $fixture.captured.arguments | Should -Not -Contain $fixture.destination
        Should -Invoke Write-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and 'set' -in $Arguments } -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://kv-spmove-fixture.vault.azure.net/secrets/source-client-secret' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://kv-spmove-fixture.vault.azure.net/secrets/destination-delegated-client-secret' } -Times 1 -Exactly
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'rejects a missing destination input before any deployment' {
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET=$null
        { & $entry @parameters -DeploySecrets } | Should -Throw '*SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET*'
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 0 -Exactly
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeNullOrEmpty
    }

    It 'restores environment inputs after deployment failure' {
        $fixture.failDeployment=$true
        { & $entry @parameters -DeploySecrets } | Should -Throw '*Azure deployment failed*'
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'rejects a missing source input before any deployment' {
        $env:SPMOVE_SOURCE_CLIENT_SECRET=$null
        { & $entry @parameters -DeploySecrets } | Should -Throw '*SPMOVE_SOURCE_CLIENT_SECRET*'
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 0 -Exactly
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'reports mismatched readback for both secrets without failing a completed deployment' {
        $fixture.mismatch=$true
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $ForegroundColor -eq 'Red' -and $Object -like '*mismatched*Operator review required*' } -Times 2 -Exactly
    }

    It 'reports unavailable readback for both secrets without elevating permissions' {
        $fixture.denyReadback=$true
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $ForegroundColor -eq 'Red' -and $Object -like '*unverified*Operator review required*' } -Times 2 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*readback failed (Forbidden)*' } -Times 2 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*Private diagnostic*' } -Times 0 -Exactly
    }

    It 'does not echo an unknown CLI error or its possible secret-bearing text' {
        $fixture.denyReadback=$true
        $fixture.readbackError='ERROR: (UnknownProviderCode) ' + $fixture.source
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*readback request failed*' } -Times 2 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object.Contains($fixture.source) -or $Object.Contains('UnknownProviderCode') } -Times 0 -Exactly
    }
}
