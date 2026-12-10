#requires -Version 7.0
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification='Operator review warnings must be shown in red.') ]
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [guid]$SubscriptionId,
    [switch]$DeployRbac,
    [switch]$DeploySecrets,
    [switch]$NoGhContext
)
$ErrorActionPreference = 'Stop'
if (!$NoGhContext -and $env:GITHUB_ACTIONS -ne 'true') { throw 'For an operator session specify -NoGhContext.' }
$accountJson = az account show --only-show-errors --output json
if ($LASTEXITCODE) { throw 'An active destination Azure CLI session is required.' }
$account = $accountJson | ConvertFrom-Json
$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$source = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
if (!$account.id -or !$account.tenantId -or $source.destinationTenantId -ne $account.tenantId -or $source.instance -ne $Instance -or
    ($SubscriptionId -and "$SubscriptionId" -ne $account.id)) { throw 'Azure subscription, destination tenant or instance mismatch.' }
if ([guid]$source.sourceTenantId -eq [guid]::Empty -or [guid]$source.sourceClientId -eq [guid]::Empty -or
    $source.sourceTenantId -eq $source.destinationTenantId -or !$source.sourceSiteId) { throw 'Invalid source handoff.' }
Write-Information -InformationAction Continue "Deploying $Instance in tenant $($account.tenantId), subscription $($account.id), group $ResourceGroup."
$name = "spmove-$([datetime]::UtcNow.ToString('yyyyMMdd-HHmmss'))"
$inputs = @{
    SPMOVE_SOURCE_TENANT_ID=$source.sourceTenantId
    SPMOVE_SOURCE_CLIENT_ID=$source.sourceClientId
    SPMOVE_SOURCE_SITE_ID=$source.sourceSiteId
    SPMOVE_SOURCE_CLIENT_SECRET=''
}
$original = @{}
foreach ($key in $inputs.Keys) { $original[$key] = [Environment]::GetEnvironmentVariable($key) }
try {
    if ($DeploySecrets) {
        $inputs.SPMOVE_SOURCE_CLIENT_SECRET = $original.SPMOVE_SOURCE_CLIENT_SECRET
        if (!$inputs.SPMOVE_SOURCE_CLIENT_SECRET) {
            if ($env:CI -or [Console]::IsInputRedirected) { throw 'Supply SPMOVE_SOURCE_CLIENT_SECRET securely for -DeploySecrets.' }
            $inputs.SPMOVE_SOURCE_CLIENT_SECRET = Read-Host -Prompt 'SPMOVE_SOURCE_CLIENT_SECRET' -MaskInput
        }
        if (!$inputs.SPMOVE_SOURCE_CLIENT_SECRET) { throw 'Source secret must have a value.' }
        $expected = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($inputs.SPMOVE_SOURCE_CLIENT_SECRET))
    }
    foreach ($key in $inputs.Keys) { [Environment]::SetEnvironmentVariable($key, $inputs[$key]) }
    $parameterPath = Join-Path $instancePath 'main.bicepparam'
    $rbac = $DeployRbac.IsPresent.ToString().ToLowerInvariant()
    $secrets = $DeploySecrets.IsPresent.ToString().ToLowerInvariant()
    $result = az deployment group create --name $name --subscription $account.id --resource-group $ResourceGroup --parameters $parameterPath --parameters "deployRbac=$rbac" "deploySecrets=$secrets" --query properties.outputs --only-show-errors --output json
    if ($LASTEXITCODE) { throw 'Azure deployment failed.' }
    $outputs = $result | ConvertFrom-Json
    if ($outputs.destinationTenantId.value -ne $account.tenantId -or !$outputs.workerPrincipalId.value -or !$outputs.workerClientId.value) { throw 'Deployment returned incomplete or unexpected identity information.' }
    $handoff = [ordered]@{
        instance=$Instance; sourceTenantId=$source.sourceTenantId; destinationTenantId=$account.tenantId
        subscriptionId=$account.id; resourceGroup=$ResourceGroup; workerPrincipalId=$outputs.workerPrincipalId.value
        workerClientId=$outputs.workerClientId.value; siteHostname=$outputs.siteHostname.value; vaultUri=$outputs.vaultUri.value
    }
    $tempPath = Join-Path $instancePath ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($tempPath, ($handoff | ConvertTo-Json))
        [IO.File]::Move($tempPath, (Join-Path $instancePath 'deployment.json'), $true)
    } finally { [IO.File]::Delete($tempPath) }
    Write-Information -InformationAction Continue "Deployment $name completed."
    if ($DeploySecrets) {
        try {
            $secretUri = "$($outputs.vaultUri.value.TrimEnd('/'))/secrets/source-client-secret"
            $response = az keyvault secret show --id $secretUri --query value --output json --only-show-errors 2>$null
            if ($LASTEXITCODE) { throw 'Readback unavailable.' }
            $actual = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes(($response | ConvertFrom-Json -NoEnumerate)))
            if ([Convert]::ToHexString($expected) -ceq [Convert]::ToHexString($actual)) { Write-Information -InformationAction Continue 'source-client-secret verified.' }
            else { Write-Host -ForegroundColor Red 'WARNING source-client-secret mismatched. Operator review required.' }
        } catch { Write-Host -ForegroundColor Red 'WARNING source-client-secret unverified. Operator review required.' }
    }
} finally {
    foreach ($key in $original.Keys) { [Environment]::SetEnvironmentVariable($key, $original[$key]) }
    $inputs.Clear()
    $original.Clear()
    $response = $null
    $expected = $null
    $actual = $null
}
