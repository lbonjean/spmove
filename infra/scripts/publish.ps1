#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$FunctionName,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9-]{0,39}$')][string]$Instance,
    [ValidateSet('Worker','Frontend')][string]$Component='Worker',
    [guid]$SubscriptionId
)
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '../..')
$deployment = Get-Content -Raw -LiteralPath "$root/infra/instances/$Instance/deployment.json" | ConvertFrom-Json
$account = az account show --only-show-errors --output json | ConvertFrom-Json
if ($LASTEXITCODE -or !$account.id -or !$account.tenantId -or $account.tenantId -ne $deployment.destinationTenantId -or
    $deployment.resourceGroup -ne $ResourceGroup -or $deployment.instance -ne $Instance) { throw 'Unexpected publication context.' }
$subscription = if ($PSBoundParameters.ContainsKey('SubscriptionId')) { $SubscriptionId.ToString() } else { $account.id }
if ($subscription -ne $deployment.subscriptionId) { throw 'Unexpected publication subscription.' }
if ($account.id -ne $subscription) {
    $target = az account show --subscription $subscription --only-show-errors --output json | ConvertFrom-Json
    if ($LASTEXITCODE -or $target.id -ne $subscription -or $target.tenantId -ne $account.tenantId -or
        !$account.user.name -or !$account.user.type -or $target.user.name -ne $account.user.name -or
        $target.user.type -ne $account.user.type) { throw 'Unexpected publication account.' }
}
if ($Component -eq 'Frontend') {
    $sites = az staticwebapp list --subscription $subscription -g $ResourceGroup -o json --only-show-errors | ConvertFrom-Json
    $site = @($sites | Where-Object { $_.defaultHostname -eq $deployment.siteHostname })
    if ($LASTEXITCODE -or $site.Count -ne 1) { throw 'Cannot identify instance frontend.' }
    Push-Location (Join-Path $root 'frontend')
    try {
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE) { throw 'Frontend dependencies unavailable.' }
        npm run build
        if ($LASTEXITCODE -or !(Test-Path 'dist/staticwebapp.config.json')) { throw 'Incomplete frontend build.' }
        $env:SWA_CLI_DEPLOYMENT_TOKEN = az staticwebapp secrets list --subscription $subscription -g $ResourceGroup -n $site[0].name --query properties.apiKey -o tsv --only-show-errors
        if ($LASTEXITCODE -or !$env:SWA_CLI_DEPLOYMENT_TOKEN) { throw 'Frontend publication credential unavailable.' }
        swa deploy ./dist --env production --no-use-keychain
        if ($LASTEXITCODE) { throw 'Frontend publication failed.' }
    } finally {
        Remove-Item Env:SWA_CLI_DEPLOYMENT_TOKEN -ErrorAction SilentlyContinue
        Pop-Location
    }
    return
}
$worker = az functionapp show --subscription $subscription -g $ResourceGroup -n $FunctionName --query id --output tsv
$expected = "/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$FunctionName"
if ($LASTEXITCODE -or $worker -ne $expected) { throw 'Function lookup failed.' }
$package = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([IO.Path]::GetRandomFileName()))
try {
    Copy-Item "$root/api-ui/*.py","$root/api-ui/requirements.txt","$root/api-ui/host.json" -Destination $package
    $dependencies = Join-Path $package '.python_packages/lib/site-packages'
    uv pip install --quiet --target $dependencies --python-version 3.12 --python-platform x86_64-manylinux_2_28 --only-binary :all: -r "$package/requirements.txt"
    if ($LASTEXITCODE) { throw 'Worker dependencies unavailable.' }
    Push-Location $package
    try {
        func azure functionapp publish $FunctionName --subscription $subscription --python --no-build
        if ($LASTEXITCODE) { throw 'Function publication failed.' }
    } finally { Pop-Location }
} finally { [IO.Directory]::Delete($package.FullName, $true) }
