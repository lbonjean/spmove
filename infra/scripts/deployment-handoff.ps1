function Assert-DestinationDeployment {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Instance,
        [Parameter(Mandatory)]$Registration,
        [Parameter(Mandatory)]$Deployment
    )
    if ($Registration.instance -cne $Instance -or $Deployment.instance -cne $Instance -or
        $Deployment.sourceTenantId -ne $Registration.sourceTenantId -or
        $Deployment.destinationTenantId -ne $Registration.destinationTenantId -or
        $Deployment.destinationDelegatedClientId -ne $Registration.destinationDelegatedClientId) {
        throw 'Deployment and registration handoffs disagree on instance, tenant or destination client.'
    }

    # Resolve each identity within this exact deployment. A legacy handoff needs a new Bicep deployment.
    $application = [guid]::Empty
    if (![guid]::TryParseExact($Registration.destinationDelegatedApplicationObjectId, 'D', [ref]$application) -or
        $application -eq [guid]::Empty) {
        throw 'Missing or invalid destination application object ID. Verify destination PreDeploy.'
    }
    $ids = @{$application = $true}
    foreach ($field in 'subscriptionId','sourceTenantId','destinationTenantId','destinationDelegatedClientId',
                       'workerClientId','workerPrincipalId','swaClientId','swaPrincipalId') {
        $id = [guid]::Empty
        if (![guid]::TryParseExact($Deployment.$field, 'D', [ref]$id) -or $id -eq [guid]::Empty -or $ids.ContainsKey($id)) {
            throw "Missing, invalid or duplicate deployment ID for $field. Verify the deployment handoff."
        }
        $ids[$id] = $true
    }
    if (!$Deployment.resourceGroup -or $Deployment.resourceGroup -notmatch '^[\w().-]{1,90}$' -or
        $Deployment.siteHostname -cnotmatch '^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)*\.azurestaticapps\.net$' -or
        $Deployment.staticSite -cnotmatch '^swa-spmove-([a-z0-9]+)$') {
        throw 'Invalid static site or resource group in the deployment handoff.'
    }
    $suffix = $Matches[1]
    $scope = "/subscriptions/$($Deployment.subscriptionId)/resourceGroups/$($Deployment.resourceGroup)"
    $identities = "$scope/providers/Microsoft.ManagedIdentity/userAssignedIdentities"
    if ($Deployment.workerIdentityResourceId -ne "$identities/id-spmove-$suffix" -or
        $Deployment.swaIdentityResourceId -ne "$identities/id-swa-spmove-$suffix" -or
        $Deployment.functionName -ne "func-spmove-$suffix" -or $Deployment.storageAccount -ne "stspmove$suffix" -or
        $Deployment.vaultUri -ne "https://kv-spmove-$suffix.vault.azure.net/") {
        throw 'Unexpected resource or managed identity binding in the deployment handoff.'
    }
}

function Assert-HostIdentities {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Deployment)
    # Check the real identity attachment on each host before handing IDs to the Graph administrator.
    foreach ($workload in 'worker','swa') {
        $type = if ($workload -eq 'worker') { 'Microsoft.Web/sites' } else { 'Microsoft.Web/staticSites' }
        $hostName = if ($workload -eq 'worker') { $Deployment.functionName } else { $Deployment.staticSite }
        $attached = az resource show --subscription $Deployment.subscriptionId --resource-group $Deployment.resourceGroup --resource-type $type --name $hostName --api-version 2024-04-01 --query identity --only-show-errors --output json | ConvertFrom-Json -AsHashtable
        if ($LASTEXITCODE -or $attached.type -ne 'UserAssigned' -or $attached.userAssignedIdentities.Count -ne 1) {
            throw "Expected one user-assigned managed identity on $workload."
        }
        $resourceId = @($attached.userAssignedIdentities.Keys)[0]
        $actual = $attached.userAssignedIdentities[$resourceId]
        if ($resourceId -ne $Deployment.($workload + 'IdentityResourceId') -or
            $actual.clientId -ne $Deployment.($workload + 'ClientId') -or $actual.principalId -ne $Deployment.($workload + 'PrincipalId')) {
            throw "Managed identity readback mismatch for $workload."
        }
    }
}

function Assert-ApplicationSettings {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]$Deployment,
        [switch]$EnableJobActions,
        [switch]$Verify,
        [switch]$KeepLegacy
    )
    # ARM replaces each collection. Check names before overwriting
    # a setting owned by another deployment or using an incomplete installation.
    $scope = "https://management.azure.com/subscriptions/$($Deployment.subscriptionId)/resourceGroups/$($Deployment.resourceGroup)/providers/Microsoft.Web"
    $workerKeys = @('APPLICATIONINSIGHTS_CONNECTION_STRING','AzureWebJobsStorage__accountName',
        'AzureWebJobsStorage__credential','AzureWebJobsStorage__clientId','AZURE_CLIENT_ID',
        'SOURCE_TENANT_ID','SOURCE_CLIENT_ID','SOURCE_SITE_ID','SOURCE_CLIENT_SECRET',
        'DESTINATION_TENANT_ID','DESTINATION_DELEGATED_CLIENT_ID')
    $websiteKeys = @('DESTINATION_DELEGATED_CLIENT_ID','OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID')
    $upgradeKeys = @('SPMOVE_INSTANCE','SPMOVE_JOB_ACTIONS')
    $legacy = @('DESTINATION_DELEGATED_CLIENT_SECRET')
    foreach ($side in 'Worker','Website') {
        if ($side -eq 'Worker') {
            $url = "$scope/sites/$($Deployment.functionName)/config/appsettings/list?api-version=2025-03-01"
            $required = $workerKeys
            if ($KeepLegacy) { $required += $legacy }
            if ($Verify) { $required += $upgradeKeys }
            $allowed = $workerKeys + $upgradeKeys
            if ($KeepLegacy -or !$Verify) { $allowed += $legacy }
        } else {
            $url = "$scope/staticSites/$($Deployment.staticSite)/listAppSettings?api-version=2025-03-01"
            $allowed = $websiteKeys
            $required = @()
            if ($Verify) { $required = $websiteKeys }
        }
        # The Worker expects the exact lowercase string. Return only the names
        # and a boolean comparison from the CLI, never any setting values.
        $query = 'keys(properties)'
        $checkActions = $Verify -and $side -eq 'Worker'
        if ($checkActions) {
            $expected = $EnableJobActions.IsPresent.ToString().ToLowerInvariant()
            $query = "{names:keys(properties),matches:properties.SPMOVE_JOB_ACTIONS == '$expected'}"
        }
        $keys = az rest --method post --url $url --subscription $Deployment.subscriptionId --query $query --only-show-errors --output json |
            ConvertFrom-Json -NoEnumerate
        if ($checkActions) {
            if ($LASTEXITCODE -or $keys.matches -isnot [bool] -or !$keys.matches) {
                throw 'Worker job action setting did not match the requested lowercase value.'
            }
            $keys = $keys.names
        }
        if ($LASTEXITCODE -or $keys -isnot [array] -or @($keys | Where-Object { $_ -cnotin $allowed }).Count -or
            @($required | Where-Object { $_ -cnotin $keys }).Count) {
            throw "Unexpected $side application settings. Review the installation before continuing."
        }
    }
}

function Assert-LinkedBackendAuthentication {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Deployment, [switch]$PreparingLegacyWorker)

    # A linked provider can outlive an unlinked site. Check the actual SWA
    # production backend as well as the Function's non-secret settings.
    $scope = "/subscriptions/$($Deployment.subscriptionId)/resourceGroups/$($Deployment.resourceGroup)/providers/Microsoft.Web"
    $workerId = "$scope/sites/$($Deployment.functionName)"
    $url = "https://management.azure.com$scope/staticSites/$($Deployment.staticSite)/linkedBackends?api-version=2025-03-01"
    $links = az rest --method get --url $url --subscription $Deployment.subscriptionId --only-show-errors --output json |
        ConvertFrom-Json
    if ($LASTEXITCODE -or $links.nextLink -or $links.value -isnot [array] -or $links.value.Count -ne 1 -or
        $links.value[0].properties.backendResourceId -isnot [string] -or
        $links.value[0].properties.backendResourceId.TrimEnd('/') -ne $workerId) {
        throw 'Unexpected linked backend. Verify the production SWA link to the instance Function.'
    }

    $url = "https://management.azure.com$workerId/config/authsettingsV2?api-version=2025-03-01"
    $settings = az rest --method get --url $url --subscription $Deployment.subscriptionId --query properties --only-show-errors --output json |
        ConvertFrom-Json -AsHashtable
    $validation = $settings.globalValidation
    $providers = $settings.identityProviders
    $linked = $providers.azureStaticWebApps
    if ($LASTEXITCODE -or !$true.Equals($settings.platform.enabled) -or !$true.Equals($settings.httpSettings.requireHttps) -or
        !$true.Equals($validation.requireAuthentication) -or ($validation.unauthenticatedClientAction -cne 'Return401' -and
            (!$PreparingLegacyWorker -or $validation.unauthenticatedClientAction -cne 'RedirectToLoginPage')) -or
        $validation.excludedPaths.Count -or !$true.Equals($linked.enabled) -or [string]::IsNullOrWhiteSpace($linked.registration.clientId) -or
        $providers.customOpenIdConnectProviders.Count) {
        throw 'Linked backend authentication is missing or incomplete. Verify the SWA link and Function authentication settings.'
    }
    foreach ($name in $providers.Keys) {
        if ($name -in 'azureStaticWebApps','customOpenIdConnectProviders') { continue }
        $provider = $providers[$name]
        # The platform may report enabled defaults with empty registrations on
        # first link. Only the pre-upgrade check can accept those exact defaults.
        $emptyDefault = $PreparingLegacyWorker -and !$provider.registration.Count -and
            $name -in 'azureActiveDirectory','apple','facebook','gitHub','google','legacyMicrosoftAccount','twitter'
        if (($provider.enabled -and !$emptyDefault) -or $provider.registration.Count) {
            throw 'Unexpected authentication provider on the linked backend.'
        }
    }
}
