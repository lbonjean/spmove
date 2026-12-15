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
# Entra setup may have left deployment inputs in this PowerShell process.
# The build and publication clients only need the existing Azure CLI session.
$previousToken = $env:SWA_CLI_DEPLOYMENT_TOKEN
$inputs = @(Get-Item -Path Env:SPMOVE_*_CLIENT_SECRET)
try {
    if (Test-Path Env:SWA_CLI_DEPLOYMENT_TOKEN) { Remove-Item Env:SWA_CLI_DEPLOYMENT_TOKEN }
    foreach ($entry in $inputs) { Remove-Item -LiteralPath ("Env:" + $entry.Name) }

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
    . (Join-Path $PSScriptRoot 'deployment-handoff.ps1')
    $registration = Get-Content -Raw -LiteralPath "$root/infra/instances/$Instance/predeploy.json" | ConvertFrom-Json
    Assert-DestinationDeployment -Instance $Instance -Registration $registration -Deployment $deployment
    if ($deployment.functionName -ne $FunctionName) { throw 'Unexpected instance Function name.' }
    if ($Component -eq 'Frontend' -and $deployment.keepLegacyDestinationReference) {
        throw 'The handoff still targets the legacy Worker. Deploy the federated settings before publishing the frontend.'
    }
    Assert-LinkedBackendAuthentication -Deployment $deployment
    if ($Component -eq 'Frontend') {
        $sites = az staticwebapp list --subscription $subscription -g $ResourceGroup -o json --only-show-errors | ConvertFrom-Json
        $site = @($sites | Where-Object { $_.defaultHostname -eq $deployment.siteHostname -and $_.name -eq $deployment.staticSite })
        if ($LASTEXITCODE -or $site.Count -ne 1) { throw 'Cannot identify instance frontend.' }
        Push-Location (Join-Path $root 'frontend')
        try {
            $reviewedConfig = Get-Content -Raw -LiteralPath 'public/staticwebapp.config.json'
            $relay = @{}
            foreach ($file in 'auth-callback.html','auth-callback.js') {
                $relay[$file] = (Get-FileHash -LiteralPath "public/$file" -Algorithm SHA256).Hash
            }
            npm ci --no-audit --no-fund --ignore-scripts
            if ($LASTEXITCODE) { throw 'Frontend dependencies unavailable.' }
            npm run build
            if ($LASTEXITCODE -or !(Test-Path -LiteralPath 'dist/staticwebapp.config.json') -or
                !(Test-Path -LiteralPath 'dist/auth-callback.html') -or !(Test-Path -LiteralPath 'dist/auth-callback.js')) {
                throw 'Incomplete frontend build.'
            }

            # Only the built copy receives the verified, single-tenant issuer.
            $configPath = Join-Path $root 'frontend/dist/staticwebapp.config.json'
            $built = Get-Content -Raw -LiteralPath $configPath
            $config = $built | ConvertFrom-Json -AsHashtable
            $provider = $config.auth.identityProviders.azureActiveDirectory
            $template = 'https://login.microsoftonline.com/__DESTINATION_TENANT_ID__/v2.0'
            if ($provider.registration.openIdIssuer -cne $template) {
                throw 'Unexpected or unresolved destination tenant in SWA configuration.'
            }
            if ($built -cne $reviewedConfig) {
                throw 'SWA authentication configuration or route rules changed during the build.'
            }
            foreach ($file in $relay.Keys) {
                if ((Get-FileHash -LiteralPath "dist/$file" -Algorithm SHA256).Hash -cne $relay[$file]) {
                    throw 'Delegated callback relay changed during the build.'
                }
            }
            $issuer = "https://login.microsoftonline.com/$([guid]$deployment.destinationTenantId)/v2.0"
            $provider.registration.openIdIssuer = $issuer
            [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json -Depth 20))
            $published = Get-Content -Raw -LiteralPath $configPath
            $effective = $published | ConvertFrom-Json -AsHashtable
            $provider = $effective.auth.identityProviders.azureActiveDirectory
            if ($published.Contains('__DESTINATION_TENANT_ID__') -or $provider.registration.openIdIssuer -cne $issuer -or
                $effective.auth.identityProviders.Count -ne 1 -or $effective.auth.rolesSource -cne '/api/roles' -or
                $provider.registration.clientIdSettingName -cne 'DESTINATION_DELEGATED_CLIENT_ID' -or
                $provider.registration.clientSecretSettingName -cne 'OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID' -or
                ($provider.login.loginParameters -join ',') -cne 'prompt=select_account') {
                throw 'Invalid effective SWA authentication configuration.'
            }
            $env:SWA_CLI_DEPLOYMENT_TOKEN = az staticwebapp secrets list --subscription $subscription -g $ResourceGroup -n $site[0].name --query properties.apiKey -o tsv --only-show-errors
            if ($LASTEXITCODE -or !$env:SWA_CLI_DEPLOYMENT_TOKEN) { throw 'Frontend publication credential unavailable.' }
            swa deploy ./dist --swa-config-location ./dist --env production --no-use-keychain
            if ($LASTEXITCODE) { throw 'Frontend publication failed.' }
        } finally {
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
} finally {
    $env:SWA_CLI_DEPLOYMENT_TOKEN = $previousToken
    foreach ($entry in $inputs) { [Environment]::SetEnvironmentVariable($entry.Name, $entry.Value) }
    $previousToken = $inputs = $entry = $null
}
