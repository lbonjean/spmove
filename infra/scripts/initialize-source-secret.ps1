#requires -Version 7.0
#requires -Modules Microsoft.Graph.Authentication
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [Parameter(Mandatory)][guid]$SubscriptionId,
    [string]$FixtureName
)
$ErrorActionPreference = 'Stop'
$instancePath = Join-Path $PSScriptRoot "../instances/$Instance"
$source = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'predeploy.json') | ConvertFrom-Json
$target = Get-Content -Raw -LiteralPath (Join-Path $instancePath 'deployment.json') | ConvertFrom-Json
if ($source.instance -ne $Instance -or $target.instance -ne $Instance -or
    $source.destinationTenantId -ne $target.destinationTenantId -or $source.sourceTenantId -ne $target.sourceTenantId -or
    $target.subscriptionId -ne "$SubscriptionId" -or $target.resourceGroup -ne $ResourceGroup) { throw 'Instance handoffs disagree.' }
$account = az account show --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or $account.id -ne "$SubscriptionId" -or $account.tenantId -ne $target.destinationTenantId) { throw 'Unexpected Azure context.' }
$graph = 'https://graph.microsoft.com/v1.0'
$context = Get-MgContext
if (!$context) { throw 'Source Graph context required.' }
$tenant = $context.TenantId
if (!$tenant) {
    $org = (Invoke-MgGraphRequest -Method GET -Uri "$graph/organization?`$select=id").value
    if (@($org).Count -ne 1) { throw 'Cannot verify source context.' }
    $tenant = $org[0].id
}
if ($tenant -ne $source.sourceTenantId) { throw 'Unexpected Graph tenant.' }
$appUri = "$graph/applications/$([guid]$source.sourceApplicationObjectId)"
$app = Invoke-MgGraphRequest -Method GET -Uri "$($appUri)?`$select=id,appId,passwordCredentials"
if ($app.appId -ne $source.sourceClientId) { throw 'Unexpected source registration.' }
if (@($app.passwordCredentials).Count -gt 0) { throw 'Registration already has password credentials. Use the existing value or arrange an explicit rotation.' }
if ($env:SPMOVE_SOURCE_CLIENT_SECRET) { throw 'An existing secret input is available. Use deploy.ps1 -DeploySecrets.' }
if (!$env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET) { throw 'Supply SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET securely before initial source credential setup; -DeploySecrets requires both declared values.' }

# The operator invokes this only for first setup. Entra returns the value once.
$body = @{passwordCredential=@{displayName="spmove-$Instance";endDateTime=[datetime]::UtcNow.AddDays(90).ToString('o')}}
$delivered = $false
$credential = Invoke-MgGraphRequest -Method POST -Uri "$appUri/addPassword" -Body ($body | ConvertTo-Json) -ContentType 'application/json'
try {
    if (!$credential.secretText) { throw 'Entra did not return a credential value.' }
    $env:SPMOVE_SOURCE_CLIENT_SECRET = $credential.secretText
    & (Join-Path $PSScriptRoot 'deploy.ps1') -Instance $Instance -ResourceGroup $ResourceGroup -SubscriptionId $SubscriptionId -DeploySecrets -NoGhContext
    $delivered = $true
    $token = Invoke-RestMethod -Method Post -Uri "https://login.microsoftonline.com/$tenant/oauth2/v2.0/token" -Body @{
        client_id=$source.sourceClientId; client_secret=$credential.secretText
        grant_type='client_credentials'; scope='https://graph.microsoft.com/.default'
    } -ErrorAction Stop
    $url = "$graph/sites/$($source.sourceSiteId)/drives?`$select=id,name,webUrl"
    do {
        $page = Invoke-RestMethod -Method Get -Uri $url -Headers @{Authorization="Bearer $($token.access_token)"}
        $page.value | Select-Object id,name,webUrl
        $url = $page.'@odata.nextLink'
    } while ($url)
    if ($FixtureName) {
        $inventory = Join-Path $PSScriptRoot '../../api-ui/source_inventory.py'
        python3 -B $inventory --handoff (Join-Path $instancePath 'predeploy.json') --name $FixtureName
        if ($LASTEXITCODE) { throw 'Fixture inventory failed.' }
    }
} catch {
    if ($delivered) { throw 'Credential deployment completed; app-only source verification failed.' }
    throw "Source credential $($credential.keyId) was issued; vault delivery requires review. Check the Azure deployment before retrying."
} finally {
    [Environment]::SetEnvironmentVariable('SPMOVE_SOURCE_CLIENT_SECRET', $null)
    $token = $null
    $credential.Clear()
}
