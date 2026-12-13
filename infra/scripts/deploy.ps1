#requires -Version 7.0
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification='Operator review warnings must be shown in red.') ]
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [guid]$SubscriptionId,
    [switch]$DeployRbac,
    [switch]$DeploySecrets,
    [switch]$WarmTransfer,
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
if ([guid]$source.destinationDelegatedClientId -eq [guid]::Empty -or
    [guid]$source.destinationDelegatedApplicationObjectId -eq [guid]::Empty) { throw 'Run destination Entra PreDeploy before deploying the delegated app settings.' }
Write-Information -InformationAction Continue "Deploying $Instance in tenant $($account.tenantId), subscription $($account.id), group $ResourceGroup."
$name = "spmove-$([datetime]::UtcNow.ToString('yyyyMMdd-HHmmss'))"
$inputs = @{
    SPMOVE_SOURCE_TENANT_ID=$source.sourceTenantId
    SPMOVE_SOURCE_CLIENT_ID=$source.sourceClientId
    SPMOVE_DESTINATION_DELEGATED_CLIENT_ID=$source.destinationDelegatedClientId
    SPMOVE_SOURCE_SITE_ID=$source.sourceSiteId
    SPMOVE_SOURCE_CLIENT_SECRET=''
    SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET=''
}
$secretInputs = [ordered]@{
    SPMOVE_SOURCE_CLIENT_SECRET='source-client-secret'
    SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET='destination-delegated-client-secret'
}
$expected = @{}
$original = @{}
foreach ($key in $inputs.Keys) { $original[$key] = [Environment]::GetEnvironmentVariable($key) }
try {
    if ($DeploySecrets) {
        foreach ($variable in $secretInputs.Keys) {
            $inputs[$variable] = $original[$variable]
            if (!$inputs[$variable]) {
                if ($env:CI -or [Console]::IsInputRedirected) { throw "Supply $variable securely for -DeploySecrets." }
                $inputs[$variable] = Read-Host -Prompt $variable -MaskInput
            }
            $expected[$variable] = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes([string]$inputs[$variable]))
            if (!$inputs[$variable]) { throw "$variable must have a value." }
        }
    }
    foreach ($key in $inputs.Keys) { [Environment]::SetEnvironmentVariable($key, $inputs[$key]) }
    $parameterPath = Join-Path $instancePath 'main.bicepparam'
    $rbac = $DeployRbac.IsPresent.ToString().ToLowerInvariant()
    $secrets = $DeploySecrets.IsPresent.ToString().ToLowerInvariant()
    $warm = $WarmTransfer.IsPresent.ToString().ToLowerInvariant()
    if ($WarmTransfer) {
        Write-Information -InformationAction Continue 'Four billed Flex instances will remain ready until the next deployment without -WarmTransfer.'
    }
    $result = az deployment group create --name $name --subscription $account.id --resource-group $ResourceGroup --parameters $parameterPath --parameters "deployRbac=$rbac" "deploySecrets=$secrets" "warmTransfer=$warm" --query properties.outputs --only-show-errors --output json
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
        foreach ($variable in $secretInputs.Keys) {
            $secretName = $secretInputs[$variable]
            $readbackFailure = 'Key Vault readback request did not complete.'
            try {
                $secretUri = "$($outputs.vaultUri.value.TrimEnd('/'))/secrets/$secretName"
                $response = az keyvault secret show --id $secretUri --query value --output json --only-show-errors 2>&1
                if ($LASTEXITCODE) {
                    # Report only recognized service codes, never raw CLI output or secret-bearing responses.
                    $code = [regex]::Match(($response -join "`n"), '\((ForbiddenByConnection|ForbiddenByRbac|Forbidden|Unauthorized|SecretNotFound|ConnectionError|ServiceRequestError)\)')
                    $readbackFailure = if ($code.Success) { "Key Vault readback failed ($($code.Groups[1].Value))." } else { 'Key Vault readback request failed.' }
                    throw 'Readback unavailable.'
                }
                $readbackFailure = 'Key Vault readback response could not be decoded.'
                $actual = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes(($response | ConvertFrom-Json -NoEnumerate)))
                if ([Convert]::ToHexString($expected[$variable]) -ceq [Convert]::ToHexString($actual)) { Write-Information -InformationAction Continue "$secretName verified." }
                else { Write-Host -ForegroundColor Red "WARNING $secretName mismatched. Operator review required." }
            } catch { Write-Host -ForegroundColor Red "WARNING $secretName unverified. Operator review required. $readbackFailure" }
        }
    }
} finally {
    foreach ($key in $original.Keys) { [Environment]::SetEnvironmentVariable($key, $original[$key]) }
    $inputs.Clear()
    $original.Clear()
    $response = $null
    $expected.Clear()
    $actual = $null
}
