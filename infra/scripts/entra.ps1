#requires -Version 7.0
#requires -Modules Microsoft.Graph.Authentication
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('PreDeploy','PostDeploy')][string]$Phase,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [guid]$SourceTenantId,
    [guid]$DestinationTenantId,
    [Parameter(Mandatory)][ValidateSet('Source','Destination')][string]$Side,
    [switch]$CreateClientSecret
)

$ErrorActionPreference = 'Stop'
if ($CreateClientSecret -and ($Phase -ne 'PreDeploy' -or $Side -ne 'Source')) {
    throw '-CreateClientSecret requires -Phase PreDeploy and -Side Source.'
}
$graph = 'https://graph.microsoft.com/v1.0'
$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$handoffPath = Join-Path $instancePath 'predeploy.json'
$previous = if (Test-Path -LiteralPath $handoffPath) {
    Get-Content -Raw -LiteralPath $handoffPath | ConvertFrom-Json
}
if (!$previous -or $previous.instance -cne $Instance) { throw 'The selected instance requires a valid predeploy.json.' }
if ($PSBoundParameters.ContainsKey('SourceTenantId') -and "$SourceTenantId" -ne $previous.sourceTenantId -or
    $PSBoundParameters.ContainsKey('DestinationTenantId') -and "$DestinationTenantId" -ne $previous.destinationTenantId) { throw 'Explicit tenant IDs disagree with the instance handoff.' }
$SourceTenantId = [guid]$previous.sourceTenantId
$DestinationTenantId = [guid]$previous.destinationTenantId
# Destination role declarations and trusts must target the existing delegated registration.
if ($Side -eq 'Destination' -and (!$previous.destinationDelegatedClientId -or
    [guid]$previous.destinationDelegatedClientId -eq [guid]::Empty -or
    $previous.destinationDelegatedClientId -eq $previous.sourceClientId)) {
    throw 'A distinct destination app client ID is required in predeploy.json.'
}
if ([guid]::Empty -in @($SourceTenantId, $DestinationTenantId) -or $SourceTenantId -eq $DestinationTenantId) {
    throw 'The instance requires distinct, nonempty source and destination tenant IDs.'
}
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
. (Join-Path $PSScriptRoot 'delegated-application.ps1')
Set-DelegatedApplication -Phase $Phase -Side $Side -InstancePath $instancePath -CreateClientSecret:$CreateClientSecret
