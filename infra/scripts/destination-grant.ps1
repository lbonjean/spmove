function Set-DestinationGrant {
    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseShouldProcessForStateChangingFunctions', '', Justification='Internal step of explicitly selected PostDeploy phase.')]
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$InstancePath,
        [Parameter(Mandatory)][guid]$SourceTenantId,
        [Parameter(Mandatory)][guid]$DestinationTenantId,
        [Parameter(Mandatory)][hashtable]$Site
    )
    $ErrorActionPreference = 'Stop'
    $deployment = Get-Content -Raw -LiteralPath (Join-Path $InstancePath 'deployment.json') | ConvertFrom-Json
    if ($deployment.destinationTenantId -ne "$DestinationTenantId" -or $deployment.sourceTenantId -ne "$SourceTenantId" -or
        $deployment.instance -ne (Split-Path -Leaf $InstancePath)) { throw 'Deployment handoff belongs to another instance or tenant pair.' }
    $principalId = [guid]$deployment.workerPrincipalId
    $clientId = [guid]$deployment.workerClientId
    $worker = Invoke-MgGraphRequest -Method GET -Uri "$graph/servicePrincipals/$principalId"
    if ($worker.servicePrincipalType -ne 'ManagedIdentity' -or $worker.appId -ne "$clientId") { throw 'Unexpected deployed worker identity.' }

    $assignmentUri = "$graph/servicePrincipals/$principalId/appRoleAssignments"
    $assignments = @(Get-GraphCollection -Uri $assignmentUri)
    $apis = foreach ($resourceAppId in '00000003-0000-0000-c000-000000000000','00000003-0000-0ff1-ce00-000000000000') {
        $api = Invoke-MgGraphRequest -Method GET -Uri "$graph/servicePrincipals(appId='$resourceAppId')?`$select=id,appRoles"
        $role = @($api.appRoles | Where-Object { $_.value -eq 'Sites.Selected' -and $_.isEnabled -and 'Application' -in $_.allowedMemberTypes })
        if ($role.Count -ne 1) { throw "Cannot resolve Sites.Selected for $resourceAppId." }
        [pscustomobject]@{resourceId=$api.id; roleId=$role[0].id}
    }
    foreach ($assignment in $assignments) {
        if (!($apis | Where-Object { $_.resourceId -eq $assignment.resourceId -and $_.roleId -eq $assignment.appRoleId })) {
            throw 'Unexpected worker application role. Review the identity before continuing.'
        }
    }
    foreach ($api in $apis) {
        if (!($assignments | Where-Object { $_.resourceId -eq $api.resourceId -and $_.appRoleId -eq $api.roleId })) {
            $body = @{principalId="$principalId"; resourceId=$api.resourceId; appRoleId=$api.roleId}
            $null = Invoke-MgGraphRequest -Method POST -Uri "$graph/servicePrincipals/$($api.resourceId)/appRoleAssignedTo" -Body ($body | ConvertTo-Json) -ContentType 'application/json'
        }
    }
    $permissionUri = "$graph/sites/$($Site.id)/permissions"
    function Get-WorkerGrant {
        Get-GraphCollection -Uri $permissionUri | Where-Object {
            $identities = @($_.grantedToIdentitiesV2) + @($_.grantedToIdentities)
            "$clientId" -in $identities.application.id
        }
    }
    $grants = @(Get-WorkerGrant)
    if (!$grants.Count) {
        $body = @{roles=@('fullcontrol'); grantedToIdentities=@(@{application=@{id="$clientId";displayName=$worker.displayName}})}
        $null = Invoke-MgGraphRequest -Method POST -Uri $permissionUri -Body ($body | ConvertTo-Json -Depth 5) -ContentType 'application/json'
    }
    elseif ($grants.Count -eq 1 -and 'fullcontrol' -notin $grants[0].roles) {
        $identities = @($grants[0].grantedToIdentitiesV2) + @($grants[0].grantedToIdentities)
        if ($identities.application.id | Where-Object { $_ -and $_ -ne "$clientId" }) { throw 'Existing permission is shared with another application.' }
        $body = @{roles=@('fullcontrol')}
        $null = Invoke-MgGraphRequest -Method PATCH -Uri "$permissionUri/$($grants[0].id)" -Body ($body | ConvertTo-Json) -ContentType 'application/json'
    }
    $grants = @(Get-WorkerGrant)
    if ($grants.Count -ne 1 -or 'fullcontrol' -notin $grants[0].roles) { throw 'Destination site fullcontrol grant not confirmed.' }
    $effective = @(Get-GraphCollection -Uri $assignmentUri)
    foreach ($api in $apis) {
        if (!($effective | Where-Object { $_.resourceId -eq $api.resourceId -and $_.appRoleId -eq $api.roleId })) { throw 'Selected role assignment not confirmed. Rerun after Graph propagation.' }
    }
    [pscustomobject]@{destinationSiteId=$Site.id; principalId=$principalId; siteRole='fullcontrol'; selectedApis=@('Graph','SharePoint')}
}
