Describe 'Bicep secret deployment inputs' {
    BeforeAll {
        # A local command surface keeps these tests entirely offline.
        function az { param([Parameter(ValueFromRemainingArguments)][string[]]$Arguments) }
        $instancePath = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/instances/test"
        $scripts = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/deploy.ps1" -Destination $scripts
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
            captured=$null; failDeployment=$false; mismatch=$false; denyReadback=$false
            readbackError='ERROR: (Forbidden) Private diagnostic text that must not be echoed.'
        }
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
                return (@{
                    destinationTenantId=@{value=$tenant};workerPrincipalId=@{value='principal'};workerClientId=@{value='client'}
                    siteHostname=@{value='fixture.azurestaticapps.net'};vaultUri=@{value='https://fixture.vault.azure.net/'}
                } | ConvertTo-Json -Depth 4)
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
        $fixture.captured.client | Should -Be $destinationClient
        Should -Invoke Read-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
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
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://fixture.vault.azure.net/secrets/source-client-secret' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://fixture.vault.azure.net/secrets/destination-delegated-client-secret' } -Times 1 -Exactly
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
