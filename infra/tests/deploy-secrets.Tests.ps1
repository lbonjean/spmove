Describe 'Bicep secret deployment inputs' {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
        # A local command surface keeps these tests entirely offline.
        function az { param([Parameter(ValueFromRemainingArguments)][string[]]$Arguments) }
        $instancePath = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/instances/test"
        $scripts = New-Item -ItemType Directory -Force -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/deploy.ps1","$PSScriptRoot/../scripts/deployment-handoff.ps1","$PSScriptRoot/../scripts/worker-permissions.ps1.template" -Destination $scripts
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
        $fixture.keyReads = 0
        $fixture.authReads = 0
        $fixture.linkReads = 0
        $fixture.pendingReads = 0
        $fixture.actual = $fixture.deployment.Clone()
        $record = Join-Path $instancePath 'deployment.json'
        if (Test-Path -LiteralPath $record) { Remove-Item -LiteralPath $record }
        $parameterPath = Join-Path $instancePath 'main.bicepparam'
        "using '../../main.bicep'" | Set-Content -LiteralPath $parameterPath
        @{
            instance='test'; sourceTenantId=$sourceTenant;destinationTenantId=$tenant
            sourceClientId=$sourceClient;sourceApplicationObjectId=[guid]::NewGuid().ToString()
            sourceSiteId='fixture.sharepoint.com,site,web'
            destinationDelegatedClientId=$destinationClient;destinationDelegatedApplicationObjectId=[guid]::NewGuid().ToString()
        } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'predeploy.json')
        $parameters=@{Instance='test';ResourceGroup='test-rg';SubscriptionId=[guid]$subscription;NoGhContext=$true}
        Mock Read-Host { throw 'Unexpected prompt.' }
        Mock Start-Sleep { }
        Mock Write-Host { }
        Mock az {
            $global:LASTEXITCODE=0
            if ($Arguments[0] -ne 'deployment' -and ($env:SPMOVE_SOURCE_CLIENT_SECRET -or $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET)) {
                throw 'Deployment input exposed to an unrelated CLI call.'
            }
            if ($Arguments[0] -eq 'account') { return (@{id=$subscription;tenantId=$tenant} | ConvertTo-Json) }
            if ($Arguments[0] -eq 'deployment') {
                if ($Arguments -match 'linked-backend-auth\.bicep$') {
                    if ($env:SPMOVE_SOURCE_CLIENT_SECRET -or $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET) { throw 'Secret exposed to protection step.' }
                    $fixture.protection = $Arguments
                    if ($fixture.denyProtection) { $global:LASTEXITCODE=1;return }
                    if (!$fixture.staleProtection) { $fixture.backend=New-TestLinkedBackend }
                    if ($fixture.replacedProvider) { $fixture.backend.identityProviders.azureStaticWebApps.registration.clientId='changed' }
                    return
                }
                $fixture.captured=@{
                    source=[Environment]::GetEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET')
                    destination=[Environment]::GetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET')
                    client=[Environment]::GetEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_ID')
                    arguments=$Arguments
                }
                if ($fixture.failDeployment) { $global:LASTEXITCODE=1;return }
                if ($fixture.applyProtection) { $fixture.backend=New-TestLinkedBackend }
                if ($fixture.removeReference) { $fixture.legacyPresent=$false }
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
            if ($Arguments[0] -eq 'rest' -and $Arguments[2] -eq 'post') {
                $query = 'keys(properties)'
                $checkActions = $fixture.captured -and ($Arguments -match '/sites/func-spmove-fixture/config/appsettings/list')
                if ($checkActions) {
                    $expected = if ($fixture.captured.arguments -contains 'enableJobActions=true') { 'true' } else { 'false' }
                    $query = "{names:keys(properties),matches:properties.SPMOVE_JOB_ACTIONS == '$expected'}"
                }
                if ($Arguments -cnotcontains $query -or $Arguments -notcontains $subscription) {
                    throw 'Read only setting names and the action switch comparison on this subscription.'
                }
                $fixture.keyReads++
                $sites = "https://management.azure.com/subscriptions/$subscription/resourceGroups/test-rg/providers/Microsoft.Web"
                if ($Arguments -contains "$sites/sites/func-spmove-fixture/config/appsettings/list?api-version=2025-03-01") {
                    $names = @('APPLICATIONINSIGHTS_CONNECTION_STRING','AzureWebJobsStorage__accountName',
                        'AzureWebJobsStorage__credential','AzureWebJobsStorage__clientId','AZURE_CLIENT_ID',
                        'SOURCE_TENANT_ID','SOURCE_CLIENT_ID','SOURCE_SITE_ID','SOURCE_CLIENT_SECRET',
                        'DESTINATION_TENANT_ID','DESTINATION_DELEGATED_CLIENT_ID')
                    if ($fixture.captured) { $names += 'SPMOVE_INSTANCE','SPMOVE_JOB_ACTIONS' }
                    if ($fixture.legacyPresent) { $names += 'DESTINATION_DELEGATED_CLIENT_SECRET' }
                    if ($fixture.extraWorker) { $names += 'OTHER_SETTING' }
                    if ($checkActions) {
                        return (@{names=$names; matches=(!$fixture.actionMismatch)} | ConvertTo-Json)
                    }
                    return (ConvertTo-Json -InputObject $names)
                }
                if ($Arguments -contains "$sites/staticSites/swa-spmove-fixture/listAppSettings?api-version=2025-03-01") {
                    if ($fixture.extraSite) { return '["OTHER_SETTING"]' }
                    if ($fixture.captured -and !$fixture.missingWebsiteSetting) {
                        return '["DESTINATION_DELEGATED_CLIENT_ID","OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID"]'
                    }
                    return '[]'
                }
                throw 'Unexpected settings read.'
            }
            if ($Arguments[0] -eq 'rest' -and $Arguments[2] -eq 'get') {
                $webId = "/subscriptions/$subscription/resourceGroups/test-rg/providers/Microsoft.Web"
                if ($Arguments -contains "https://management.azure.com$webId/staticSites/swa-spmove-fixture/linkedBackends?api-version=2025-03-01") {
                    $fixture.linkReads++
                    if ($fixture.emptyFirstLink -and $fixture.linkReads -eq 1) { return '{"value":[]}' }
                    if ($fixture.wrongLink) { return '{"value":[{"properties":{"backendResourceId":"/unrelated"}}]}' }
                    return (@{value=@(@{properties=@{backendResourceId="$webId/sites/func-spmove-fixture"}})} | ConvertTo-Json -Depth 6)
                }
                $expected = "https://management.azure.com/subscriptions/$subscription/resourceGroups/test-rg/providers/Microsoft.Web/sites/func-spmove-fixture/config/authsettingsV2?api-version=2025-03-01"
                if ($Arguments -notcontains $expected) { throw 'Unexpected authentication readback.' }
                $fixture.authReads++
                if ($fixture.denyAuthRead) { $global:LASTEXITCODE=1; return }
                if ($fixture.authReads -le $fixture.pendingReads) { return '{"platform":{"enabled":false}}' }
                if ($fixture.restoreDefaults -and $fixture.authReads -eq 2) {
                    $fixture.backend.globalValidation.unauthenticatedClientAction='RedirectToLoginPage'
                }
                return ($fixture.backend | ConvertTo-Json -Depth 6)
            }
            if ($Arguments[0] -eq 'keyvault') {
                if ($fixture.denyReadback) { $global:LASTEXITCODE=1;return $fixture.readbackError }
                $secretUri=$Arguments[[array]::IndexOf($Arguments,'--id')+1]
                if ($fixture.mismatch) { return ('mismatch' | ConvertTo-Json) }
                if (!$secretUri.EndsWith('/source-client-secret')) { throw 'Unexpected vault credential.' }
                return ($fixture.source | ConvertTo-Json)
            }
            throw 'Unexpected CLI operation.'
        }
    }
    AfterEach {
        foreach ($variable in $variableNames) { [Environment]::SetEnvironmentVariable($variable,$savedEnvironment[$variable]) }
    }

    It 'updates only the prepared application settings without deployment secrets or capacity changes' {
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        & $entry @parameters -ApplicationOnly -EnableJobActions
        $fixture.keyReads | Should -Be 4
        $fixture.captured.arguments | Should -Contain 'Incremental'
        $fixture.captured.arguments | Should -Contain 'enableJobActions=true'
        $fixture.captured.arguments | Should -Contain 'suffix=fixture'
        $fixture.captured.arguments -join ' ' | Should -Match 'application\.bicep '
        $fixture.captured.arguments -join ' ' | Should -Not -Match 'main\.bicepparam|deployRbac|deploySecrets|warmTransfer|Synthetic'
        $fixture.captured.source | Should -BeNullOrEmpty
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
    }

    It 'does not replace the handoff if Azure stores a differently cased job action switch' {
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $before = (Get-FileHash $record).Hash
        $fixture.actionMismatch = $true
        { & $entry @parameters -ApplicationOnly -EnableJobActions } | Should -Throw '*job action setting*'
        (Get-FileHash $record).Hash | Should -BeExactly $before
    }

    It 'requires a matching provisioned installation before updating settings' {
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*existing deployment*'
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $fixture.actual.swaClientId = [guid]::NewGuid().ToString()
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*identity readback*'
        $fixture.captured | Should -BeNullOrEmpty
    }

    It 'does not combine an application update with credentials, permission or capacity switches' {
        foreach ($switch in 'DeploySecrets','DeployRbac','WarmTransfer') {
            $additional = @{$switch=$true}
            { & $entry @parameters -ApplicationOnly @additional } | Should -Throw '*cannot change*'
        }
        $fixture.captured | Should -BeNullOrEmpty
    }

    It 'protects unknown settings on either host without showing the settings' {
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $fixture.extraWorker=$true
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*Worker application settings*'
        $fixture.extraWorker=$false
        $fixture.extraSite=$true
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*Website application settings*'
        $fixture.captured | Should -BeNullOrEmpty
    }

    It 'preserves the reviewed handoff when the website settings cannot be verified' {
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $before = (Get-FileHash $record).Hash
        $fixture.missingWebsiteSetting=$true
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*Website application settings*'
        $fixture.keyReads | Should -Be 4
        (Get-FileHash $record).Hash | Should -BeExactly $before
    }

    It 'accepts only unregistered defaults when preparing and enforces strict readback' {
        $fixture.deployment.keepLegacyDestinationReference = $true
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $fixture.legacyPresent=$true
        $fixture.backend.globalValidation.unauthenticatedClientAction='RedirectToLoginPage'
        $fixture.backend.identityProviders.legacyMicrosoftAccount=@{enabled=$true;registration=@{}}
        { & $entry @parameters -ApplicationOnly -EnableJobActions } | Should -Throw '*federated deployment*'
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*authentication is missing*'
        $fixture.captured | Should -BeNullOrEmpty
        $fixture.applyProtection=$true
        & $entry @parameters -ApplicationOnly -KeepLegacyDestinationReference
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=true'
        $fixture.keyReads | Should -Be 4
        (Get-Content $record -Raw | ConvertFrom-Json).keepLegacyDestinationReference | Should -BeTrue
    }

    It 'refuses a registered provider, an unknown provider or a surviving enabled default' {
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $fixture.legacyPresent=$true
        $fixture.backend.identityProviders.google=@{enabled=$true;registration=@{clientId='other'}}
        { & $entry @parameters -ApplicationOnly -KeepLegacyDestinationReference } | Should -Throw '*Unexpected authentication provider*'
        $fixture.backend.identityProviders.google.registration=@{}
        $fixture.backend.identityProviders.other=@{enabled=$true}
        { & $entry @parameters -ApplicationOnly -KeepLegacyDestinationReference } | Should -Throw '*Unexpected authentication provider*'
        $fixture.captured | Should -BeNullOrEmpty
        $null = $fixture.backend.identityProviders.Remove('other')
        { & $entry @parameters -ApplicationOnly -KeepLegacyDestinationReference } | Should -Throw '*Unexpected authentication provider*'
        $fixture.captured.arguments | Should -Contain 'keepLegacyDestinationReference=true'
    }

    It 'refuses to reintroduce a removed reference and checks its absence after the switch' {
        $fixture.deployment.keepLegacyDestinationReference = $true
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        { & $entry @parameters -ApplicationOnly -KeepLegacyDestinationReference } | Should -Throw '*Worker application settings*'
        $fixture.captured | Should -BeNullOrEmpty
        $fixture.legacyPresent=$true
        { & $entry @parameters -ApplicationOnly } | Should -Throw '*Worker application settings*'
        (Get-Content $record -Raw | ConvertFrom-Json).keepLegacyDestinationReference | Should -BeTrue
        $fixture.captured=$null
        $fixture.removeReference=$true
        & $entry @parameters -ApplicationOnly
        (Get-Content $record -Raw | ConvertFrom-Json).keepLegacyDestinationReference | Should -BeNullOrEmpty
    }

    It 'requires both verified registration bindings before handling secrets or deploying' {
        $path = Join-Path $instancePath 'predeploy.json'
        $registration = Get-Content -Raw -LiteralPath $path | ConvertFrom-Json -AsHashtable
        $sourceObject = $registration.sourceApplicationObjectId
        $registration.Remove('sourceApplicationObjectId')
        $registration | ConvertTo-Json | Set-Content -LiteralPath $path
        { & $entry @parameters -DeploySecrets } | Should -Throw '*source Entra PreDeploy*'
        $registration.sourceApplicationObjectId = $sourceObject
        $registration.Remove('destinationDelegatedApplicationObjectId')
        $registration | ConvertTo-Json | Set-Content -LiteralPath $path
        { & $entry @parameters -DeploySecrets } | Should -Throw '*destination Entra PreDeploy*'
        Should -Invoke az -ParameterFilter { $Arguments[0] -ne 'account' } -Times 0 -Exactly
        Should -Invoke Read-Host -Times 0 -Exactly
    }

    It 'requires local parameters for a full deployment and disallows legacy references on first install' {
        { & $entry @parameters -KeepLegacyDestinationReference } | Should -Throw '*existing deployment*'
        Remove-Item -LiteralPath $parameterPath
        { & $entry @parameters -DeploySecrets } | Should -Throw '*main.bicepparam*'
        Should -Invoke az -ParameterFilter { $Arguments[0] -ne 'account' } -Times 0 -Exactly
        Should -Invoke Read-Host -Times 0 -Exactly
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        & $entry @parameters -ApplicationOnly
        $fixture.captured.arguments -join ' ' | Should -Match 'application\.bicep '
    }

    It 'keeps normal deployments free of secret input and readback' {
        & $entry @parameters
        $guide = Get-Content -Raw (Join-Path $instancePath 'worker-permissions.md')
        $command = Get-Content -Raw (Join-Path $instancePath 'Grant-WorkerPermissions.ps1')
        $guide.Contains($command.TrimEnd()) | Should -BeTrue
        $guide.Contains($fixture.source) | Should -BeFalse
        $guide.Contains($fixture.destination) | Should -BeFalse
        $guide.Contains($fixture.deployment.swaPrincipalId) | Should -BeFalse
        $guide.Contains($fixture.deployment.workerPrincipalId) | Should -BeTrue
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
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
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

    It 'waits for the initial link and platform-only response, then deploys only the linked policy once' {
        $fixture.emptyFirstLink = $true
        $fixture.pendingReads = 1
        $fixture.backend.globalValidation.unauthenticatedClientAction='RedirectToLoginPage'
        $fixture.backend.identityProviders.legacyMicrosoftAccount=@{enabled=$true;registration=@{}}
        & $entry @parameters -DeployRbac -DeploySecrets
        $fixture.captured.arguments | Should -Contain 'deploySecrets=true'
        $fixture.captured.arguments | Should -Contain 'deployRbac=true'
        $fixture.protection | Should -Contain 'workerName=func-spmove-fixture'
        $fixture.protection | Should -Contain 'linkedClientId=platform-link'
        $fixture.protection | Should -Contain 'Incremental'
        $fixture.protection | Should -Contain $subscription
        $fixture.protection | Should -Contain 'test-rg'
        ($fixture.protection -join ' ') | Should -Match 'spmove-auth-\d{8}-\d{6}'
        ($fixture.protection -join ' ') | Should -Not -Match 'deploySecrets|deployRbac|Synthetic|main\.bicepparam'
        Should -Invoke Start-Sleep -Times 2 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 2 -Exactly
        $fixture.authReads | Should -Be 3
        $fixture.linkReads | Should -Be 4
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        Test-Path -LiteralPath $record | Should -BeTrue
    }

    It 'checks for delayed provider defaults after a relink that initially returned the previous policy' {
        $fixture.restoreDefaults = $true
        & $entry @parameters
        $fixture.protection | Should -Contain 'linkedClientId=platform-link'
        $fixture.authReads | Should -Be 3
        Test-Path -LiteralPath $record | Should -BeTrue
    }

    It 'repairs only the verified backend, without re-linking, redeploying hosts or changing handoffs' {
        $fixture.actual | ConvertTo-Json | Set-Content -LiteralPath $record
        $before = (Get-FileHash $record).Hash
        Remove-Item -LiteralPath $parameterPath
        $fixture.backend.globalValidation.unauthenticatedClientAction='RedirectToLoginPage'
        & $entry @parameters -BackendOnly
        $fixture.protection | Should -Contain 'linkedClientId=platform-link'
        $fixture.protection | Should -Contain 'workerName=func-spmove-fixture'
        $fixture.protection | Should -Contain 'Incremental'
        $fixture.authReads | Should -Be 2
        & $entry @parameters -BackendOnly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'resource' } -Times 4 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 0 -Exactly
        $fixture.captured | Should -BeNullOrEmpty
        $fixture.keyReads | Should -Be 0
        (Get-FileHash $record).Hash | Should -BeExactly $before
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'rejects other deployment options in backend-only mode before any Azure call' {
        foreach ($switchName in 'DeployRbac','DeploySecrets','ApplicationOnly','WarmTransfer','KeepLegacyDestinationReference','EnableJobActions') {
            $extra = @{$switchName=$true}
            { & $entry @parameters -BackendOnly @extra } | Should -Throw '*cannot be combined*'
        }
        Should -Invoke az -Times 0 -Exactly
    }

    It 'requires an existing matching handoff, host identities and backend before a repair' {
        { & $entry @parameters -BackendOnly } | Should -Throw '*requires an existing deployment handoff*'
        $fixture.deployment | ConvertTo-Json | Set-Content -LiteralPath $record
        $fixture.actual.workerPrincipalId = [guid]::NewGuid().ToString()
        { & $entry @parameters -BackendOnly } | Should -Throw '*identity readback mismatch*'
        $fixture.actual = $fixture.deployment.Clone()
        $fixture.wrongLink = $true
        { & $entry @parameters -BackendOnly } | Should -Throw '*Unexpected linked backend*'
        $fixture.wrongLink = $false
        $fixture.pendingReads = 1
        { & $entry @parameters -BackendOnly } | Should -Throw '*platform registration*'
        Should -Invoke Start-Sleep -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 0 -Exactly
    }

    It 'bounds the wait for missing provider data without applying an invented identity' {
        $fixture.pendingReads = 100
        { & $entry @parameters } | Should -Throw '*platform registration*'
        $fixture.authReads | Should -Be 25
        Should -Invoke Start-Sleep -Times 24 -Exactly
        $fixture.protection | Should -BeNullOrEmpty
        Test-Path -LiteralPath $record | Should -BeFalse
    }

    It 'stops on a different link, a denied read or an extra provider without waiting or rewriting the policy' {
        $fixture.wrongLink = $true
        { & $entry @parameters } | Should -Throw '*Unexpected linked backend*'
        $fixture.wrongLink = $false
        $fixture.denyAuthRead = $true
        { & $entry @parameters } | Should -Throw '*Could not read*'
        $fixture.denyAuthRead = $false
        $fixture.backend.identityProviders.google = @{enabled=$true;registration=@{clientId='other'}}
        { & $entry @parameters } | Should -Throw '*Unexpected authentication provider*'
        Should -Invoke Start-Sleep -Times 0 -Exactly
        $fixture.protection | Should -BeNullOrEmpty
        Test-Path -LiteralPath $record | Should -BeFalse
    }

    It 'preserves the prior handoff if protection fails, the redirect persists or the linked client changes' {
        $fixture.actual | ConvertTo-Json | Set-Content -LiteralPath $record
        $before = (Get-FileHash $record).Hash
        $fixture.backend.globalValidation.unauthenticatedClientAction='RedirectToLoginPage'
        $fixture.denyProtection=$true
        { & $entry @parameters } | Should -Throw '*authentication deployment failed*'
        $fixture.denyProtection=$false
        $fixture.staleProtection=$true
        { & $entry @parameters } | Should -Throw '*authentication is missing*'
        $fixture.staleProtection=$false
        $fixture.replacedProvider=$true
        { & $entry @parameters } | Should -Throw '*provider registration changed*'
        (Get-FileHash $record).Hash | Should -BeExactly $before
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

    It 'preserves the source secret literally and keeps all credentials out of CLI arguments' {
        & $entry @parameters -DeploySecrets
        $fixture.captured.source | Should -BeExactly $fixture.source
        $fixture.captured.destination | Should -BeNullOrEmpty
        $fixture.captured.arguments | Should -Contain 'deploySecrets=true'
        $fixture.captured.arguments | Should -Not -Contain $fixture.source
        $fixture.captured.arguments | Should -Not -Contain $fixture.destination
        Should -Invoke Write-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and 'set' -in $Arguments } -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://kv-spmove-fixture.vault.azure.net/secrets/source-client-secret' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' -and $Arguments -contains 'https://kv-spmove-fixture.vault.azure.net/secrets/destination-delegated-client-secret' } -Times 0 -Exactly
        $env:SPMOVE_SOURCE_CLIENT_SECRET | Should -BeExactly $fixture.source
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | Should -BeExactly $fixture.destination
    }

    It 'deploys and verifies only the source secret without any destination input or prompt' {
        $env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET=$null
        & $entry @parameters -DeploySecrets
        Should -Invoke Read-Host -Times 0 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'deployment' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { $Arguments[0] -eq 'keyvault' } -Times 1 -Exactly
        Should -Invoke az -ParameterFilter { 'delete' -in $Arguments -or 'purge' -in $Arguments } -Times 0 -Exactly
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

    It 'reports mismatched readback for the source secret without failing a completed deployment' {
        $fixture.mismatch=$true
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $ForegroundColor -eq 'Red' -and $Object -like '*mismatched*Operator review required*' } -Times 1 -Exactly
    }

    It 'reports unavailable readback for the source secret without elevating permissions' {
        $fixture.denyReadback=$true
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $ForegroundColor -eq 'Red' -and $Object -like '*unverified*Operator review required*' } -Times 1 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*readback failed (Forbidden)*' } -Times 1 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*Private diagnostic*' } -Times 0 -Exactly
    }

    It 'does not echo an unknown CLI error or its possible secret-bearing text' {
        $fixture.denyReadback=$true
        $fixture.readbackError='ERROR: (UnknownProviderCode) ' + $fixture.source
        & $entry @parameters -DeploySecrets
        Should -Invoke Write-Host -ParameterFilter { $Object -like '*readback request failed*' } -Times 1 -Exactly
        Should -Invoke Write-Host -ParameterFilter { $Object.Contains($fixture.source) -or $Object.Contains('UnknownProviderCode') } -Times 0 -Exactly
    }
}
