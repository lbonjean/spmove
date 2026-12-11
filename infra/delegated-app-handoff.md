# Existing app registrations: tenant administrator handoff

For the administrators of the source and destination tenants of SPMove `devtestspmove`. Run each block with PowerShell 7 and an existing delegated Microsoft.Graph.Authentication session in the stated tenant, with Application.ReadWrite.All and authority to update that application. The blocks are independent and require no repository checkout.

These blocks configure the existing applications' Web authorization-code callbacks and required API permissions, preserving existing required permissions and existing Web redirect URIs. The source block also ensures its Graph application Sites.Selected permission remains configured. Destination runtime Sites.Selected permissions belong to the separate worker managed identity and are not added to the delegated management app.

After running their block, each tenant administrator grants admin consent to the resulting configured permissions in **Entra ID > App registrations > the client ID below > API permissions > Grant admin consent**. The blocks do not issue consent, site grants, credentials or Azure resource changes. No implicit grant flow is needed for the server-side authorization-code flow.

## Source administrator: cxnhub.be

Tenant: `c49ed456-5b96-40d7-b0a9-018e2e631e07`. Existing app: `fd9a70f7-1ecb-4d55-a3da-222b45d9099b`.

```powershell
$ErrorActionPreference = 'Stop'
Import-Module Microsoft.Graph.Authentication
$tenantId = 'c49ed456-5b96-40d7-b0a9-018e2e631e07'
$clientId = 'fd9a70f7-1ecb-4d55-a3da-222b45d9099b'
$callback = 'https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/source/callback'
$graph = 'https://graph.microsoft.com/v1.0'

# Reuse an existing delegated administrator session in this tenant.
$context = Get-MgContext
if (!$context -or $context.AuthType -ne 'Delegated' -or $context.TenantId -ne $tenantId) {
    throw "Use an existing delegated Graph session in tenant $tenantId with Application.ReadWrite.All."
}
$appUri = "$graph/applications(appId='$clientId')"
$select = '?$select=id,appId,displayName,web,requiredResourceAccess,passwordCredentials'
$app = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
if ($app.appId -ne $clientId) { throw 'Unexpected application registration.' }

$wanted = @(
    @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='Sites.FullControl.All'}
    @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='User.Read'}
    @{resource='00000003-0000-0000-c000-000000000000'; type='Role'; name='Sites.Selected'}
    @{resource='00000003-0000-0ff1-ce00-000000000000'; type='Scope'; name='AllSites.FullControl'}
)
$required = @($app.requiredResourceAccess | Where-Object { $_ })
$changed = $callback -cnotin @($app.web.redirectUris)
foreach ($need in $wanted) {
    # Resolve permission IDs from the API's own service principal.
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
        $row.resourceAccess = @($row.resourceAccess) + @{id=$need.id; type=$need.type}
        $changed = $true
    }
}
if ($changed) {
    $body = @{
        web = @{redirectUris=@(@($app.web.redirectUris) + $callback | Where-Object { $_ } | Select-Object -Unique)}
        requiredResourceAccess = $required
    }
    $null = Invoke-MgGraphRequest -Method PATCH -Uri $appUri -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 20)
}

# Read back the callback and every requested permission. Consent is a separate admin action.
$verified = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
if ($verified.appId -ne $clientId -or $callback -cnotin @($verified.web.redirectUris)) {
    throw 'Application or Web callback verification failed.'
}
foreach ($need in $wanted) {
    $row = $verified.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $need.resource }
    if (!($row.resourceAccess | Where-Object { $_.id -eq $need.id -and $_.type -eq $need.type })) {
        throw "Permission verification failed: $($need.name)."
    }
}
[pscustomobject]@{
    TenantId=$tenantId; ClientId=$verified.appId; Application=$verified.displayName
    WebCallback=$callback; ConfigurationVerified=$true; ApplicationUpdated=$changed
    Permissions=($wanted | ForEach-Object { "$($_.type):$($_.name)" }) -join '; '
    HasUnexpiredClientSecret=[bool]@($verified.passwordCredentials | Where-Object { [datetimeoffset]$_.endDateTime -gt [datetimeoffset]::UtcNow }).Count
    Consent='To be completed by the tenant administrator'
} | Format-List
```

## Destination administrator: cxndev.be

Tenant: `4d47c882-a02f-47b6-9335-89ea4dd168e8`. Existing delegated management app: `89043e56-b073-4bda-9271-fe65fa5c485b`.

```powershell
$ErrorActionPreference = 'Stop'
Import-Module Microsoft.Graph.Authentication
$tenantId = '4d47c882-a02f-47b6-9335-89ea4dd168e8'
$clientId = '89043e56-b073-4bda-9271-fe65fa5c485b'
$callback = 'https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/destination/callback'
$graph = 'https://graph.microsoft.com/v1.0'

# Reuse an existing delegated administrator session in this tenant.
$context = Get-MgContext
if (!$context -or $context.AuthType -ne 'Delegated' -or $context.TenantId -ne $tenantId) {
    throw "Use an existing delegated Graph session in tenant $tenantId with Application.ReadWrite.All."
}
$appUri = "$graph/applications(appId='$clientId')"
$select = '?$select=id,appId,displayName,web,requiredResourceAccess,passwordCredentials'
$app = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
if ($app.appId -ne $clientId) { throw 'Unexpected application registration.' }

$wanted = @(
    @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='Sites.FullControl.All'}
    @{resource='00000003-0000-0000-c000-000000000000'; type='Scope'; name='User.Read'}
    @{resource='00000003-0000-0ff1-ce00-000000000000'; type='Scope'; name='AllSites.FullControl'}
)
$required = @($app.requiredResourceAccess | Where-Object { $_ })
$changed = $callback -cnotin @($app.web.redirectUris)
foreach ($need in $wanted) {
    # Resolve permission IDs from the API's own service principal.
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
        $row.resourceAccess = @($row.resourceAccess) + @{id=$need.id; type=$need.type}
        $changed = $true
    }
}
if ($changed) {
    $body = @{
        web = @{redirectUris=@(@($app.web.redirectUris) + $callback | Where-Object { $_ } | Select-Object -Unique)}
        requiredResourceAccess = $required
    }
    $null = Invoke-MgGraphRequest -Method PATCH -Uri $appUri -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 20)
}

# Read back the callback and every requested permission. Consent is a separate admin action.
$verified = Invoke-MgGraphRequest -Method GET -Uri ($appUri + $select)
if ($verified.appId -ne $clientId -or $callback -cnotin @($verified.web.redirectUris)) {
    throw 'Application or Web callback verification failed.'
}
foreach ($need in $wanted) {
    $row = $verified.requiredResourceAccess | Where-Object { $_.resourceAppId -eq $need.resource }
    if (!($row.resourceAccess | Where-Object { $_.id -eq $need.id -and $_.type -eq $need.type })) {
        throw "Permission verification failed: $($need.name)."
    }
}
[pscustomobject]@{
    TenantId=$tenantId; ClientId=$verified.appId; Application=$verified.displayName
    WebCallback=$callback; ConfigurationVerified=$true; ApplicationUpdated=$changed
    Permissions=($wanted | ForEach-Object { "$($_.type):$($_.name)" }) -join '; '
    HasUnexpiredClientSecret=[bool]@($verified.passwordCredentials | Where-Object { [datetimeoffset]$_.endDateTime -gt [datetimeoffset]::UtcNow }).Count
    Consent='To be completed by the tenant administrator'
} | Format-List
```

## Return and next owner

Return each block's final Format-List summary and a separate confirmation that admin consent was granted. ConfigurationVerified confirms callback and permission declarations, not consent or effective runtime access. If HasUnexpiredClientSecret is false, the app administrator must arrange a valid credential; an existing secret's value cannot be retrieved from the app registration.

The SPMove deployment owner then binds DESTINATION_DELEGATED_CLIENT_ID to `89043e56-b073-4bda-9271-fe65fa5c485b` and supplies its valid credential through the existing secure Key Vault mechanism as DESTINATION_DELEGATED_CLIENT_SECRET. The existing source credential can be reused. Credential values must use the secure handoff channel, not the returned summary. Callback and permission setup can complete before credential delivery.

After both administrators confirm configuration and consent, the deployment owner incorporates the settings in repeatable deployment inputs, publishes the prepared backend/frontend and verifies both delegated logins, ownership checks, grant setup and runtime access. Task 1.3 remains open until those live checks pass. No tenant changes were executed in preparing this handoff.

References checked on 2026-12-11: [update an application](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0), [required API access](https://learn.microsoft.com/en-us/graph/api/resources/requiredresourceaccess?view=graph-rest-1.0), [Web redirect URI configuration](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url). Azure MCP best-practices tools were unavailable; official Microsoft guidance was used.
