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
}
