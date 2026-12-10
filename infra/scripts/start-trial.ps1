#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Instance,
    [Parameter(Mandatory)][string]$StorageAccount,
    [Parameter(Mandatory)][uri]$DestinationSiteUrl,
    [Parameter(Mandatory)][string]$FileName,
    [string]$SourceAuthorLogin,
    [string]$DestinationAuthorLogin,
    [guid]$DestinationAuthorId
)
$ErrorActionPreference = 'Stop'
$deployment = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot "../instances/$Instance/deployment.json") | ConvertFrom-Json
$account = az account show --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or $account.id -ne $deployment.subscriptionId -or $account.tenantId -ne $deployment.destinationTenantId) { throw 'Unexpected destination context.' }
if ($DestinationSiteUrl.Scheme -ne 'https' -or !$DestinationSiteUrl.Host.EndsWith('.sharepoint.com') -or
    $DestinationSiteUrl.UserInfo -or $DestinationSiteUrl.Query -or $DestinationSiteUrl.Fragment -or !$DestinationSiteUrl.IsDefaultPort) { throw 'Invalid destination site URL.' }
if (!$FileName -or $FileName -match '[/\\]') { throw 'Supply a single source file name.' }
$me = az rest --method get --url 'https://graph.microsoft.com/v1.0/me?$select=id,userPrincipalName' --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or !$me.id -or !$me.userPrincipalName) { throw 'Unable to verify submitter.' }
$target = az storage account show -g $deployment.resourceGroup -n $StorageAccount --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or $target.publicNetworkAccess -ne 'Disabled') { throw 'Private trial storage account required.' }
$uri = "https://management.azure.com/$($target.id.TrimStart('/'))/blobServices/default/containers/spmove-trial?api-version=2023-05-01"
$job = [guid]::NewGuid().ToString()
$metadata = @{job=$job; phase='requested'; submitter=$me.id; upn=$me.userPrincipalName; site=$DestinationSiteUrl.AbsoluteUri.TrimEnd('/'); file=$FileName}
if ($SourceAuthorLogin -or $DestinationAuthorLogin -or $DestinationAuthorId) {
    if (!$SourceAuthorLogin -or !$DestinationAuthorLogin -or !$DestinationAuthorId -or $DestinationAuthorId -eq [guid]::Empty) {
        throw 'Supply the source login and both the destination login and object ID for an author mapping.'
    }
    $mapped = az rest --method get --url "https://graph.microsoft.com/v1.0/users/$($DestinationAuthorId)?`$select=id,userPrincipalName" --only-show-errors --output json | ConvertFrom-Json
    if ($LASTEXITCODE -or $mapped.id -ne "$DestinationAuthorId" -or $mapped.userPrincipalName -ne $DestinationAuthorLogin) { throw 'Destination author identity mismatch.' }
    $metadata.mapalias = $SourceAuthorLogin
    $metadata.maplogin = $mapped.userPrincipalName
    $metadata.mapobject = $mapped.id
}
$body = @{properties=@{metadata=$metadata;publicAccess='None'}} | ConvertTo-Json -Depth 4 -Compress
$containers = az storage container-rm list -g $deployment.resourceGroup --storage-account $StorageAccount --only-show-errors --query '[].name' --output json | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Could not check the trial control record.' }
$condition = 'If-None-Match=*'
if ('spmove-trial' -in $containers) {
    $previous = az rest --method get --url $uri --only-show-errors --output json | ConvertFrom-Json
    if ($LASTEXITCODE -or $previous.properties.metadata.phase -ne 'verified' -or !$previous.etag) { throw 'Review the existing unfinished trial before submitting another.' }
    $condition = "If-Match=$($previous.etag)"
}
az rest --method put --url $uri --body $body --headers $condition 'Content-Type=application/json' --only-show-errors --output none
if ($LASTEXITCODE) { throw 'Trial submission failed.' }
$job
