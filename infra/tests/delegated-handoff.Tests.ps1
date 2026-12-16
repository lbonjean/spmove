Describe 'Existing-app administrator handoff: <Side>' -ForEach @(
    @{ Side='source'; ExpectedTenant='c49ed456-5b96-40d7-b0a9-018e2e631e07'; ExpectedClient='fd9a70f7-1ecb-4d55-a3da-222b45d9099b' }
    @{ Side='destination'; ExpectedTenant='4d47c882-a02f-47b6-9335-89ea4dd168e8'; ExpectedClient='89043e56-b073-4bda-9271-fe65fa5c485b' }
) {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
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
            Trusts=@()
            Deployment=New-TestDeployment -SourceTenantId 'c49ed456-5b96-40d7-b0a9-018e2e631e07' -DestinationTenantId '4d47c882-a02f-47b6-9335-89ea4dd168e8' -DestinationClientId '89043e56-b073-4bda-9271-fe65fa5c485b'
            App=@{
                id='00000000-0000-0000-0000-000000000010';appId=$ExpectedClient; displayName='Fixture app'
                web=@{redirectUris=@('https://existing.example.test/callback')
                      implicitGrantSettings=@{enableIdTokenIssuance=$false;enableAccessTokenIssuance=$false}}
                requiredResourceAccess=@()
                appRoles=@()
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
        $fixture.Deployment | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'deployment.json')
        $run = @{Phase='PreDeploy';Side=$Side;Instance='test'}
        Mock Get-MgContext { $fixture.Context }
        Mock Invoke-MgGraphRequest {
            if ($Method -eq 'GET' -and $Uri -like '*/organization?*') { return $fixture.Organization }
            if ($Method -eq 'GET' -and $Uri -like '*/servicePrincipals/*') {
                foreach ($workload in 'swa','worker') {
                    $subject = $fixture.Deployment[$workload + 'PrincipalId']
                    if ($Uri -like "*/servicePrincipals/$subject*") {
                        return @{id=$subject;appId=$fixture.Deployment[$workload + 'ClientId'];servicePrincipalType='ManagedIdentity'
                                 alternativeNames=@($fixture.Deployment[$workload + 'IdentityResourceId'])}
                    }
                }
                throw 'Unknown managed identity.'
            }
            if ($Uri -eq "https://graph.microsoft.com/v1.0/applications/$($fixture.App.id)/federatedIdentityCredentials") {
                if ($Side -ne 'destination') { throw 'Unexpected source federation request.' }
                if ($Method -eq 'GET') { return @{value=$fixture.Trusts} }
                if ($Method -eq 'POST') {
                    $record = $Body | ConvertFrom-Json -AsHashtable
                    if ($fixture.BadTrustReadback) { $record.audiences = @('api://other') }
                    if (!$fixture.MissingTrustReadback) { $fixture.Trusts += $record }
                    return
                }
            }
            if ($Uri -like '*/applications(appId=*') {
                if ($Method -eq 'POST' -and $Uri.ToString().EndsWith('/addPassword')) {
                    $displayName=($Body | ConvertFrom-Json).passwordCredential.displayName
                    $fixture.App.passwordCredentials=@($fixture.App.passwordCredentials) + @{keyId='credential-key';displayName=$displayName;endDateTime=[datetimeoffset]::UtcNow.AddDays(90).ToString('o')}
                    return @{keyId='credential-key';secretText='Synthetic-one-time-credential-123!'}
                }
                if ($Method -eq 'GET') {
                    if ($fixture.BadApplicationReadback -and $fixture.Trusts.Count) {
                        $other = $fixture.App.Clone()
                        $other.id = [guid]::NewGuid().ToString()
                        return $other
                    }
                    return $fixture.App
                }
                if ($Method -eq 'PATCH') {
                    $patch = $Body | ConvertFrom-Json -AsHashtable
                    if ($patch.ContainsKey('web')) {
                        if ($patch.web.ContainsKey('implicitGrantSettings')) {
                            if ($Side -ne 'destination') { throw 'Unexpected source token change' }
                            if (!$fixture.IgnoreIdTokenChange) { $fixture.App.web.implicitGrantSettings = $patch.web.implicitGrantSettings }
                        }
                        $fixture.App.web.redirectUris = @($patch.web.redirectUris | Where-Object {
                            !$fixture.MissingWebsiteCallback -or $_ -notlike '*/.auth/*'
                        })
                    }
                    if ($patch.ContainsKey('requiredResourceAccess')) { $fixture.App.requiredResourceAccess = $patch.requiredResourceAccess }
                    if ($patch.ContainsKey('appRoles')) {
                        if ($Side -ne 'destination') { throw 'Unexpected source app role write' }
                        if ($patch.appRoles | Where-Object { $_.ContainsKey('origin') }) { throw 'Read-only origin in app role' }
                        $fixture.App.appRoles = $patch.appRoles
                        if ($fixture.BadRoleReadback) { $fixture.App.appRoles[0].id = [guid]::NewGuid().ToString() }
                    }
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

    It 'lists the manual PostDeploy settings and verifies portal changes without graph writes' {
        $null = & $entry @run
        $run.Phase = 'PostDeploy'
        $failure = { & $entry @run -GraphReadOnly } | Should -Throw '*Missing settings*' -PassThru
        $message = $failure.Exception.Message
        $callback = "https://fixture.azurestaticapps.net/auth/$Side/callback"
        $message.Contains($callback) | Should -BeTrue
        $message | Should -Not -Match 'existing.example.test|password|secretText'
        $fixture.App.web.redirectUris += $callback
        if ($Side -eq 'destination') {
            $website = 'https://fixture.azurestaticapps.net/.auth/login/aad/callback'
            $message.Contains($website) | Should -BeTrue
            $message | Should -Match 'Enable ID tokens'
            $fixture.App.web.redirectUris += $website
            $fixture.App.web.implicitGrantSettings.enableIdTokenIssuance = $true
            # Missing trusts alone must also block all writes.
            { & $entry @run -GraphReadOnly } | Should -Throw '*Federated credentials*'
            foreach ($workload in 'swa','worker') {
                $subject = $fixture.Deployment[$workload + 'PrincipalId']
                $message.Contains($subject) | Should -BeTrue
                $fixture.Trusts += @{name="spmove-test-$workload"; issuer="https://login.microsoftonline.com/$ExpectedTenant/v2.0"
                    subject=$subject; audiences=@('api://AzureADTokenExchange')}
            }
        } else {
            $message | Should -Not -Match 'Federated credentials|Enable ID tokens|/.auth/login'
        }
        $result = & $entry @run -GraphReadOnly
        $result.ConfigurationVerified | Should -BeTrue
        $result.ApplicationUpdated | Should -BeFalse
        # Only the preceding writable PreDeploy PATCH was allowed.
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 1 -Exactly
    }

    It 'persists registration IDs during PreDeploy and adds the deployed callback during PostDeploy' {
        $first = & $entry @run
        $first.WebCallback | Should -BeNullOrEmpty
        $saved = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
        $saved.destinationDelegatedClientId | Should -Be '89043e56-b073-4bda-9271-fe65fa5c485b'
        $run.Phase='PostDeploy'
        $second = & $entry @run
        $second.WebCallback | Should -Be ("https://fixture.azurestaticapps.net/auth/{0}/callback" -f $Side.ToLowerInvariant())
        $fixture.App.web.redirectUris | Should -Contain 'https://existing.example.test/callback'
        if ($Side -eq 'source') {
            @($fixture.App.web.redirectUris).Count | Should -Be 2
            $fixture.App.appRoles.Count | Should -Be 0
            $second.WebsiteCallback | Should -BeNullOrEmpty
            $second.WebsiteIdTokensEnabled | Should -BeNullOrEmpty
            $fixture.App.web.implicitGrantSettings.enableIdTokenIssuance | Should -BeFalse
            $fixture.Trusts.Count | Should -Be 0
        } else {
            @($fixture.App.web.redirectUris).Count | Should -Be 3
            $second.WebsiteCallback | Should -BeExactly 'https://fixture.azurestaticapps.net/.auth/login/aad/callback'
            $fixture.App.web.redirectUris | Should -Contain $second.WebsiteCallback
            $second.WebsiteIdTokensEnabled | Should -BeTrue
            $fixture.App.web.implicitGrantSettings.enableAccessTokenIssuance | Should -BeFalse
            $fixture.Trusts.Count | Should -Be 2
            foreach ($workload in 'swa','worker') {
                $trust = $fixture.Trusts | Where-Object { $_.name -ceq "spmove-test-$workload" }
                $trust.issuer | Should -BeExactly "https://login.microsoftonline.com/$ExpectedTenant/v2.0"
                $trust.subject | Should -BeExactly $fixture.Deployment[$workload + 'PrincipalId']
                $trust.audiences.Count | Should -Be 1
                $trust.audiences[0] | Should -BeExactly 'api://AzureADTokenExchange'
            }
        }
        $again = & $entry @run
        $again.ApplicationUpdated | Should -BeFalse
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'POST' } -Times $fixture.Trusts.Count -Exactly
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

    if ($Side -eq 'destination') {
        It 'repairs missing Web ID tokens after a previous PostDeploy without altering existing grants or trusts' {
            & $entry @run | Out-Null
            $fixture.App.web.implicitGrantSettings.enableIdTokenIssuance | Should -BeFalse
            $run.Phase = 'PostDeploy'
            & $entry @run | Out-Null
            $fixture.App.web.implicitGrantSettings.enableIdTokenIssuance = $false
            $fixture.App.web.implicitGrantSettings.enableAccessTokenIssuance = $true
            $result = & $entry @run
            $result.ApplicationUpdated | Should -BeTrue
            $result.WebsiteIdTokensEnabled | Should -BeTrue
            $fixture.App.web.implicitGrantSettings.enableAccessTokenIssuance | Should -BeTrue
            (& $entry @run).ApplicationUpdated | Should -BeFalse
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'POST' } -Times 2 -Exactly
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'PATCH' } -Times 3 -Exactly
        }

        It 'refuses a missing or unconfirmed Web ID token setting' {
            & $entry @run | Out-Null
            $run.Phase = 'PostDeploy'
            $fixture.IgnoreIdTokenChange = $true
            { & $entry @run } | Should -Throw '*Web token settings readback failed*'
            $fixture.App.web.implicitGrantSettings.Remove('enableAccessTokenIssuance')
            { & $entry @run } | Should -Throw '*Cannot verify the destination Web token settings*'
        }

        It 'reuses matching administrator trusts and preserves unrelated entries' {
            & $entry @run | Out-Null
            $run.Phase='PostDeploy'
            $fixture.Trusts = @(
                @{name='unrelated';issuer='https://other.invalid';subject='other';audiences=@('other')}
                @{name='existing';issuer="https://login.microsoftonline.com/$ExpectedTenant/v2.0";subject=$fixture.Deployment.swaPrincipalId;audiences=@('api://AzureADTokenExchange')}
            )
            $result = & $entry @run
            $result.FederatedSubjects.Count | Should -Be 2
            $fixture.Trusts.Count | Should -Be 3
            $fixture.Trusts.name | Should -Contain 'unrelated'
            $fixture.Trusts.name | Should -Contain 'existing'
            $fixture.Trusts.name | Should -Contain 'spmove-test-worker'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'POST' } -Times 1 -Exactly
        }

        It 'refuses a conflicting issuer, subject or audience before changing callbacks or trusts' {
            & $entry @run | Out-Null
            $run.Phase='PostDeploy'
            foreach ($field in 'issuer','subject','audiences') {
                $trust = @{name='spmove-test-worker';issuer="https://login.microsoftonline.com/$ExpectedTenant/v2.0"
                           subject=$fixture.Deployment.workerPrincipalId;audiences=@('api://AzureADTokenExchange')}
                $trust[$field] = if ($field -eq 'audiences') { @('api://AzureADTokenExchange','other') } else { 'other' }
                $fixture.Trusts = @($trust)
                { & $entry @run } | Should -Throw '*Conflicting federated*'
            }
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 1 -Exactly
        }

        It 'rejects a switched identity or missing destination handoff before a trust write' {
            & $entry @run | Out-Null
            $run.Phase='PostDeploy'
            $deployment = $fixture.Deployment.Clone()
            $deployment.workerClientId = $fixture.Deployment.swaClientId
            $deployment.swaClientId = $fixture.Deployment.workerClientId
            $deployment | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'deployment.json')
            { & $entry @run } | Should -Throw '*Unexpected deployed identity*'
            $deployment.Remove('workerPrincipalId')
            $deployment | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'deployment.json')
            { & $entry @run } | Should -Throw '*deployment ID*'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 1 -Exactly
        }

        It 'requires registration, both callback and both trust readbacks' {
            & $entry @run | Out-Null
            $run.Phase='PostDeploy'
            $fixture.MissingWebsiteCallback = $true
            { & $entry @run } | Should -Throw '*callback verification failed*'
            $fixture.MissingWebsiteCallback = $false
            $fixture.Trusts = @()
            $fixture.BadApplicationReadback = $true
            { & $entry @run } | Should -Throw '*Application readback mismatch*'
            $fixture.BadApplicationReadback = $false
            $fixture.Trusts = @()
            $fixture.MissingTrustReadback = $true
            { & $entry @run } | Should -Throw '*readback incomplete*'
            $fixture.MissingTrustReadback = $false
            $fixture.BadTrustReadback = $true
            { & $entry @run } | Should -Throw '*Conflicting federated*'
        }

        It 'adds stable enabled user roles once and makes no grant, consent or credential writes' {
            $first = & $entry @run
            $first.UserRoleIds.Operator | Should -BeExactly '1ae63d45-b4fa-5450-b709-799fae6adfac'
            $first.UserRoleIds.Administrator | Should -BeExactly '82ab49f9-9eaa-5233-a8f4-e0a3f9032d3d'
            @($fixture.App.appRoles).Count | Should -Be 2
            foreach ($role in $fixture.App.appRoles) {
                $role.allowedMemberTypes.Count | Should -Be 1
                $role.allowedMemberTypes[0] | Should -BeExactly 'User'
                $role.isEnabled | Should -BeTrue
            }
            $second = & $entry @run
            $second.ApplicationUpdated | Should -BeFalse
            $second.UserRoleIds.Operator | Should -Be $first.UserRoleIds.Operator
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 1 -Exactly
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'PATCH' -and $Uri -like '*/applications(appId=*' } -Times 1 -Exactly
        }

        It 'preserves existing role IDs, unrelated application roles and unrelated permissions' {
            $existing = [guid]::NewGuid().ToString()
            $unrelated = [guid]::NewGuid().ToString()
            $fixture.App.appRoles = @(
                @{id=$existing;value='Operator';description='Original';displayName='Local name';allowedMemberTypes=@('User');isEnabled=$true;origin='Application'}
                @{id=$unrelated;value='Export';description='Keep';displayName='Export';allowedMemberTypes=@('Application');isEnabled=$false;origin='Application'}
            )
            $fixture.App.requiredResourceAccess = @(@{resourceAppId='unrelated';resourceAccess=@(@{id='original';type='Role'})})
            $result = & $entry @run
            $result.UserRoleIds.Operator | Should -Be $existing
            $fixture.App.appRoles.Count | Should -Be 3
            $fixture.App.appRoles[0].displayName | Should -BeExactly 'Local name'
            $fixture.App.appRoles[1].id | Should -Be $unrelated
            $fixture.App.appRoles[1].isEnabled | Should -BeFalse
            $fixture.App.requiredResourceAccess[0].resourceAccess[0].id | Should -BeExactly 'original'
            $fixture.App.requiredResourceAccess[0].resourceAccess[0].type | Should -BeExactly 'Role'
        }

        It 'stops before the first write for conflicting role definitions, IDs or exposed scopes' {
            $role = @{id=[guid]::NewGuid().ToString();value='Operator';allowedMemberTypes=@('User');isEnabled=$true}
            foreach ($change in @(@{isEnabled=$false}, @{allowedMemberTypes=@('Application','User')},
                                  @{value='operator'}, @{id='82ab49f9-9eaa-5233-a8f4-e0a3f9032d3d'})) {
                $invalid = $role.Clone()
                foreach ($key in $change.Keys) { $invalid[$key] = $change[$key] }
                $fixture.App.appRoles = @($invalid)
                { & $entry @run } | Should -Throw '*Conflicting destination app role*'
            }
            $fixture.App.appRoles = @($role, $role)
            { & $entry @run } | Should -Throw '*Conflicting destination app role*'
            $fixture.App.appRoles = @()
            $fixture.App.api = @{oauth2PermissionScopes=@(@{value='Administrator'})}
            { & $entry @run } | Should -Throw '*Conflicting destination app role*'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
        }

        It 'refuses a role readback mismatch without recording a false registration binding' {
            $fixture.BadRoleReadback = $true
            { & $entry @run } | Should -Throw '*role ID readback mismatch*'
            $saved = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
            $saved.destinationDelegatedApplicationObjectId | Should -BeNullOrEmpty
        }
    }

    It 'rejects credential issuance in PostDeploy before reaching Graph' {
        $run.Phase='PostDeploy'
        { & $entry @run -CreateClientSecret } | Should -Throw '*requires -Phase PreDeploy and -Side*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    if ($Side -eq 'source') {
        It 'issues only an explicitly requested source credential and preserves existing credentials' {
            $inputVariable='SPMOVE_SOURCE_CLIENT_SECRET'
            $fixture.App.passwordCredentials=@(@{keyId='legacy-key';displayName='existing-source-credential';endDateTime=[datetimeoffset]::UtcNow.AddDays(30).ToString('o')})
            $result = & $entry @run -CreateClientSecret
            $result.ClientSecretCreated | Should -BeTrue
            $result.HasUnexpiredClientSecret | Should -BeTrue
            $result.SecretInputVariable | Should -Be $inputVariable
            [Environment]::GetEnvironmentVariable($inputVariable) | Should -BeExactly 'Synthetic-one-time-credential-123!'
            ($result | ConvertTo-Json) | Should -Not -Match 'Synthetic-one-time'
            { & $entry @run -CreateClientSecret } | Should -Throw '*already contains an input*'
            [Environment]::SetEnvironmentVariable($inputVariable,$null)
            { & $entry @run -CreateClientSecret } | Should -Throw '*already*'
            $fixture.App.passwordCredentials.keyId | Should -Contain 'legacy-key'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/addPassword' } -Times 1 -Exactly
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -eq 'DELETE' } -Times 0 -Exactly
        }

        It 'refuses credential creation when the matching input is already available' {
            $env:SPMOVE_SOURCE_CLIENT_SECRET='Synthetic-existing-input-123!'
            { & $entry @run -CreateClientSecret } | Should -Throw '*already contains an input*'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
        }
    } else {
        It 'rejects destination issuance before making any Graph request' {
            { & $entry @run -CreateClientSecret } | Should -Throw '*requires -Phase PreDeploy and -Side Source*'
            Should -Invoke Get-MgContext -Times 0 -Exactly
            Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
        }

        It 'leaves old credentials alone during both destination phases' {
            $fixture.App.passwordCredentials=@(@{keyId='preserved'})
            foreach ($phase in 'PreDeploy','PostDeploy') {
                $run.Phase=$phase
                $result = & $entry @run
                $result.ClientSecretCreated | Should -BeFalse
                $result.SecretInputVariable | Should -BeNullOrEmpty
                $result.HasUnexpiredClientSecret | Should -BeNullOrEmpty
            }
            $fixture.App.passwordCredentials.keyId | Should -Contain 'preserved'
            Should -Invoke Invoke-MgGraphRequest -ParameterFilter {
                $Method -eq 'DELETE' -or $Uri -match 'passwordCredentials|addPassword|removePassword'
            } -Times 0 -Exactly
        }
    }
}
