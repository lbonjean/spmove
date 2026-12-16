function Get-DestinationAppRolePlan {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Application, [switch]$AddMissing)

    if ($null -eq $Application.appRoles) { throw 'Missing app role declarations. Review the destination registration.' }
    $roles = @($Application.appRoles)
    $ids = @{}
    $missing = @()
    # Keep any existing compatible IDs, including roles that already have assignments.
    $defaults = [ordered]@{
        Operator='1ae63d45-b4fa-5450-b709-799fae6adfac'
        Administrator='82ab49f9-9eaa-5233-a8f4-e0a3f9032d3d'
    }
    foreach ($value in $defaults.Keys) {
        $matching = @($roles | Where-Object { $_.value -eq $value })
        if ($matching.Count -gt 1 -or ($roles | Where-Object { $_.id -eq $defaults[$value] -and $_.value -cne $value }) -or
            $value -in $Application.api.oauth2PermissionScopes.value) {
            throw "Conflicting destination app role $value. Review the registration."
        }
        if ($matching.Count -eq 1) {
            $role = $matching[0]
            if ($role.value -cne $value -or $role.isEnabled -isnot [bool] -or !$role.isEnabled -or
                @($role.allowedMemberTypes).Count -ne 1 -or 'User' -cnotin $role.allowedMemberTypes -or
                !$role.id -or [guid]$role.id -eq [guid]::Empty -or @($roles | Where-Object { $_.id -eq $role.id }).Count -ne 1) {
                throw "Conflicting destination app role $value. Expected one enabled user role."
            }
            $ids[$value] = $role.id
        } else {
            if (!$AddMissing) { throw "Missing destination app role $value. Run destination PreDeploy." }
            $missing += $value
            $ids[$value] = $defaults[$value]
            $description = if ($value -eq 'Operator') { 'Submit and manage personal migration jobs.' }
                           else { 'Manage personal jobs and supervise, stop and archive jobs for this installation.' }
            $roles += @{id=$ids[$value];value=$value;displayName=$value;description=$description
                        isEnabled=$true;allowedMemberTypes=@('User')}
        }
    }
    # Graph replaces this entire collection. Include every existing writable field and omit read-only origin.
    $writable = foreach ($role in $roles) {
        @{id=$role.id;value=$role.value;displayName=$role.displayName;description=$role.description
          isEnabled=$role.isEnabled;allowedMemberTypes=@($role.allowedMemberTypes)}
    }
    return @{Ids=$ids;Roles=@($writable);Changed=($missing.Count -gt 0);Missing=$missing}
}

function Get-MissingDestinationTrust {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Uri, [Parameter(Mandatory)][array]$Expected)

    $next = $Uri
    $existing = @()
    do {
        $page = Invoke-MgGraphRequest -Method GET -Uri $next
        if ($null -eq $page.value) { throw 'Cannot read federated identity credentials.' }
        $existing += @($page.value)
        $next = $page.'@odata.nextLink'
        if ($next -and (!$next.StartsWith("$($Uri)?", [StringComparison]::OrdinalIgnoreCase) -or !$page.value.Count)) {
            throw 'Unexpected federated credential continuation.'
        }
    } while ($next -and $existing.Count -le 20)
    $missing = @()
    foreach ($trust in $Expected) {
        # A compatible credential can already exist under an administrator-selected name.
        $related = @($existing | Where-Object { $_.name -eq $trust.name -or $_.subject -eq $trust.subject })
        if (!$related.Count) {
            $missing += $trust
        } elseif ($related.Count -ne 1 -or $related[0].issuer -cne $trust.issuer -or
            $related[0].subject -cne $trust.subject -or @($related[0].audiences).Count -ne 1 -or
            $related[0].audiences[0] -cne $trust.audiences[0]) {
            throw "Conflicting federated identity credential for $($trust.name). Review the registration."
        }
    }
    if ($existing.Count + $missing.Count -gt 20) { throw 'Insufficient space for the two federated identity credentials.' }
    return $missing
}

function Set-DelegatedApplication {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '', Justification='Internal step of explicitly selected Entra setup phase.')]
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][ValidateSet('PreDeploy','PostDeploy')][string]$Phase,
        [Parameter(Mandatory)][ValidateSet('Source','Destination')][string]$Side,
        [Parameter(Mandatory)][string]$InstancePath,
        [Parameter(Mandatory)][System.Collections.IDictionary]$Handoff,
        [string]$PreviousJson,
        [switch]$GraphReadOnly,
        [switch]$CreateClientSecret
    )
    $ErrorActionPreference = 'Stop'
    $graph = 'https://graph.microsoft.com/v1.0'
    $handoffPath = Join-Path $InstancePath 'predeploy.json'
    $source = $Side -eq 'Source'
    if ($GraphReadOnly -and $CreateClientSecret) { throw '-GraphReadOnly cannot issue a client secret.' }
    if ($CreateClientSecret -and (!$source -or $Phase -ne 'PreDeploy')) {
        throw '-CreateClientSecret requires -Phase PreDeploy and -Side Source.'
    }
    $secretInputVariable = 'SPMOVE_SOURCE_CLIENT_SECRET'
    $credentialDisplayName = "spmove-$($handoff.instance)-source"
    $clientId = [guid]$(if ($source) { $handoff.sourceClientId } else { $handoff.destinationDelegatedClientId })
    if ($clientId -eq [guid]::Empty) { throw 'The instance handoff lacks the selected delegated client ID.' }
    $objectField = if ($source) { 'sourceApplicationObjectId' } else { 'destinationDelegatedApplicationObjectId' }
    $appUri = "$graph/applications(appId='$clientId')"
    $select = '?$select=id,appId,displayName,web,requiredResourceAccess'
    if ($source) { $select += ',passwordCredentials' } else { $select += ',appRoles,api' }
    $app = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
    if ($app.appId -ne "$clientId" -or !$app.id -or [guid]$app.id -eq [guid]::Empty -or
        $handoff[$objectField] -and $handoff[$objectField] -ne $app.id) { throw 'Unexpected application registration.' }
    if ($Phase -eq 'PostDeploy' -and !$handoff[$objectField]) { throw 'Run PreDeploy for this side before PostDeploy.' }
    if (!$source) {
        $rolePlan = Get-DestinationAppRolePlan -Application $app -AddMissing:($Phase -eq 'PreDeploy')
    }
    if ($CreateClientSecret) {
        if ([Environment]::GetEnvironmentVariable($secretInputVariable)) { throw "$secretInputVariable already contains an input. Use deploy.ps1 -DeploySecrets." }
        $existingCredentials = @($app.passwordCredentials | Where-Object { $_ })
        if ($existingCredentials | Where-Object { $_.displayName -eq $credentialDisplayName }) {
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
    # Describe the same differences that drive the update, without returning a Graph payload.
    $instructions = @()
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
            $apiName = if ($need.resource -eq '00000003-0000-0000-c000-000000000000') { 'Microsoft Graph' } else { 'SharePoint' }
            $kind = if ($need.type -eq 'Scope') { 'Delegated' } else { 'Application' }
            $instructions += "API permissions > $apiName > $kind > $($need.name)"
            if (!$GraphReadOnly) { $row.resourceAccess = @($row.resourceAccess) + @{id=$need.id; type=$need.type} }
            $changed = $true
        }
    }
    $callback = $null
    $websiteCallback = $null
    $missingTrusts = @()
    if ($Phase -eq 'PreDeploy') {
        $body = @{}
        if ($changed) { $body.requiredResourceAccess = $required }
        if (!$source -and $rolePlan.Changed) {
            foreach ($value in $rolePlan.Missing) {
                $instructions += "App roles > Users/Groups > Value = $value (enabled)"
            }
            $body.appRoles = $rolePlan.Roles
            $changed = $true
        }
    } else {
        $deployment = Get-Content -Raw -LiteralPath (Join-Path $InstancePath 'deployment.json') | ConvertFrom-Json -AsHashtable
        if ($deployment.instance -ne $handoff.instance -or $deployment.sourceTenantId -ne $handoff.sourceTenantId -or
            $deployment.destinationTenantId -ne $handoff.destinationTenantId) { throw 'Deployment and instance tenant handoffs disagree.' }
        $hostname = $deployment.siteHostname
        if (!$hostname -or $hostname -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]+$') { throw 'Invalid deployed site hostname.' }
        $callback = "https://$hostname/auth/$($Side.ToLowerInvariant())/callback"
        $callbacks = @($callback)
        if (!$source) {
            . (Join-Path $PSScriptRoot 'deployment-handoff.ps1')
            Assert-DestinationDeployment -Instance (Split-Path -Leaf $InstancePath) -Registration $handoff -Deployment $deployment
            $websiteCallback = "https://$hostname/.auth/login/aad/callback"
            $callbacks += $websiteCallback

            # Confirm the client, principal and ARM resource binding before trusting either workload.
            $issuer = "https://login.microsoftonline.com/$([guid]$handoff.destinationTenantId)/v2.0"
            $trusts = foreach ($workload in 'swa','worker') {
                $subject = ([guid]$deployment[$workload + 'PrincipalId']).ToString()
                $principalUri = "$graph/servicePrincipals/$subject" + '?$select=id,appId,servicePrincipalType,alternativeNames'
                $principal = Invoke-MgGraphRequest -Method GET -Uri $principalUri
                if ($principal.id -ne $subject -or $principal.servicePrincipalType -cne 'ManagedIdentity' -or
                    $principal.appId -ne $deployment[$workload + 'ClientId'] -or
                    $deployment[$workload + 'IdentityResourceId'] -notin $principal.alternativeNames) {
                    throw "Unexpected deployed identity for $workload. Verify deployment.json and the Graph principal."
                }
                @{name="spmove-$($handoff.instance)-$workload";issuer=$issuer;subject=$subject
                  audiences=@('api://AzureADTokenExchange')}
            }
            $trustUri = "$graph/applications/$($app.id)/federatedIdentityCredentials"
            $missingTrusts = @(Get-MissingDestinationTrust -Uri $trustUri -Expected $trusts)
        }
        $redirects = @($app.web.redirectUris | Where-Object { $_ })
        foreach ($uri in $callbacks) {
            if ($uri -cnotin $redirects) {
                $instructions += "Authentication > Web > Redirect URI = $uri"
                $redirects += $uri
                $changed = $true
            }
        }
        $body = @{web=@{redirectUris=$redirects}}
        if (!$source) {
            # SWA requests code + id_token. Preserve the independent access-token setting.
            $implicit = $app.web.implicitGrantSettings
            if ($implicit.enableIdTokenIssuance -isnot [bool] -or $implicit.enableAccessTokenIssuance -isnot [bool]) {
                throw 'Cannot verify the destination Web token settings.'
            }
            $previousAccessTokens = $implicit.enableAccessTokenIssuance
            if (!$implicit.enableIdTokenIssuance) {
                $instructions += 'Authentication > Web > Enable ID tokens and preserve the access token setting'
                $body.web.implicitGrantSettings = @{
                    enableIdTokenIssuance=$true
                    enableAccessTokenIssuance=$previousAccessTokens
                }
                $changed = $true
            }
        }
    }
    if ($GraphReadOnly -and ($changed -or $missingTrusts.Count)) {
        foreach ($trust in $missingTrusts) {
            $instructions += "Federated credentials > Name = $($trust.name), Issuer = $($trust.issuer), Subject = $($trust.subject), Audience = $($trust.audiences[0])"
        }
        throw ("Missing settings in Entra for $Side app $clientId. Complete these in the portal and rerun the same command.`n - " + ($instructions -join "`n - "))
    }
    if ($changed) {
        try {
            $null = Invoke-MgGraphRequest -Method PATCH -Uri $appUri -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 20)
        } catch {
            if ([int]$_.Exception.Response.StatusCode -eq 403) {
                throw ("Graph denied the $Side application update (HTTP 403). Configure these settings in Entra and rerun with -GraphReadOnly.`n - " + ($instructions -join "`n - "))
            }
            throw
        }
    }
    foreach ($trust in $missingTrusts) {
        $null = Invoke-MgGraphRequest -Method POST -Uri $trustUri -ContentType 'application/json' -Body ($trust | ConvertTo-Json)
        $changed = $true
    }
    $verified = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
    if ($verified.appId -ne "$clientId" -or $verified.id -ne $app.id) { throw 'Application readback mismatch.' }
    if (!$source) {
        $confirmed = Get-DestinationAppRolePlan -Application $verified
        foreach ($value in $rolePlan.Ids.Keys) {
            if ($confirmed.Ids[$value] -ne $rolePlan.Ids[$value]) { throw "Destination role ID readback mismatch for $value." }
        }
    }
    foreach ($need in $wanted) {
        $row = $verified.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $need.resource }
        if (!($row.resourceAccess | Where-Object { $_.id -eq $need.id -and $_.type -eq $need.type })) {
            throw "Permission verification failed: $($need.name)."
        }
    }
    if ($Phase -eq 'PostDeploy') {
        foreach ($uri in $redirects) {
            if ($uri -cnotin @($verified.web.redirectUris)) { throw 'Web callback verification failed.' }
        }
        if (!$source) {
            $saved = $verified.web.implicitGrantSettings
            if ($saved.enableIdTokenIssuance -isnot [bool] -or !$saved.enableIdTokenIssuance -or
                $saved.enableAccessTokenIssuance -isnot [bool] -or $saved.enableAccessTokenIssuance -ne $previousAccessTokens) {
                throw 'Destination Web token settings readback failed.'
            }
        }
        if (!$source -and @(Get-MissingDestinationTrust -Uri $trustUri -Expected $trusts).Count) {
            throw 'Federated credential readback incomplete. Check Graph propagation before rerunning PostDeploy.'
        }
    }
    if ($Phase -eq 'PreDeploy') {
        # Preserve the existing source-runtime handoff and add only verified non-secret registration IDs.
        $handoff[$objectField] = $verified.id
        $null = [IO.Directory]::CreateDirectory($InstancePath)
        $tempPath = Join-Path $InstancePath ([IO.Path]::GetRandomFileName())
        try {
            [IO.File]::WriteAllText($tempPath, ($handoff | ConvertTo-Json -Depth 20))
            if ($PreviousJson -and [IO.File]::ReadAllText($handoffPath) -cne $PreviousJson) {
                throw 'predeploy.json changed during setup. Review the newer registration before retrying.'
            }
            [IO.File]::Move($tempPath, $handoffPath, [bool]$PreviousJson)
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
        ServicePrincipalId=$(if ($source) { $handoff.sourcePrincipalId } else { $handoff.destinationPrincipalId })
        ConfigurationVerified=$true; ApplicationUpdated=$changed; WebCallback=$callback
        WebsiteCallback=$websiteCallback
        WebsiteIdTokensEnabled=$(if ($websiteCallback) { $verified.web.implicitGrantSettings.enableIdTokenIssuance })
        FederatedSubjects=$(if ($websiteCallback) { $trusts.subject })
        UserRoleIds=$(if (!$source) { $rolePlan.Ids })
        Permissions=($wanted | ForEach-Object { "$($_.type):$($_.name)" }) -join '; '
        HasUnexpiredClientSecret=$(if ($source) { [bool]@($verified.passwordCredentials | Where-Object { [datetimeoffset]$_.endDateTime -gt [datetimeoffset]::UtcNow }).Count })
        Consent='Managed separately by the tenant administrator'
        ClientSecretCreated=$CreateClientSecret.IsPresent
        SecretInputVariable=$(if ($CreateClientSecret) { $secretInputVariable } else { $null })
        CredentialKeyId=$(if ($CreateClientSecret) { $credentialKeyId } else { $null })
    }
}
