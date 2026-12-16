#requires -Version 7.0
# Initialize installation defaults or migrate the private legacy policy. Access comes only from Entra.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [string]$StorageAccount,
    [string]$StaticSite,
    [uri]$SourceSiteUrl,
    [uri]$DestinationSiteUrl,
    [guid]$AuthorMapJob,
    [ValidateSet('Off','Preview','Direct','Profiles','Paused')][string]$Selection
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'deployment-handoff.ps1')
$root = Join-Path $PSScriptRoot "../instances/$Instance"
$deploy = Get-Content -Raw -LiteralPath (Join-Path $root 'deployment.json') | ConvertFrom-Json
$registration = Get-Content -Raw -LiteralPath (Join-Path $root 'predeploy.json') | ConvertFrom-Json
Assert-DestinationDeployment -Instance $Instance -Registration $registration -Deployment $deploy
if ($deploy.keepLegacyDestinationReference -and $Selection -in 'Preview','Direct','Profiles') {
    throw 'Deploy the federated settings before enabling library selection.'
}
if (($StorageAccount -and $StorageAccount -ne $deploy.storageAccount) -or ($StaticSite -and $StaticSite -ne $deploy.staticSite)) {
    throw 'The supplied storage account or static site differs from the deployment.'
}
$subscription = $deploy.subscriptionId
$group = $deploy.resourceGroup
$account = $deploy.storageAccount
$tenant = ([guid]$deploy.destinationTenantId).ToString()
$context = az account show --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or $context.id -ne $subscription -or $context.tenantId -ne $tenant) {
    throw 'Unexpected subscription or tenant.'
}
$hostname = az staticwebapp show --subscription $subscription -g $group -n $deploy.staticSite --query defaultHostname --output tsv
if ($LASTEXITCODE -or $hostname -cne $deploy.siteHostname) { throw 'Unexpected SWA hostname.' }

# The operator uses the management plane. No access to private delegated sessions is needed.
$scope = "https://management.azure.com/subscriptions/$subscription/resourceGroups/$group/providers/Microsoft.Storage/storageAccounts/$account"
$base = "$scope/blobServices/default/containers/spmove-ui?api-version=2023-05-01"
$names = az storage container-rm list --subscription $subscription -g $group --storage-account $account --query '[].name' --output json | ConvertFrom-Json -NoEnumerate
if ($LASTEXITCODE -or $names -isnot [array]) { throw 'Could not inventory configuration.' }

$method = 'put'
$condition = 'If-None-Match=*'
$metadata = @{}
$existing = $null
$previous = @{}
if ('spmove-ui' -in $names) {
    $existing = az rest --method get --url $base --output json | ConvertFrom-Json -AsHashtable
    if ($LASTEXITCODE -or !$existing.etag -or !$existing.properties.metadata.policy) {
        throw 'Cannot verify the existing installation policy.'
    }
    $metadata = $existing.properties.metadata
    $previous = $metadata.policy | ConvertFrom-Json -AsHashtable
    if ($previous.origin -cne "https://$hostname" -or !$previous.source -or !$previous.destination -or
        ($previous.instance -and $previous.instance -cne $Instance) -or ($previous.tenant -and $previous.tenant -ne $tenant)) {
        throw 'Existing policy belongs to another installation or has incomplete defaults.'
    }
    if (!$SourceSiteUrl) { $SourceSiteUrl = [uri]$previous.source }
    if (!$DestinationSiteUrl) { $DestinationSiteUrl = [uri]$previous.destination }
    if ($previous.authorMapJob) {
        if ($AuthorMapJob -and "$AuthorMapJob" -ne $previous.authorMapJob) { throw 'Existing reviewed author mapping differs.' }
        $AuthorMapJob = [guid]$previous.authorMapJob
    }
    $method = 'patch'
    $condition = "If-Match=$($existing.etag)"
}

foreach ($url in $SourceSiteUrl, $DestinationSiteUrl) {
    if (!$url -or !$url.IsAbsoluteUri -or $url.Scheme -ne 'https' -or
        $url.Host -notmatch '^[a-z0-9][a-z0-9-]*\.sharepoint\.com$' -or !$url.IsDefaultPort -or
        $url.UserInfo -or $url.Query -or $url.Fragment) {
        throw 'Supply both direct HTTPS SharePoint site URLs without credentials, queries or fragments.'
    }
}
if (!$registration.sourceSiteId -or $SourceSiteUrl.Host -ne $registration.sourceSiteId.Split(',')[0] -or
    $SourceSiteUrl.Host -eq $DestinationSiteUrl.Host) { throw 'Unexpected SharePoint tenant boundaries.' }
$policy = [ordered]@{
    instance=$Instance;tenant=$tenant;origin="https://$hostname"
    source=$SourceSiteUrl.AbsoluteUri.TrimEnd('/');destination=$DestinationSiteUrl.AbsoluteUri.TrimEnd('/')
}
if ($previous.Count -and ($previous.source -cne $policy.source -or $previous.destination -cne $policy.destination)) {
    throw 'Existing site defaults differ.'
}
if ($AuthorMapJob) {
    if ($AuthorMapJob -eq [guid]::Empty) { throw 'Invalid reviewed author mapping ID.' }
    $policy.authorMapJob = "$AuthorMapJob"
}
if ($previous.Contains('selection') -and ($previous.selection -isnot [string] -or
    $previous.selection -cnotin '', 'preview', 'direct', 'profiles', 'paused')) {
    throw 'Unknown library selection policy. Review its format before updating.'
}
$mode = if ($PSBoundParameters.ContainsKey('Selection')) { $Selection.ToLowerInvariant() } else { $previous.selection }
if ($mode -and $mode -ne 'off') { $policy.selection = $mode }

# Preserve only verified historical ownership evidence. Neither website invitations nor labels confer access.
$owners = @{}
if (($previous.Contains('operators') -and $previous.operators -isnot [Collections.IDictionary]) -or
    ($previous.Contains('legacyOwners') -and $previous.legacyOwners -isnot [array])) {
    throw 'Invalid historical owner mappings. Review the existing policy.'
}
$records = @()
if ($previous.operators) { $records += @($previous.operators.Values) }
if ($previous.legacyOwners) { $records += @($previous.legacyOwners) }
foreach ($owner in $records) {
    $id = [guid]::Empty
    if ($owner -isnot [Collections.IDictionary] -or $owner.tenant -isnot [string] -or $owner.tenant -ne $tenant -or
        $owner.id -isnot [string] -or ![guid]::TryParseExact($owner.id, 'D', [ref]$id) -or $id -eq [guid]::Empty) {
        throw 'Invalid historical owner or destination tenant. Review the existing policy.'
    }
    $owners["$id"] = [ordered]@{id="$id";tenant=$tenant}
}
$policy.legacyOwners = @($owners.Keys | Sort-Object | ForEach-Object { $owners[$_] })
$serialized = $policy | ConvertTo-Json -Depth 6 -Compress
$changed = $metadata.policy -cne $serialized -or $existing.properties.publicAccess -ne 'None'
if ($changed) {
    $metadata.policy = $serialized
    $body = @{properties=@{publicAccess='None';metadata=$metadata}} | ConvertTo-Json -Depth 6 -Compress
    az rest --method $method --url $base --body $body --headers $condition 'Content-Type=application/json' --output none
    if ($LASTEXITCODE) { throw 'Installation policy update failed. Check concurrent changes before retrying.' }
    $result = az rest --method get --url $base --output json | ConvertFrom-Json
    if ($LASTEXITCODE -or $result.properties.publicAccess -ne 'None' -or $result.properties.metadata.policy -cne $serialized) {
        throw 'Private installation policy readback failed.'
    }
}
[pscustomobject]@{
    Instance=$Instance; ConfigurationVerified=$true; PolicyUpdated=$changed
    HistoricalOwnerCount=$owners.Count; HasAuthorMap=[bool]$policy.authorMapJob
    Selection=if ($policy.selection) { $policy.selection } else { 'off' }
}
