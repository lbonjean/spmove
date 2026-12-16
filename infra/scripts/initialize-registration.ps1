# First-time setup only. Read the site ID as configuration, never as a permissions endpoint.
function Test-RegistrationId {
    [CmdletBinding()]
    param($Value)
    $parsed = [guid]::Empty
    return $Value -is [string] -and $Value.Length -eq 36 -and
        [guid]::TryParseExact($Value, 'D', [ref]$parsed) -and $parsed -ne [guid]::Empty
}

function Get-RegistrationBinding {
    [CmdletBinding()]
    param($Record, [string]$Side, [Nullable[guid]]$ClientId, [string]$DeploymentPath)

    $parts = @($Record.sourceSiteId -split ',')
    if ($Record.sourceSiteId -isnot [string] -or $parts.Count -ne 3 -or
        $parts[0] -notmatch '^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sharepoint\.com\z' -or
        !(Test-RegistrationId -Value $parts[1]) -or !(Test-RegistrationId -Value $parts[2])) {
        throw 'Supply -SourceSiteId as the Graph site ID (host,siteCollectionGuid,webGuid).'
    }
    $source = $Side -eq 'Source'
    if (!$source -and (!(Test-RegistrationId -Value $Record.sourceClientId) -or !(Test-RegistrationId -Value $Record.sourceApplicationObjectId))) {
        throw 'Finish source PreDeploy before initializing the destination.'
    }
    $client = if ($source) { 'sourceClientId' } else { 'destinationDelegatedClientId' }
    $other = if ($source) { $Record.destinationDelegatedClientId } else { $Record.sourceClientId }
    $object = if ($source) { 'sourceApplicationObjectId' } else { 'destinationDelegatedApplicationObjectId' }
    $principal = if ($source) { 'sourcePrincipalId' } else { 'destinationPrincipalId' }
    foreach ($field in $client, $object, $principal) {
        if ($Record.Contains($field) -and !(Test-RegistrationId -Value $Record[$field])) {
            throw "Invalid $field in predeploy.json."
        }
    }
    if (!$Record[$client] -and ($Record[$object] -or $Record[$principal])) {
        throw 'Restore the client ID for the recorded registration before continuing.'
    }
    if ($ClientId -and $Record[$client] -and "$ClientId" -ne $Record[$client]) {
        throw 'The requested client ID disagrees with the instance handoff.'
    }
    if ($other -and ($other -eq $Record[$client] -or $other -eq "$ClientId")) {
        throw 'Use distinct source and destination applications.'
    }
    if (Test-Path -LiteralPath $DeploymentPath) {
        $deployment = Get-Content -Raw -LiteralPath $DeploymentPath | ConvertFrom-Json
        if (!$Record[$client] -or !$Record[$object] -or $deployment.instance -cne $Record.instance -or
            $deployment.sourceTenantId -ne $Record.sourceTenantId -or
            $deployment.destinationTenantId -ne $Record.destinationTenantId -or
            $deployment.destinationDelegatedClientId -ne $Record.destinationDelegatedClientId) {
            throw 'Restore and verify the original registration for this deployed instance before continuing.'
        }
    }

    # Match the original trial key even when the previous run never saved predeploy.json.
    $peer = if ($source) { $Record.destinationTenantId } else { $Record.sourceTenantId }
    $suffix = if ($source) { 'reader' } else { 'destination' }
    if ($Record[$client]) { $ClientId = [guid]$Record[$client] }
    return @{
        ClientField=$client; ObjectField=$object; PrincipalField=$principal; ClientId=$ClientId; Other=$other
        Tenant=$(if ($source) { $Record.sourceTenantId } else { $Record.destinationTenantId })
        Key="spmove-$($Record.instance)-$([guid]$peer)-$([guid]$parts[2])-$suffix"
        DisplayName="spmove-$($Record.instance)-$suffix"
    }
}

function Get-RegistrationObject {
    [CmdletBinding()]
    param([string]$Uri)
    try {
        $result = Invoke-MgGraphRequest -Method GET -Uri $Uri
    } catch {
        # A denied request or transient error must never cause a create.
        if ([int]$_.Exception.Response.StatusCode -eq 404) { return $null }
        throw
    }
    if (!(Test-RegistrationId -Value $result.id) -or !(Test-RegistrationId -Value $result.appId)) {
        throw 'Graph returned an incomplete registration or service principal.'
    }
    return $result
}

function Initialize-Registration {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '', Justification='Internal step of explicitly selected Entra PreDeploy initialization.')]
    [CmdletBinding()]
    param($Record, $Binding, [switch]$GraphReadOnly)

    $graph = 'https://graph.microsoft.com/v1.0'
    $clientId = $Binding.ClientId
    $key = $Binding.Key
    $uri = if ($ClientId) { "$graph/applications(appId='$ClientId')" } else { "$graph/applications(uniqueName='$key')" }
    $select = '?$select=id,appId,uniqueName,signInAudience'
    $app = Get-RegistrationObject -Uri ($uri + $select)
    if (!$app) {
        if ($ClientId) { throw 'The selected application was not found. Check the client ID and tenant.' }
        if ($GraphReadOnly) { throw 'Application missing. Register a single-tenant app in Entra and rerun with -ClientId and -GraphReadOnly.' }
        $body = @{displayName=$Binding.DisplayName; signInAudience='AzureADMyOrg'}
        $null = Invoke-MgGraphRequest -Method PATCH -Uri $uri -Headers @{Prefer='create-if-missing'} -ContentType 'application/json' -Body ($body | ConvertTo-Json)
        $app = Get-RegistrationObject -Uri ($uri + $select)
    }
    if (!$app -or $app.signInAudience -cne 'AzureADMyOrg' -or $app.appId -eq $Binding.Other -or
        ($ClientId -and $app.appId -ne "$ClientId") -or (!$ClientId -and $app.uniqueName -cne $key) -or
        ($Record[$Binding.ObjectField] -and $Record[$Binding.ObjectField] -ne $app.id)) {
        throw 'Cannot confirm the single-tenant registration. Verify the app and allow for Graph propagation before retrying.'
    }

    # Registration through Graph can leave the tenant-local enterprise application missing.
    $spUri = "$graph/servicePrincipals(appId='$($app.appId)')" + '?$select=id,appId,appOwnerOrganizationId,servicePrincipalType'
    $sp = Get-RegistrationObject -Uri $spUri
    $expected = $Record[$Binding.PrincipalField]
    if (!$sp) {
        if ($expected) { throw 'The recorded service principal is missing. Review the existing installation.' }
        if ($GraphReadOnly) { throw 'The service principal is missing. Verify the enterprise application in Entra before retrying.' }
        $created = Invoke-MgGraphRequest -Method POST -Uri "$graph/servicePrincipals" -ContentType 'application/json' -Body (@{appId=$app.appId} | ConvertTo-Json)
        if (!(Test-RegistrationId -Value $created.id) -or $created.appId -ne $app.appId) { throw 'Unexpected service principal creation response.' }
        $expected = $created.id
        $sp = Get-RegistrationObject -Uri $spUri
    }
    if (!$sp -or $sp.appId -ne $app.appId -or $sp.servicePrincipalType -cne 'Application' -or
        $sp.appOwnerOrganizationId -ne $Binding.Tenant -or ($expected -and $sp.id -ne $expected)) {
        throw 'Cannot confirm the application service principal in this tenant. Check the identity before retrying.'
    }
    $Record[$Binding.ClientField] = $app.appId
    $Record[$Binding.ObjectField] = $app.id
    $Record[$Binding.PrincipalField] = $sp.id
}

function New-InstanceParameterFile {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '', Justification='Explicit initialization creates a missing local file only.')]
    [CmdletBinding()]
    param([string]$InstancePath, [string]$Instance)
    $target = Join-Path $InstancePath 'main.bicepparam'
    if (Test-Path -LiteralPath $target -PathType Leaf) { return }
    # Keep environment lookups literal. Never clone the test deployment's network or upgrade settings.
    $parameters = @'
using '../../main.bicep'

param staticSiteLocation = 'westeurope'
param instance = '__INSTANCE__'
param sourceTenantId = readEnvironmentVariable('SPMOVE_SOURCE_TENANT_ID')
param sourceClientId = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_ID')
param destinationDelegatedClientId = readEnvironmentVariable('SPMOVE_DESTINATION_DELEGATED_CLIENT_ID')
param sourceSiteId = readEnvironmentVariable('SPMOVE_SOURCE_SITE_ID')
param sourceClientSecret = readEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET', '')

'@
    $tempPath = Join-Path $InstancePath ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($tempPath, $parameters.Replace('__INSTANCE__', $Instance))
        [IO.File]::Move($tempPath, $target, $false)
    } finally { [IO.File]::Delete($tempPath) }
}
