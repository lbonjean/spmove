#requires -Version 7.0
#requires -Modules Microsoft.Graph.Authentication
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('PreDeploy','PostDeploy')][string]$Phase,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [guid]$SourceTenantId,
    [guid]$DestinationTenantId,
    [Parameter(Mandatory)][ValidateSet('Source','Destination')][string]$Side,
    [switch]$Initialize,
    [string]$SourceSiteId,
    [guid]$ClientId,
    [switch]$GraphReadOnly,
    [switch]$CreateClientSecret
)

$ErrorActionPreference = 'Stop'
if ($GraphReadOnly -and $CreateClientSecret) { throw '-GraphReadOnly cannot issue a client secret.' }
if ($CreateClientSecret -and ($Phase -ne 'PreDeploy' -or $Side -ne 'Source')) {
    throw '-CreateClientSecret requires -Phase PreDeploy and -Side Source.'
}
if ($Initialize -and $Phase -ne 'PreDeploy') { throw '-Initialize requires PreDeploy.' }
if (!$Initialize -and ($PSBoundParameters.ContainsKey('ClientId') -or $PSBoundParameters.ContainsKey('SourceSiteId'))) {
    throw 'Only PreDeploy -Initialize accepts -SourceSiteId or -ClientId.'
}
if ($ClientId -eq [guid]::Empty) { throw 'Supply a nonempty application client ID.' }
$graph = 'https://graph.microsoft.com/v1.0'
$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$handoffPath = Join-Path $instancePath 'predeploy.json'
$deploymentPath = Join-Path $instancePath 'deployment.json'
$previousJson = $null
if (Test-Path -LiteralPath $handoffPath) {
    $previousJson = [IO.File]::ReadAllText($handoffPath)
    $record = $previousJson | ConvertFrom-Json -AsHashtable
    if ($record -isnot [System.Collections.IDictionary] -or $record.instance -cne $Instance) {
        throw 'The selected instance requires a valid predeploy.json.'
    }
    if ($PSBoundParameters.ContainsKey('SourceTenantId') -and "$SourceTenantId" -ne $record.sourceTenantId -or
        $PSBoundParameters.ContainsKey('DestinationTenantId') -and "$DestinationTenantId" -ne $record.destinationTenantId) {
        throw 'Explicit tenant IDs disagree with the instance handoff.'
    }
    if ($PSBoundParameters.ContainsKey('SourceSiteId') -and $SourceSiteId -ne $record.sourceSiteId) {
        throw 'The source site ID disagrees with the instance handoff.'
    }
    $SourceTenantId = [guid]$record.sourceTenantId
    $DestinationTenantId = [guid]$record.destinationTenantId
} elseif ($Initialize -and $Side -eq 'Source') {
    if (Test-Path -LiteralPath $deploymentPath) {
        throw 'Restore the original predeploy.json for this deployed instance before continuing.'
    }
    $record = [ordered]@{
        instance=$Instance; sourceTenantId="$SourceTenantId"; destinationTenantId="$DestinationTenantId"
        sourceSiteId=$SourceSiteId
    }
} else {
    throw 'The selected instance requires a valid predeploy.json. Start a new instance with PreDeploy -Side Source -Initialize -SourceTenantId <id> -DestinationTenantId <id> -SourceSiteId <host,siteId,webId>.'
}
if (!$SourceTenantId -or !$DestinationTenantId -or [guid]::Empty -in @($SourceTenantId, $DestinationTenantId) -or $SourceTenantId -eq $DestinationTenantId) {
    throw 'The instance requires distinct, nonempty source and destination tenant IDs.'
}
if ($Initialize) {
    . (Join-Path $PSScriptRoot 'initialize-registration.ps1')
    $binding = Get-RegistrationBinding -Record $record -Side $Side -ClientId $ClientId -DeploymentPath $deploymentPath
    if ($CreateClientSecret -and $env:SPMOVE_SOURCE_CLIENT_SECRET) {
        throw 'SPMOVE_SOURCE_CLIENT_SECRET already contains an input. Use deploy.ps1 -DeploySecrets.'
    }
} elseif ($Side -eq 'Destination' -and (!$record.destinationDelegatedClientId -or
    [guid]$record.destinationDelegatedClientId -eq [guid]::Empty -or
    $record.destinationDelegatedClientId -eq $record.sourceClientId)) {
    throw 'A distinct destination app client ID is required in predeploy.json. For a new installation run PreDeploy -Side Destination -Initialize.'
}

# Verify the selected session before any registration or service principal write.
$context = Get-MgContext
$expectedTenant = if ($Side -eq 'Source') { $SourceTenantId } else { $DestinationTenantId }
$operatorTenant = $context.TenantId
if ($context -and !$operatorTenant) {
    $organizations = (Invoke-MgGraphRequest -Method GET -Uri "$graph/organization?`$select=id").value
    if (@($organizations).Count -ne 1 -or !$organizations[0].id) { throw 'Cannot verify the Graph tenant.' }
    $operatorTenant = $organizations[0].id
}
if (!$context -or $operatorTenant -ne $expectedTenant.ToString()) {
    throw "An existing Graph session in the $Side tenant $expectedTenant is required."
}
if ($Initialize) {
    Initialize-Registration -Record $record -Binding $binding -GraphReadOnly:$GraphReadOnly
}
. (Join-Path $PSScriptRoot 'delegated-application.ps1')
$result = Set-DelegatedApplication -Phase $Phase -Side $Side -InstancePath $instancePath -Handoff $record `
    -PreviousJson $previousJson -GraphReadOnly:$GraphReadOnly -CreateClientSecret:$CreateClientSecret
if ($Initialize) {
    New-InstanceParameterFile -InstancePath $instancePath -Instance $Instance
}
$result
