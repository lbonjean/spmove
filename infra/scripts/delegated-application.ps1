function Set-DelegatedApplication {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '', Justification='Internal step of explicitly selected Entra setup phase.')]
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][ValidateSet('PreDeploy','PostDeploy')][string]$Phase,
        [Parameter(Mandatory)][ValidateSet('Source','Destination')][string]$Side,
        [Parameter(Mandatory)][string]$InstancePath,
        [switch]$CreateClientSecret
    )
    $ErrorActionPreference = 'Stop'
    $graph = 'https://graph.microsoft.com/v1.0'
    $handoffPath = Join-Path $InstancePath 'predeploy.json'
    $handoff = Get-Content -Raw -LiteralPath $handoffPath | ConvertFrom-Json -AsHashtable
    $source = $Side -eq 'Source'
    $secretInputVariable = if ($source) { 'SPMOVE_SOURCE_CLIENT_SECRET' } else { 'SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET' }
    $credentialDisplayName = if ($source) { "spmove-$($handoff.instance)-source" } else { "spmove-$($handoff.instance)-delegated" }
    $clientId = [guid]$(if ($source) { $handoff.sourceClientId } else { $handoff.destinationDelegatedClientId })
    if ($clientId -eq [guid]::Empty) { throw 'The instance handoff lacks the selected delegated client ID.' }
    $objectField = if ($source) { 'sourceApplicationObjectId' } else { 'destinationDelegatedApplicationObjectId' }
    $appUri = "$graph/applications(appId='$clientId')"
    $select = '?$select=id,appId,displayName,web,requiredResourceAccess,passwordCredentials'
    $app = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
    if ($app.appId -ne "$clientId" -or !$app.id -or
        $handoff[$objectField] -and $handoff[$objectField] -ne $app.id) { throw 'Unexpected application registration.' }
    if ($Phase -eq 'PostDeploy' -and !$handoff[$objectField]) { throw 'Run PreDeploy for this side before PostDeploy.' }
    if ($CreateClientSecret) {
        if ($Phase -ne 'PreDeploy') { throw 'Explicit credential creation belongs to PreDeploy.' }
        if ([Environment]::GetEnvironmentVariable($secretInputVariable)) { throw "$secretInputVariable already contains an input. Use deploy.ps1 -DeploySecrets." }
        $existingCredentials = @($app.passwordCredentials | Where-Object { $_ })
        if (!$source -and $existingCredentials.Count) { throw 'The destination app already has password credentials. Reuse an existing value or arrange an explicit rotation.' }
        if ($source -and ($existingCredentials | Where-Object { $_.displayName -eq $credentialDisplayName })) {
            throw 'A source setup credential was already issued. Reuse its value or arrange an explicit rotation.'
        }
    }

    $wanted = @(
        @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='Sites.FullControl.All'}
        @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='User.Read'}
        @{resource='00000003-0000-0ff1-ce00-000000000000'; type='Scope'; name='AllSites.FullControl'}
    )
    if ($source) { $wanted += @{resource='00000003-0000-0000-c000-000000000000'; type='Role'; name='Sites.Selected'} }
    $required = @($app.requiredResourceAccess | Where-Object { $_ })
    $changed = $false
    foreach ($need in $wanted) {
        $resourceUri = "$graph/servicePrincipals(appId='$($need.resource)')"
        $resource = Invoke-MgGraphRequest -Method GET -Uri ($resourceUri + '?$select=oauth2PermissionScopes,appRoles')
        $available = if ($need.type -eq 'Scope') { $resource.oauth2PermissionScopes } else { $resource.appRoles }
        $permission = @($available | Where-Object { $_.isEnabled -and $_.value -eq $need.name })
        if ($permission.Count -ne 1) { throw "Cannot resolve permission $($need.name)." }
        $need.id = $permission[0].id
        $row = $required | Where-Object { $_.resourceAppId -eq $need.resource } | Select-Object -First 1
        if (!$row) {
            $row = @{resourceAppId=$need.resource; resourceAccess=@()}
            $required += $row
        }
        if (!($row.resourceAccess | Where-Object { $_.id -eq $need.id -and $_.type -eq $need.type })) {
            if ($Phase -eq 'PostDeploy') { throw "Missing $($need.name). Run PreDeploy for this side first." }
            $row.resourceAccess = @($row.resourceAccess) + @{id=$need.id; type=$need.type}
            $changed = $true
        }
    }
    $callback = $null
    if ($Phase -eq 'PreDeploy') {
        $body = @{requiredResourceAccess=$required}
    } else {
        $deployment = Get-Content -Raw -LiteralPath (Join-Path $InstancePath 'deployment.json') | ConvertFrom-Json
        if ($deployment.instance -ne $handoff.instance -or $deployment.sourceTenantId -ne $handoff.sourceTenantId -or
            $deployment.destinationTenantId -ne $handoff.destinationTenantId) { throw 'Deployment and instance tenant handoffs disagree.' }
        $hostname = $deployment.siteHostname
        if (!$hostname -or $hostname -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]+$') { throw 'Invalid deployed site hostname.' }
        $callback = "https://$hostname/api/operator/session/$($Side.ToLowerInvariant())/callback"
        $changed = $callback -cnotin @($app.web.redirectUris)
        $body = @{web=@{redirectUris=@(@($app.web.redirectUris) + $callback | Where-Object { $_ } | Select-Object -Unique)}}
    }
    if ($changed) {
        $null = Invoke-MgGraphRequest -Method PATCH -Uri $appUri -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 20)
    }
    $verified = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
    if ($verified.appId -ne "$clientId" -or $verified.id -ne $app.id) { throw 'Application readback mismatch.' }
    foreach ($need in $wanted) {
        $row = $verified.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $need.resource }
        if (!($row.resourceAccess | Where-Object { $_.id -eq $need.id -and $_.type -eq $need.type })) {
            throw "Permission verification failed: $($need.name)."
        }
    }
    if ($Phase -eq 'PostDeploy' -and $callback -cnotin @($verified.web.redirectUris)) { throw 'Web callback verification failed.' }
    if ($Phase -eq 'PreDeploy') {
        # Preserve the existing source-runtime handoff and add only verified non-secret registration IDs.
        $handoff[$objectField] = $verified.id
        $tempPath = Join-Path $InstancePath ([IO.Path]::GetRandomFileName())
        try {
            [IO.File]::WriteAllText($tempPath, ($handoff | ConvertTo-Json -Depth 20))
            [IO.File]::Move($tempPath, $handoffPath, $true)
        } finally { [IO.File]::Delete($tempPath) }
    }
    if ($CreateClientSecret) {
        # Explicit issuance only; existing source credentials remain usable until the new value is deployed.
        $credential = $null
        try {
            $credentialBody = @{passwordCredential=@{displayName=$credentialDisplayName;endDateTime=[datetime]::UtcNow.AddDays(90).ToString('o')}}
            $credential = Invoke-MgGraphRequest -Method POST -Uri "$appUri/addPassword" -ContentType 'application/json' -Body ($credentialBody | ConvertTo-Json)
            if (!$credential.secretText -or !$credential.keyId) { throw 'Entra did not return a usable credential. Review the app before retrying.' }
            $credentialKeyId = $credential.keyId
            if ($credential.secretText.Length -lt 24 -or $credential.secretText -cnotmatch '[a-z]' -or
                $credential.secretText -cnotmatch '[A-Z]' -or $credential.secretText -notmatch '\d' -or
                $credential.secretText -notmatch '[^\p{L}\p{N}\s]') { throw "Credential $credentialKeyId does not meet the configured password requirements. Review the app before retrying." }
            [Environment]::SetEnvironmentVariable($secretInputVariable, $credential.secretText)
        } finally {
            if ($credential) { $credential.Clear() }
        }
        $verified = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
    }
    [pscustomobject]@{
        Phase=$Phase; Side=$Side; Instance=$handoff.instance
        TenantId=$(if ($source) { $handoff.sourceTenantId } else { $handoff.destinationTenantId })
        ClientId=$verified.appId; ApplicationObjectId=$verified.id; Application=$verified.displayName
        ConfigurationVerified=$true; ApplicationUpdated=$changed; WebCallback=$callback
        Permissions=($wanted | ForEach-Object { "$($_.type):$($_.name)" }) -join '; '
        HasUnexpiredClientSecret=[bool]@($verified.passwordCredentials | Where-Object { [datetimeoffset]$_.endDateTime -gt [datetimeoffset]::UtcNow }).Count
        Consent='Managed separately by the tenant administrator'
        ClientSecretCreated=$CreateClientSecret.IsPresent
        SecretInputVariable=$(if ($CreateClientSecret) { $secretInputVariable } else { $null })
        CredentialKeyId=$(if ($CreateClientSecret) { $credentialKeyId } else { $null })
    }
}
