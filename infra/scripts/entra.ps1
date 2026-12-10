#requires -Version 7.0
#requires -Modules Microsoft.Graph.Authentication
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('PreDeploy','PostDeploy')][string]$Phase,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [Parameter(Mandatory)][guid]$SourceTenantId,
    [Parameter(Mandatory)][guid]$DestinationTenantId,
    [uri]$SourceSiteUrl,
    [uri]$DestinationSiteUrl
)

$ErrorActionPreference = 'Stop'
$graph = 'https://graph.microsoft.com/v1.0'
$context = Get-MgContext
$expectedTenant = if ($Phase -eq 'PreDeploy') { $SourceTenantId } else { $DestinationTenantId }
$operatorTenant = $context.TenantId
if ($context -and !$operatorTenant) {
    $organizations = (Invoke-MgGraphRequest -Method GET -Uri "$graph/organization?`$select=id").value
    if (@($organizations).Count -ne 1) { throw 'Cannot verify the Graph tenant.' }
    $operatorTenant = $organizations[0].id
}
if (!$context -or $operatorTenant -ne $expectedTenant.ToString()) {
    if ($Phase -eq 'PreDeploy') { throw 'PreDeploy requires a Graph context in the explicit source tenant.' }
    throw 'PostDeploy requires a Graph context in the explicit destination tenant.'
}
if ($SourceTenantId -eq $DestinationTenantId -or [guid]::Empty -in @($SourceTenantId, $DestinationTenantId)) {
    throw 'Supply distinct, nonempty source and destination tenant IDs.'
}
$siteUrl = if ($Phase -eq 'PreDeploy') { $SourceSiteUrl } else { $DestinationSiteUrl }
if (!$siteUrl -or !$siteUrl.IsAbsoluteUri -or $siteUrl.Scheme -ne 'https' -or
    $siteUrl.UserInfo -or !$siteUrl.IsDefaultPort -or $siteUrl.Query -or $siteUrl.Fragment) {
    throw 'Supply the HTTPS site URL for the selected phase without credentials, query, or fragment.'
}

function Get-GraphCollection ([string]$Uri) {
    while ($Uri) {
        $page = Invoke-MgGraphRequest -Method GET -Uri $Uri
        $page.value
        $Uri = $page.'@odata.nextLink'
    }
}

$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$handoffPath = Join-Path $instancePath 'predeploy.json'
$previous = if (Test-Path -LiteralPath $handoffPath) {
    Get-Content -Raw -LiteralPath $handoffPath | ConvertFrom-Json
}
$site = Invoke-MgGraphRequest -Method GET -Uri "$graph/sites/$($siteUrl.Host):$($siteUrl.AbsolutePath)"
if (!$site.id -or $site.siteCollection.hostName -and $site.siteCollection.hostName -ne $siteUrl.Host -or
    $site.webUrl.TrimEnd('/') -ne $siteUrl.AbsoluteUri.TrimEnd('/')) {
    throw 'Graph resolved a different site.'
}
if ($Phase -eq 'PostDeploy') {
    . (Join-Path $PSScriptRoot 'destination-grant.ps1')
    Set-DestinationGrant -InstancePath $instancePath -SourceTenantId $SourceTenantId -DestinationTenantId $DestinationTenantId -Site $site
    return
}
if ($previous -and ($previous.sourceTenantId -ne "$SourceTenantId" -or
    $previous.destinationTenantId -ne "$DestinationTenantId" -or $previous.sourceSiteId -ne $site.id)) {
    throw 'The existing instance belongs to a different tenant pair or source site.'
}

$graphAppId = '00000003-0000-0000-c000-000000000000'
$resource = Invoke-MgGraphRequest -Method GET -Uri "$graph/servicePrincipals(appId='$graphAppId')?`$select=id,appRoles"
$role = @($resource.appRoles | Where-Object { $_.value -eq 'Sites.Selected' -and $_.isEnabled -and 'Application' -in $_.allowedMemberTypes })
if ($role.Count -ne 1) { throw 'Cannot identify the Graph Sites.Selected application role.' }

# The alternate key binds the registration to this trial, including after an interrupted run.
$name = "spmove-$Instance-$DestinationTenantId-$($site.id.Split(',')[-1])-reader"
$appUri = "$graph/applications(uniqueName='$name')"
$lookupUri = if ($previous) {
    "$graph/applications/$([uri]::EscapeDataString($previous.sourceApplicationObjectId))?`$select=id,appId,displayName"
} else {
    "$($appUri)?`$select=id,appId,displayName"
}
$app = try {
    Invoke-MgGraphRequest -Method GET -Uri $lookupUri
} catch {
    if ([int]$_.Exception.Response.StatusCode -ne 404) { throw }
    $null
}
if ($previous -and ($app.appId -ne $previous.sourceClientId -or $app.id -ne $previous.sourceApplicationObjectId)) {
    throw 'The recorded source registration no longer matches Graph.'
}
if (!$app) {
    $body = @{
        displayName = "spmove-$Instance-reader"
        signInAudience = 'AzureADMyOrg'
        requiredResourceAccess = @(@{ resourceAppId = $graphAppId; resourceAccess = @(@{ id = $role[0].id; type = 'Role' }) })
    }
    $null = Invoke-MgGraphRequest -Method PATCH -Uri $appUri -Headers @{Prefer='create-if-missing'} -Body ($body | ConvertTo-Json -Depth 6) -ContentType 'application/json'
    $app = Invoke-MgGraphRequest -Method GET -Uri $lookupUri
}
if (!$app.appId) { throw 'Graph did not return the source client ID.' }
$principals = @(Get-GraphCollection -Uri "$graph/servicePrincipals?`$filter=appId eq '$($app.appId)'")
$principal = $principals | Select-Object -First 1
if ($previous -and $principal.id -ne $previous.sourcePrincipalId) { throw 'The recorded source principal no longer matches Graph.' }
if (!$principal) {
    $principal = Invoke-MgGraphRequest -Method POST -Uri "$graph/servicePrincipals" -Body (@{appId=$app.appId} | ConvertTo-Json) -ContentType 'application/json'
}

$assignments = @(Get-GraphCollection -Uri "$graph/servicePrincipals/$($principal.id)/appRoleAssignments")
if ($assignments | Where-Object { $_.resourceId -ne $resource.id -or $_.appRoleId -ne $role[0].id }) {
    throw 'The source principal has unexpected application permissions. Review its assignments.'
}
$permissionsUri = "$graph/sites/$($site.id)/permissions"
$grants = @(Get-GraphCollection -Uri $permissionsUri | Where-Object {
    $identities = @($_.grantedToIdentitiesV2) + @($_.grantedToIdentities)
    $app.appId -in $identities.application.id
})
if ($grants | Where-Object { @($_.roles).Count -ne 1 -or $_.roles[0] -ne 'read' }) {
    throw 'The existing source site grant exceeds the trial read role.'
}
if (!$assignments.Count) {
    $body = @{ principalId=$principal.id; resourceId=$resource.id; appRoleId=$role[0].id }
    $null = Invoke-MgGraphRequest -Method POST -Uri "$graph/servicePrincipals/$($resource.id)/appRoleAssignedTo" -Body ($body | ConvertTo-Json) -ContentType 'application/json'
}
if (!$grants.Count) {
    $body = @{ roles=@('read'); grantedToIdentities=@(@{application=@{id=$app.appId; displayName=$app.displayName}}) }
    $null = Invoke-MgGraphRequest -Method POST -Uri $permissionsUri -Body ($body | ConvertTo-Json -Depth 5) -ContentType 'application/json'
}

$handoff = [ordered]@{
    instance=$Instance; sourceTenantId="$SourceTenantId"; destinationTenantId="$DestinationTenantId"; sourceSiteId=$site.id
    sourceClientId=$app.appId; sourceApplicationObjectId=$app.id; sourcePrincipalId=$principal.id
}
$null = New-Item -ItemType Directory -Force -Path $instancePath
$tempPath = Join-Path $instancePath ([IO.Path]::GetRandomFileName())
try {
    [IO.File]::WriteAllText($tempPath, ($handoff | ConvertTo-Json))
    [IO.File]::Move($tempPath, $handoffPath, $true)
} finally {
    [IO.File]::Delete($tempPath)
}
[pscustomobject]$handoff
