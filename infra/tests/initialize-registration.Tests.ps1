Describe 'First installation and interrupted trial recovery' {
    BeforeAll {
        Import-Module Microsoft.Graph.Authentication
        $scripts = New-Item -ItemType Directory -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/*.ps1" -Destination $scripts
        $entry = Join-Path $scripts 'entra.ps1'

        function Get-TestRegistration {
            param([string]$Key)
            return @{
                id=[guid]::NewGuid().ToString(); appId=[guid]::NewGuid().ToString()
                uniqueName=$Key; displayName='Reader selected by key'; signInAudience='AzureADMyOrg'
                web=@{redirectUris=@('https://existing.example.test/callback')}
                requiredResourceAccess=@(); passwordCredentials=@(); appRoles=@()
            }
        }
        function Get-TestPrincipal {
            param($Application, $Tenant)
            return @{id=[guid]::NewGuid().ToString(); appId=$Application.appId
                     servicePrincipalType='Application'; appOwnerOrganizationId=$Tenant}
        }
        function Invoke-FailedTestRequest {
            param([int]$Status)
            $response = [System.Net.Http.HttpResponseMessage]::new([System.Net.HttpStatusCode]$Status)
            throw [Microsoft.PowerShell.Commands.HttpResponseException]::new("Graph HTTP $Status", $response)
        }
    }

    BeforeEach {
        $instance = 'install-' + [guid]::NewGuid().ToString('N')
        $folder = "$TestDrive/infra/instances/$instance"
        $record = Join-Path $folder 'predeploy.json'
        $web = [guid]::NewGuid().ToString()
        $source = [guid]::NewGuid().ToString()
        $destination = [guid]::NewGuid().ToString()
        $start = @{
            Instance=$instance; Phase='PreDeploy'; Side='Source'; Initialize=$true
            SourceTenantId=$source; DestinationTenantId=$destination
            SourceSiteId="example.sharepoint.com,$([guid]::NewGuid()),$web"
        }
        $trialKey = "spmove-$instance-$destination-$web-reader"
        $fixture = @{
            Tenant=$source; Writes=@(); Apps=@{}; Principals=@{}
            Resource=@{
                oauth2PermissionScopes=@('User.Read','Sites.FullControl.All','AllSites.FullControl' | ForEach-Object {
                    @{value=$_;id=[guid]::NewGuid().ToString();isEnabled=$true}
                })
                appRoles=@(@{value='Sites.Selected';id=[guid]::NewGuid().ToString();isEnabled=$true})
            }
        }
        Mock Get-MgContext { @{AuthType='UserProvidedAccessToken'} }
        Mock Invoke-MgGraphRequest {
            $uriText = $Uri.ToString()
            if ($Method -ne 'GET') { $fixture.Writes += $uriText }
            if ($Method -eq 'GET' -and $uriText -like '*/organization?*') { return @{value=@(@{id=$fixture.Tenant})} }
            $app = $fixture.Apps[$fixture.Tenant]
            if ($uriText -match "/applications\(uniqueName='([^']+)'\)") {
                $key = $Matches[1]
                if ($Method -eq 'GET') {
                    if ($fixture.FailLookup) { Invoke-FailedTestRequest -Status $fixture.FailLookup }
                    if (!$app) { Invoke-FailedTestRequest -Status 404 }
                    return $app
                }
                if ($Method -eq 'PATCH' -and $Headers.Prefer -eq 'create-if-missing' -and !$app) {
                    $payload = $Body | ConvertFrom-Json
                    if (!$payload.displayName -or $payload.signInAudience -ne 'AzureADMyOrg') { throw 'Invalid create request' }
                    $fixture.Apps[$fixture.Tenant] = Get-TestRegistration -Key $key
                    if ($fixture.LostResponse) { throw 'Lost app response' }
                    return
                }
            }
            if ($uriText -match "/applications\(appId='([^']+)'\)") {
                if (!$app -or $app.appId -ne $Matches[1]) { Invoke-FailedTestRequest -Status 404 }
                if ($Method -eq 'GET') { return $app }
                if ($Method -eq 'PATCH') {
                    if ($fixture.DenyAppUpdate) { Invoke-FailedTestRequest -Status 403 }
                    $patch = $Body | ConvertFrom-Json -AsHashtable
                    if ($patch.Keys | Where-Object { $_ -notin 'requiredResourceAccess','appRoles' }) { throw 'Unexpected app update' }
                    if ($patch.requiredResourceAccess -and !$fixture.IgnorePermissions) { $app.requiredResourceAccess = $patch.requiredResourceAccess }
                    if ($patch.appRoles) { $app.appRoles = $patch.appRoles }
                    return
                }
            }
            if ($Method -eq 'GET' -and $uriText -match "/servicePrincipals\(appId='([^']+)'\)") {
                if ($Matches[1] -eq $app.appId) {
                    if (!$fixture.Principals[$fixture.Tenant]) { Invoke-FailedTestRequest -Status 404 }
                    return $fixture.Principals[$fixture.Tenant]
                }
                return $fixture.Resource
            }
            if ($Method -eq 'POST' -and $uriText.EndsWith('/servicePrincipals')) {
                if ($fixture.Principals[$fixture.Tenant] -or ($Body | ConvertFrom-Json).appId -ne $app.appId) {
                    throw 'Unexpected principal creation'
                }
                $fixture.Principals[$fixture.Tenant] = Get-TestPrincipal -Application $app -Tenant $fixture.Tenant
                return $fixture.Principals[$fixture.Tenant]
            }
            throw "Unexpected Graph request $Method $Uri"
        }
    }
    AfterEach {
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter {
            $Uri -match '/sites/|/permissions|/addPassword|/appRoleAssign|/oauth2PermissionGrants' -or $Method -eq 'DELETE'
        } -Times 0 -Exactly
    }

    It 'creates separate tenant registrations and hands off verified non-secret IDs' {
        $reader = & $entry @start
        $reader.ConfigurationVerified | Should -BeTrue
        $reader.ClientSecretCreated | Should -BeFalse
        $fixture.Apps[$source].uniqueName | Should -BeExactly $trialKey
        $reader.Permissions | Should -Match 'Role:Sites.Selected'
        $fixture.Tenant = $destination
        $website = & $entry -Phase PreDeploy -Instance $instance -Side Destination -Initialize
        $website.ConfigurationVerified | Should -BeTrue
        $website.ClientId | Should -Not -Be $reader.ClientId
        $website.UserRoleIds.Keys | Should -Contain 'Administrator'
        $website.UserRoleIds.Keys | Should -Contain 'Operator'
        $website.Permissions | Should -Not -Match 'Role:'
        $saved = Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
        $saved.sourceSiteId | Should -BeExactly $start.SourceSiteId
        $saved.sourceClientId | Should -Be $reader.ClientId
        $saved.sourceApplicationObjectId | Should -Be $reader.ApplicationObjectId
        $saved.sourcePrincipalId | Should -Be $fixture.Principals[$source].id
        $saved.destinationDelegatedClientId | Should -Be $website.ClientId
        $saved.destinationDelegatedApplicationObjectId | Should -Be $website.ApplicationObjectId
        $saved.destinationPrincipalId | Should -Be $fixture.Principals[$destination].id
        (Get-Content -Raw -LiteralPath $record) | Should -Not -Match 'secret|password|token|credential'
        $fixture.Writes.Count | Should -Be 6
        $before = (Get-FileHash $record).Hash
        (& $entry -Phase PreDeploy -Instance $instance -Side Destination -Initialize).ApplicationUpdated | Should -BeFalse
        $fixture.Tenant = $source
        (& $entry @start).ApplicationUpdated | Should -BeFalse
        $fixture.Writes.Count | Should -Be 6
        (Get-FileHash $record).Hash | Should -BeExactly $before
    }

    It 'diagnoses only missing portal settings and binds the same client after manual setup without Graph writes' {
        $null = & $entry @start
        $before = (Get-FileHash $record).Hash
        $fixture.Tenant = $destination
        $fixture.Writes = @()
        $portal = Get-TestRegistration -Key ''
        $portal.uniqueName = $null
        $portal.appRoles = @(@{id=[guid]::NewGuid().ToString();value='Operator';allowedMemberTypes=@('User');isEnabled=$true})
        $scopes = $fixture.Resource.oauth2PermissionScopes
        $portal.requiredResourceAccess = @(
            @{resourceAppId='00000003-0000-0000-c000-000000000000';resourceAccess=@(@{id=$scopes[0].id;type='Scope'})}
        )
        $fixture.Apps[$destination] = $portal
        $fixture.Principals[$destination] = Get-TestPrincipal -Application $portal -Tenant $destination
        $check = @{Phase='PreDeploy';Side='Destination';Initialize=$true;Instance=$instance;ClientId=$portal.appId;GraphReadOnly=$true}
        $failure = { & $entry @check } | Should -Throw '*Missing settings*' -PassThru
        $message = $failure.Exception.Message
        $message | Should -Match 'Microsoft Graph > Delegated > Sites.FullControl.All'
        $message | Should -Match 'SharePoint > Delegated > AllSites.FullControl'
        $message | Should -Match 'Users/Groups > Value = Administrator'
        $message | Should -Not -Match 'Operator|User.Read|Sites.Selected'
        (Get-FileHash $record).Hash | Should -BeExactly $before

        $portal.appRoles += @{id=[guid]::NewGuid().ToString();value='Administrator';allowedMemberTypes=@('User');isEnabled=$true}
        $portal.requiredResourceAccess[0].resourceAccess += @{id=$scopes[1].id;type='Scope'}
        $portal.requiredResourceAccess += @{resourceAppId='00000003-0000-0ff1-ce00-000000000000';resourceAccess=@(@{id=$scopes[2].id;type='Scope'})}
        $result = & $entry @check
        $result.ConfigurationVerified | Should -BeTrue
        $result.ApplicationUpdated | Should -BeFalse
        $result.UserRoleIds.Administrator | Should -Be $portal.appRoles[1].id
        $fixture.Writes.Count | Should -Be 0
        (Get-Content -Raw -LiteralPath $record | ConvertFrom-Json).destinationDelegatedClientId | Should -BeExactly $portal.appId
    }

    It 'never creates an app, a principal or a secret during a read-only Graph check' {
        { & $entry @start -GraphReadOnly -CreateClientSecret } | Should -Throw '*cannot issue*'
        { & $entry @start -GraphReadOnly } | Should -Throw '*Application missing*'
        $fixture.Apps[$source] = Get-TestRegistration -Key $trialKey
        { & $entry @start -GraphReadOnly } | Should -Throw '*service principal is missing*'
        $fixture.Writes.Count | Should -Be 0
        Test-Path -LiteralPath $record | Should -BeFalse
        Test-Path -LiteralPath "$folder/main.bicepparam" | Should -BeFalse
    }

    It 'identifies the intended settings when Graph denies the application PATCH' {
        $null = & $entry @start
        $before = (Get-FileHash $record).Hash
        $fixture.Tenant = $destination
        $fixture.Writes = @()
        $fixture.DenyAppUpdate = $true
        $app = Get-TestRegistration -Key ''
        $fixture.Apps[$destination] = $app
        $fixture.Principals[$destination] = Get-TestPrincipal -Application $app -Tenant $destination
        { & $entry -Phase PreDeploy -Side Destination -Initialize -Instance $instance -ClientId $app.appId } |
            Should -Throw '*HTTP 403*GraphReadOnly*Sites.FullControl.All*User.Read*AllSites.FullControl*Operator*Administrator*'
        $fixture.Writes.Count | Should -Be 1
        (Get-FileHash $record).Hash | Should -BeExactly $before
    }

    It 'recovers the exact trial key after app and principal creation without requesting a site grant' {
        $app = Get-TestRegistration -Key $trialKey
        $fixture.Apps[$source] = $app
        $fixture.Principals[$source] = Get-TestPrincipal -Application $app -Tenant $source
        $reader = & $entry @start
        $reader.ClientId | Should -Be $app.appId
        $reader.ServicePrincipalId | Should -Be $fixture.Principals[$source].id
        $fixture.Writes.Count | Should -Be 1
        $fixture.Writes[0] | Should -BeExactly "https://graph.microsoft.com/v1.0/applications(appId='$($app.appId)')"
        $app.web.redirectUris[0] | Should -BeExactly 'https://existing.example.test/callback'
    }

    It 'reuses a created application after an interrupted response and finishes its missing principal' {
        $fixture.LostResponse=$true
        { & $entry @start } | Should -Throw '*Lost app response*'
        Test-Path -LiteralPath $record | Should -BeFalse
        $createdId=$fixture.Apps[$source].appId
        $fixture.LostResponse=$false
        (& $entry @start).ClientId | Should -Be $createdId
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/applications(uniqueName=*' -and $Method -eq 'PATCH' } -Times 1 -Exactly
    }

    It 'binds an explicit existing client without using a generated key or falling back to creation' {
        $app = Get-TestRegistration -Key 'external'
        $fixture.Apps[$source] = $app
        { & $entry @start -ClientId ([guid]::NewGuid()) } | Should -Throw '*not found*'
        $fixture.Writes.Count | Should -Be 0
        (& $entry @start -ClientId $app.appId).ClientId | Should -Be $app.appId
        { & $entry @start -ClientId ([guid]::NewGuid()) } | Should -Throw '*client ID disagrees*'
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Uri -like '*/applications(uniqueName=*' } -Times 0 -Exactly
    }

    It 'stops on Graph HTTP <_> without attempting to create anything' -ForEach @(403,429,503) {
        $fixture.FailLookup=$_
        { & $entry @start } | Should -Throw '*Graph HTTP*'
        $fixture.Writes.Count | Should -Be 0
        Test-Path -LiteralPath $record | Should -BeFalse
    }

    It 'rejects the wrong tenant and malformed site or phase before any write' {
        $fixture.Tenant = $destination
        { & $entry @start } | Should -Throw '*existing Graph session*'
        $fixture.Tenant = $source
        foreach ($site in 'https://example.sharepoint.com', "other.com,$web,$web", "example.sharepoint.com,broken,$web",
            "example.sharepoint.com,$web,$web,extra", "example.sharepoint.com, $web,$web", "example.sharepoint.com,$web,$([guid]::Empty)") {
            $start.SourceSiteId=$site
            { & $entry @start } | Should -Throw '*SourceSiteId*'
        }
        $start.Phase='PostDeploy'
        { & $entry @start } | Should -Throw '*Initialize requires PreDeploy*'
        Should -Invoke Get-MgContext -Exactly -Times 1
        $fixture.Writes.Count | Should -Be 0
    }

    It 'leaves no registration file when permission readback fails' {
        $fixture.IgnorePermissions=$true
        { & $entry @start } | Should -Throw '*Permission verification failed*'
        Test-Path -LiteralPath $record | Should -BeFalse
        Test-Path -LiteralPath "$folder/main.bicepparam" | Should -BeFalse
    }

    It 'generates private installation defaults and preserves later parameter customizations on both sides' {
        $null = & $entry @start
        $path = Join-Path $folder 'main.bicepparam'
        $initial = Get-Content -Raw -LiteralPath $path
        $initial.Contains("using '../../main.bicep'") | Should -BeTrue
        $initial.Contains("param instance = '$instance'") | Should -BeTrue
        foreach ($name in 'SOURCE_TENANT_ID','SOURCE_CLIENT_ID','SOURCE_SITE_ID','DESTINATION_DELEGATED_CLIENT_ID') {
            $initial.Contains("readEnvironmentVariable('SPMOVE_$name')") | Should -BeTrue
        }
        $initial.Contains("readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET', '')") | Should -BeTrue
        $initial | Should -Not -Match 'storageOperatorIp|deployRbac|deploySecrets|workerUpdateStrategy|Legacy|DESTINATION_DELEGATED_CLIENT_SECRET|devtestspmove'
        $initial.Replace('westeurope','northeurope') | Set-Content -NoNewline -LiteralPath $path
        $before = (Get-FileHash $path).Hash
        $null = & $entry @start
        $fixture.Tenant = $destination
        $null = & $entry -Phase PreDeploy -Instance $instance -Side Destination -Initialize
        (Get-FileHash $path).Hash | Should -BeExactly $before
    }

    It 'rejects malformed, multitenant and unrelated app results before creating a principal' {
        $app = Get-TestRegistration -Key 'some-other-key'
        $fixture.Apps[$source] = $app
        { & $entry @start } | Should -Throw '*single-tenant registration*'
        $app.uniqueName = $trialKey
        $app.signInAudience = 'AzureADMultipleOrgs'
        { & $entry @start } | Should -Throw '*single-tenant registration*'
        $app.id = $null
        { & $entry @start } | Should -Throw '*incomplete registration*'
        $fixture.Writes.Count | Should -Be 0
        Test-Path -LiteralPath $record | Should -BeFalse
    }

    It 'cannot use initialization to replace missing bindings of a deployed installation' {
        $null = & $entry @start
        $fixture.Tenant = $destination
        $fixture.Writes = @()
        $deployment = Join-Path $folder 'deployment.json'
        @{instance=$instance; sourceTenantId=$source; destinationTenantId=$destination
          destinationDelegatedClientId=[guid]::NewGuid().ToString()} | ConvertTo-Json | Set-Content -LiteralPath $deployment
        { & $entry -Phase PreDeploy -Instance $instance -Side Destination -Initialize } | Should -Throw '*original registration*'
        $fixture.Tenant = $source
        Remove-Item -LiteralPath $record
        { & $entry @start } | Should -Throw '*original predeploy.json*'
        $fixture.Writes.Count | Should -Be 0
    }

    It 'protects a saved site, application and principal from rebinding' {
        $null = & $entry @start
        $before = (Get-FileHash $record).Hash
        $fixture.Writes=@()
        $original = $start.SourceSiteId
        $start.SourceSiteId = "example.sharepoint.com,$web,$web"
        { & $entry @start } | Should -Throw '*site ID disagrees*'
        $start.SourceSiteId=$original
        $fixture.Principals[$source].appOwnerOrganizationId=$destination
        { & $entry @start } | Should -Throw '*confirm the application service principal*'
        $fixture.Principals.Remove($source)
        { & $entry @start } | Should -Throw '*recorded service principal is missing*'
        $fixture.Apps.Remove($source)
        { & $entry @start } | Should -Throw '*application was not found*'
        $fixture.Writes.Count | Should -Be 0
        (Get-FileHash $record).Hash | Should -BeExactly $before
    }
}
