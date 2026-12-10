#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Instance,
    [Parameter(Mandatory)][string]$StorageAccount,
    [Parameter(Mandatory)][string]$StaticSite,
    [Parameter(Mandatory)][guid]$UserObjectId,
    [Parameter(Mandatory)][string]$UserPrincipalName,
    [Parameter(Mandatory)][uri]$SourceSiteUrl,
    [Parameter(Mandatory)][uri]$DestinationSiteUrl,
    [guid]$AuthorMapJob
)
$ErrorActionPreference='Stop'
$root=Join-Path $PSScriptRoot "../instances/$Instance"
$deploy=Get-Content -Raw (Join-Path $root 'deployment.json') | ConvertFrom-Json
$group=$deploy.resourceGroup
$site=$StaticSite
$account=$StorageAccount
$dest=$deploy.destinationTenantId
$context=az account show --only-show-errors -o json | ConvertFrom-Json
if($LASTEXITCODE -or $context.id -ne $deploy.subscriptionId -or $context.tenantId -ne $dest){throw 'Unexpected subscription or tenant'}
$hostname=az staticwebapp show -g $group -n $site --query defaultHostname -o tsv
if($LASTEXITCODE -or $hostname -ne $deploy.siteHostname){throw 'Unexpected SWA hostname'}
foreach($url in $SourceSiteUrl,$DestinationSiteUrl){
 if($url.Scheme -ne 'https' -or !$url.Host.EndsWith('.sharepoint.com') -or !$url.IsDefaultPort -or $url.UserInfo -or $url.Query -or $url.Fragment){throw 'Invalid SharePoint site URL'}
}
$u=az rest --method get --url "https://graph.microsoft.com/v1.0/users/$($UserObjectId)?`$select=id,userPrincipalName" -o json |ConvertFrom-Json
if($LASTEXITCODE -or $u.userPrincipalName -ne $UserPrincipalName -or $u.id -ne "$UserObjectId"){throw 'Invalid target account'}
$records=az staticwebapp users list -g $group -n $site -o json |ConvertFrom-Json
if($LASTEXITCODE){throw 'SWA enrollment check failed'}
$members=@{}
foreach($r in $records){
 $v=if($r.properties){$r.properties}else{$r}
 $id=if($v.userId){$v.userId}else{$r.name}
 if($v.displayName -eq $u.userPrincipalName -and $v.provider -eq 'aad' -and $id -and 'migrationoperator' -in ($v.roles -split ',')){
  $members[$id]=@{upn=$u.userPrincipalName;id=$u.id;tenant=$dest}
 }
}
if($members.Count -ne 1){throw 'The intended user must accept the SWA migrationoperator invitation first'}
$policy=@{origin="https://$hostname";operators=$members;source=$SourceSiteUrl.AbsoluteUri.TrimEnd('/');destination=$DestinationSiteUrl.AbsoluteUri.TrimEnd('/')}
if($AuthorMapJob){$policy.authorMapJob="$AuthorMapJob"}
$base="https://management.azure.com/subscriptions/$($deploy.subscriptionId)/resourceGroups/$group/providers/Microsoft.Storage/storageAccounts/$account/blobServices/default/containers/spmove-ui?api-version=2023-05-01"
$names=az storage container-rm list -g $group --storage-account $account --query '[].name' -o json |ConvertFrom-Json
if($LASTEXITCODE){throw 'Could not inventory configuration'}
$etag='If-None-Match=*'
if('spmove-ui' -in $names){
 $existing=az rest --method get --url $base -o json |ConvertFrom-Json
 $previous=$existing.properties.metadata.policy|ConvertFrom-Json -AsHashtable
 foreach($key in 'origin','source','destination'){if($previous[$key] -ne $policy[$key]){throw 'Existing trial site pairing differs'}}
 foreach($key in $previous.operators.Keys){if(!$members.ContainsKey($key)){$members[$key]=$previous.operators[$key]}}
 if(!$AuthorMapJob -and $previous.authorMapJob){$policy.authorMapJob=$previous.authorMapJob}
 $etag="If-Match=$($existing.etag)"
}
$body=@{properties=@{publicAccess='None';metadata=@{policy=($policy|ConvertTo-Json -Depth 6 -Compress)}}}|ConvertTo-Json -Depth 6 -Compress
az rest --method put --url $base --body $body --headers $etag 'Content-Type=application/json' --output none
if($LASTEXITCODE){throw 'Policy update failed'}
"Authorized app accounts: $($members.Count)"
