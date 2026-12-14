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

function Assert-LinkedBackendAuthentication {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Deployment)

    # GET without /list returns only the non-secret settings. A public Function
    # could accept a client-supplied principal or a forged sign-in callback.
    $scope = "https://management.azure.com/subscriptions/$($Deployment.subscriptionId)/resourceGroups/$($Deployment.resourceGroup)"
    $url = "$scope/providers/Microsoft.Web/sites/$($Deployment.functionName)/config/authsettingsV2?api-version=2025-03-01"
    $settings = az rest --method get --url $url --subscription $Deployment.subscriptionId --query properties --only-show-errors --output json |
        ConvertFrom-Json -AsHashtable
    $validation = $settings.globalValidation
    $providers = $settings.identityProviders
    $linked = $providers.azureStaticWebApps
    if ($LASTEXITCODE -or !$settings.platform.enabled -or !$settings.httpSettings.requireHttps -or
        !$validation.requireAuthentication -or $validation.unauthenticatedClientAction -cne 'Return401' -or
        $validation.excludedPaths.Count -or !$linked.enabled -or [string]::IsNullOrWhiteSpace($linked.registration.clientId) -or
        $providers.customOpenIdConnectProviders.Count) {
        throw 'Linked backend authentication is missing or incomplete. Verify the SWA link and Function authentication settings.'
    }
    foreach ($name in $providers.Keys) {
        if ($name -ne 'azureStaticWebApps' -and $providers[$name].enabled) {
            throw 'Unexpected authentication provider on the linked backend.'
        }
    }
}
