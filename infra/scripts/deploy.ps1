#requires -Version 7.0
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification='Operator review warnings must be shown in red.') ]
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [guid]$SubscriptionId,
    [switch]$ApplicationOnly,
    [switch]$DeployRbac,
    [switch]$DeploySecrets,
    [switch]$KeepLegacyDestinationReference,
    [switch]$WarmTransfer,
    [switch]$EnableJobActions,
    [switch]$NoGhContext
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'deployment-handoff.ps1')
if ($ApplicationOnly -and ($DeploySecrets -or $DeployRbac -or $WarmTransfer)) {
    throw 'Application-only deployment cannot change credentials, role assignments or warm capacity.'
}
if (!$NoGhContext -and $env:GITHUB_ACTIONS -ne 'true') { throw 'For an operator session specify -NoGhContext.' }
if ($KeepLegacyDestinationReference -and $EnableJobActions) {
    throw 'Keep job actions disabled until the legacy Worker has drained and the federated deployment is verified.'
}
$accountJson = az account show --only-show-errors --output json
if ($LASTEXITCODE) { throw 'An active destination Azure CLI session is required.' }
$account = $accountJson | ConvertFrom-Json
$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$source = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
if (!$account.id -or !$account.tenantId -or [guid]$account.id -eq [guid]::Empty -or [guid]$account.tenantId -eq [guid]::Empty -or
    $source.destinationTenantId -ne $account.tenantId -or $source.instance -cne $Instance -or
    ($SubscriptionId -and "$SubscriptionId" -ne $account.id)) { throw 'Azure subscription, destination tenant or instance mismatch.' }
$deploymentPath = Join-Path $instancePath 'deployment.json'
$previous = if (Test-Path -LiteralPath $deploymentPath) {
    Get-Content -Raw -LiteralPath $deploymentPath | ConvertFrom-Json
}
if ($previous -and ($previous.subscriptionId -ne $account.id -or $previous.resourceGroup -ne $ResourceGroup -or
    $previous.destinationTenantId -ne $account.tenantId -or $previous.sourceTenantId -ne $source.sourceTenantId -or
    $previous.instance -cne $Instance -or
    ($previous.destinationDelegatedClientId -and $previous.destinationDelegatedClientId -ne $source.destinationDelegatedClientId))) {
    throw 'Existing deployment belongs to a different subscription, resource group, instance, registration or tenant pair.'
}
if ($KeepLegacyDestinationReference -and !$previous) {
    throw 'Only an existing deployment can retain a legacy Worker reference.'
}
if (!$source.sourceTenantId -or !$source.sourceClientId -or !$source.sourceApplicationObjectId -or
    [guid]$source.sourceTenantId -eq [guid]::Empty -or [guid]$source.sourceClientId -eq [guid]::Empty -or
    [guid]$source.sourceApplicationObjectId -eq [guid]::Empty -or
    $source.sourceTenantId -eq $source.destinationTenantId -or !$source.sourceSiteId) {
    throw 'Invalid source handoff. Run source Entra PreDeploy before deploying.'
}
if (!$source.destinationDelegatedClientId -or !$source.destinationDelegatedApplicationObjectId -or
    $source.destinationDelegatedClientId -eq $source.sourceClientId -or
    [guid]$source.destinationDelegatedClientId -eq [guid]::Empty -or
    [guid]$source.destinationDelegatedApplicationObjectId -eq [guid]::Empty) { throw 'Run destination Entra PreDeploy before deploying the delegated app settings.' }
$parameterPath = Join-Path $instancePath 'main.bicepparam'
if (!$ApplicationOnly -and !(Test-Path -LiteralPath $parameterPath -PathType Leaf)) {
    throw 'Missing main.bicepparam. Restore the instance parameters or run PreDeploy -Initialize.'
}
Write-Information -InformationAction Continue "Deploying $Instance in tenant $($account.tenantId), subscription $($account.id), group $ResourceGroup."
$name = "spmove-$([datetime]::UtcNow.ToString('yyyyMMdd-HHmmss'))"
$inputs = @{
    SPMOVE_SOURCE_TENANT_ID=$source.sourceTenantId
    SPMOVE_SOURCE_CLIENT_ID=$source.sourceClientId
    SPMOVE_DESTINATION_DELEGATED_CLIENT_ID=$source.destinationDelegatedClientId
    SPMOVE_SOURCE_SITE_ID=$source.sourceSiteId
    SPMOVE_SOURCE_CLIENT_SECRET=''
    # Never pass an inherited legacy input to deployment. Restore the caller's environment in finally.
    SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET=''
}
$secretInputs = [ordered]@{
    SPMOVE_SOURCE_CLIENT_SECRET='source-client-secret'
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
    $rbac = $DeployRbac.IsPresent.ToString().ToLowerInvariant()
    $secrets = $DeploySecrets.IsPresent.ToString().ToLowerInvariant()
    $warm = $WarmTransfer.IsPresent.ToString().ToLowerInvariant()
    $actions = $EnableJobActions.IsPresent.ToString().ToLowerInvariant()
    $legacy = $KeepLegacyDestinationReference.IsPresent.ToString().ToLowerInvariant()
    if ($WarmTransfer) {
        Write-Information -InformationAction Continue 'Four billed Flex instances will remain ready until the next deployment without -WarmTransfer.'
    }
    if ($ApplicationOnly) {
        if (!$previous) { throw 'Application-only deployment requires an existing deployment handoff.' }
        if ($previous.keepLegacyDestinationReference -and $EnableJobActions) {
            throw 'Complete the federated deployment and acceptance checks before enabling job actions.'
        }
        Assert-DestinationDeployment -Instance $Instance -Registration $source -Deployment $previous
        Assert-HostIdentities -Deployment $previous
        Assert-LinkedBackendAuthentication -Deployment $previous -PreparingLegacyWorker:$KeepLegacyDestinationReference
        Assert-ApplicationSettings -Deployment $previous -KeepLegacy:$KeepLegacyDestinationReference
        $applicationPath = Join-Path $PSScriptRoot '../application.bicep'
        $suffix = $previous.staticSite.Substring('swa-spmove-'.Length)
        $bindings = @("instance=$Instance", "suffix=$suffix", "sourceTenantId=$($source.sourceTenantId)",
            "sourceClientId=$($source.sourceClientId)", "sourceSiteId=$($source.sourceSiteId)",
            "destinationDelegatedClientId=$($source.destinationDelegatedClientId)", "enableJobActions=$actions")
        $bindings += "keepLegacyDestinationReference=$legacy"
        $result = az deployment group create --name $name --subscription $account.id --resource-group $ResourceGroup --mode Incremental --template-file $applicationPath --parameters @bindings --query properties.outputs --only-show-errors --output json
    } else {
        $result = az deployment group create --name $name --subscription $account.id --resource-group $ResourceGroup --parameters $parameterPath --parameters "instance=$Instance" "deployRbac=$rbac" "deploySecrets=$secrets" "warmTransfer=$warm" "enableJobActions=$actions" "keepLegacyDestinationReference=$legacy" --query properties.outputs --only-show-errors --output json
    }
    if ($LASTEXITCODE) { throw 'Azure deployment failed.' }
    $outputs = $result | ConvertFrom-Json
    if ($outputs.destinationTenantId.value -ne $account.tenantId -or $outputs.subscriptionId.value -ne $account.id) {
        throw 'Deployment returned an unexpected subscription or destination tenant.'
    }
    $handoff = [ordered]@{
        instance=$outputs.deployedInstance.value; sourceTenantId=$source.sourceTenantId; destinationTenantId=$account.tenantId
        destinationDelegatedClientId=$outputs.delegatedClientId.value
        subscriptionId=$account.id; resourceGroup=$ResourceGroup; workerPrincipalId=$outputs.workerPrincipalId.value
        workerClientId=$outputs.workerClientId.value; siteHostname=$outputs.siteHostname.value; vaultUri=$outputs.vaultUri.value
        workerIdentityResourceId=$outputs.workerIdentityResourceId.value
        swaPrincipalId=$outputs.swaPrincipalId.value; swaClientId=$outputs.swaClientId.value
        swaIdentityResourceId=$outputs.swaIdentityResourceId.value
        staticSite=$outputs.staticSite.value; functionName=$outputs.functionName.value; storageAccount=$outputs.storageAccount.value
    }
    if ($KeepLegacyDestinationReference) { $handoff.keepLegacyDestinationReference = $true }
    Assert-DestinationDeployment -Instance $Instance -Registration $source -Deployment $handoff
    foreach ($key in 'workerClientId','workerPrincipalId','swaClientId','swaPrincipalId','siteHostname') {
        if ($previous.$key -and $previous.$key -ne $handoff[$key]) {
            throw "The deployed $key changed. Review the existing installation before replacing the handoff."
        }
    }

    Assert-HostIdentities -Deployment $handoff
    if ($ApplicationOnly) {
        Assert-ApplicationSettings -Deployment $handoff -Verify -EnableJobActions:$EnableJobActions -KeepLegacy:$KeepLegacyDestinationReference
    }
    Assert-LinkedBackendAuthentication -Deployment $handoff
    $tempPath = Join-Path $instancePath ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($tempPath, ($handoff | ConvertTo-Json))
        [IO.File]::Move($tempPath, $deploymentPath, $true)
    } finally { [IO.File]::Delete($tempPath) }
    Write-WorkerPermissionHandoff -Deployment $handoff -InstancePath $instancePath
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
