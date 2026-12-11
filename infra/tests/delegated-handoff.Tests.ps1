Describe 'Existing-app administrator handoff: <Side>' -ForEach @(
    @{ Side='source'; ExpectedTenant='c49ed456-5b96-40d7-b0a9-018e2e631e07'; ExpectedClient='fd9a70f7-1ecb-4d55-a3da-222b45d9099b' }
    @{ Side='destination'; ExpectedTenant='4d47c882-a02f-47b6-9335-89ea4dd168e8'; ExpectedClient='89043e56-b073-4bda-9271-fe65fa5c485b' }
) {
    BeforeAll {
        Import-Module Microsoft.Graph.Authentication
        $scripts = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/*.ps1" -Destination $scripts
        $entry = Join-Path $scripts 'entra.ps1'
        $instancePath = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/instances/test"
    }

    BeforeEach {
        $fixture = @{
            Context=@{AuthType='UserProvidedAccessToken'; TenantId=$null}
            Organization=@{value=@(@{id=$ExpectedTenant})}
            App=@{
                id='00000000-0000-0000-0000-000000000010';appId=$ExpectedClient; displayName='Fixture app'
                web=@{redirectUris=@('https://existing.example.test/callback')}
                requiredResourceAccess=@()
                passwordCredentials=@()
            }
        }
        $originalDestinationInput = [Environment]::GetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET')
        $originalSourceInput = [Environment]::GetEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET')
        $env:SPMOVE_SOURCE_CLIENT_SECRET=$null
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET=$null
        @{
            instance='test'; sourceTenantId='c49ed456-5b96-40d7-b0a9-018e2e631e07'
            destinationTenantId='4d47c882-a02f-47b6-9335-89ea4dd168e8'
            sourceClientId='fd9a70f7-1ecb-4d55-a3da-222b45d9099b'
            sourceApplicationObjectId='00000000-0000-0000-0000-000000000010'
            destinationDelegatedClientId='89043e56-b073-4bda-9271-fe65fa5c485b'
        } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'predeploy.json')
        @{
            instance='test'; sourceTenantId='c49ed456-5b96-40d7-b0a9-018e2e631e07'
            destinationTenantId='4d47c882-a02f-47b6-9335-89ea4dd168e8';siteHostname='fixture.azurestaticapps.net'
        } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'deployment.json')
        $run = @{Phase='PreDeploy';Side=$Side;Instance='test'}
        Mock Get-MgContext { $fixture.Context }
        Mock Invoke-MgGraphRequest {
            if ($Method -eq 'GET' -and $Uri -like '*/organization?*') { return $fixture.Organization }
            if ($Uri -like '*/applications(appId=*') {
                if ($Method -eq 'POST' -and $Uri.ToString().EndsWith('/addPassword')) {
                    $displayName=($Body | ConvertFrom-Json).passwordCredential.displayName
                    $fixture.App.passwordCredentials=@($fixture.App.passwordCredentials) + @{keyId='credential-key';displayName=$displayName;endDateTime=[datetimeoffset]::UtcNow.AddDays(90).ToString('o')}
                    return @{keyId='credential-key';secretText='Synthetic-one-time-credential-123!'}
                }
                if ($Method -eq 'GET') { return $fixture.App }
                if ($Method -eq 'PATCH') {
                    $patch = $Body | ConvertFrom-Json -AsHashtable
                    if ($patch.ContainsKey('web')) { $fixture.App.web.redirectUris = $patch.web.redirectUris }
                    if ($patch.ContainsKey('requiredResourceAccess')) { $fixture.App.requiredResourceAccess = $patch.requiredResourceAccess }
                    return
                }
            }
            if ($Method -eq 'GET' -and $Uri -like '*/servicePrincipals(appId=*') {
                return @{
                    oauth2PermissionScopes=@(
                        @{id='00000000-0000-0000-0000-000000000001';value='User.Read';isEnabled=$true}
                        @{id='00000000-0000-0000-0000-000000000002';value='Sites.FullControl.All';isEnabled=$true}
                        @{id='00000000-0000-0000-0000-000000000003';value='AllSites.FullControl';isEnabled=$true}
                    )
                    appRoles=@(@{id='00000000-0000-0000-0000-000000000004';value='Sites.Selected';isEnabled=$true})
                }
            }
            throw "Unexpected Graph operation: $Method $Uri"
        }
    }
    AfterEach {
        [Environment]::SetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET',$originalDestinationInput)
        [Environment]::SetEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET',$originalSourceInput)
    }

    It 'accepts a supplied token after authoritative tenant readback' {
        & $entry @run | Out-Null
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'GET' -and $Uri -like '*/organization?*' } -Times 1 -Exactly
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'PATCH' } -Times 1 -Exactly
        @($fixture.App.web.redirectUris).Count | Should -Be 1
    }

    It 'rejects a supplied token from a different tenant before any application lookup or write' {
        $fixture.Organization.value = @(@{id=[guid]::NewGuid().ToString()})
        { & $entry @run } | Should -Throw '*tenant*required*'
        Should -Invoke Invoke-MgGraphRequest -Times 1 -Exactly
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }

    It 'rejects an unverifiable organization before any write' {
        $fixture.Organization.value = @()
        { & $entry @run } | Should -Throw '*Cannot verify the Graph tenant*'
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }

    It 'accepts a tenant-bound app-only context without a blanket delegated-type check' {
        $fixture.Context = @{TenantId=$ExpectedTenant; AuthType='AppOnly'}
        & $entry @run | Out-Null
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/organization?*' } -Times 0 -Exactly
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'PATCH' } -Times 1 -Exactly
    }

    It 'rejects a mismatched SDK tenant before any Graph request' {
        $fixture.Context = @{TenantId=[guid]::NewGuid().ToString(); AuthType='Delegated'}
        { & $entry @run } | Should -Throw '*tenant*required*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    It 'requires an existing session without signing in' {
        $fixture.Context = $null
        { & $entry @run } | Should -Throw '*existing Graph session*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    It 'persists registration IDs during PreDeploy and adds the deployed callback during PostDeploy' {
        $first = & $entry @run
        $first.WebCallback | Should -BeNullOrEmpty
        $saved = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
        $saved.destinationDelegatedClientId | Should -Be '89043e56-b073-4bda-9271-fe65fa5c485b'
        $run.Phase='PostDeploy'
        $second = & $entry @run
        $second.WebCallback | Should -Be ("https://fixture.azurestaticapps.net/api/operator/session/{0}/callback" -f $Side.ToLowerInvariant())
        @($fixture.App.web.redirectUris).Count | Should -Be 2
        & $entry @run | Out-Null
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'PATCH' } -Times 2 -Exactly
    }

    It 'does not add permission declarations during PostDeploy when PreDeploy is incomplete' {
        $run.Phase='PostDeploy'
        { & $entry @run } | Should -Throw '*PreDeploy*'
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }

    It 'never issues a client credential during an ordinary phase run' {
        & $entry @run | Out-Null
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/addPassword' } -Times 0 -Exactly
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeNullOrEmpty
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeNullOrEmpty
    }

    It 'rejects credential issuance in PostDeploy before reaching Graph' {
        $run.Phase='PostDeploy'
        { & $entry @run -CreateClientSecret } | Should -Throw '*requires -Phase PreDeploy and -Side*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    It 'issues a credential only on explicit request, without removing existing credentials or duplicating on retry' {
        $inputVariable=if ($Side -eq 'source') { 'SPMOVE_SOURCE_CLIENT_SECRET' } else { 'SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET' }
        if ($Side -eq 'source') {
            $fixture.App.passwordCredentials=@(@{keyId='legacy-key';displayName='existing-source-credential';endDateTime=[datetimeoffset]::UtcNow.AddDays(30).ToString('o')})
        }
        $result = & $entry @run -CreateClientSecret
        $result.ClientSecretCreated | Should -BeTrue
        $result.HasUnexpiredClientSecret | Should -BeTrue
        $result.SecretInputVariable | Should -Be $inputVariable
        [Environment]::GetEnvironmentVariable($inputVariable) | Should -BeExactly 'Synthetic-one-time-credential-123!'
        ($result | ConvertTo-Json) | Should -Not -Match 'Synthetic-one-time'
        { & $entry @run -CreateClientSecret } | Should -Throw '*already contains an input*'
        [Environment]::SetEnvironmentVariable($inputVariable,$null)
        { & $entry @run -CreateClientSecret } | Should -Throw '*already*'
        if ($Side -eq 'source') { $fixture.App.passwordCredentials.keyId | Should -Contain 'legacy-key' }
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/addPassword' } -Times 1 -Exactly
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'DELETE' } -Times 0 -Exactly
    }

    It 'refuses credential creation when the matching input is already available' {
        $inputVariable=if ($Side -eq 'source') { 'SPMOVE_SOURCE_CLIENT_SECRET' } else { 'SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET' }
        [Environment]::SetEnvironmentVariable($inputVariable,'Synthetic-existing-input-123!')
        { & $entry @run -CreateClientSecret } | Should -Throw '*already contains an input*'
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }
}
