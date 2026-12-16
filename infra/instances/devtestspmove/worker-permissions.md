# Destination Worker permissions for devtestspmove

To the destination tenant administrator

Grant the Worker managed identity the **Sites.Selected** application permission on both Microsoft Graph and Office 365 SharePoint Online. Existing assignments are skipped. This grants no access to any specific site by itself.

| Verify before running | Expected value |
| --- | --- |
| Tenant ID | `4d47c882-a02f-47b6-9335-89ea4dd168e8` |
| Managed identity | `id-spmove-bw2sh6xkibqgm` |
| Object ID | `e918fb48-1600-4c78-9b8c-5062c8d9b14c` |
| Client ID | `baf970ad-9a6c-4af1-9245-5aee6a52cbc3` |

Use PowerShell 7 with Microsoft.Graph.Authentication and Microsoft.Graph.Applications. Sign in first using your approved Microsoft Graph command in the destination tenant. Use an account authorized to assign Microsoft Graph application roles with [Application.Read.All and AppRoleAssignment.ReadWrite.All](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto?view=graph-rest-1.0). A session without a tenant ID also needs organization read access for tenant verification.

Review the script below. From the directory containing the accompanying file run this command once.

```powershell
./Grant-WorkerPermissions.ps1
```

Expect one **Assigned** or **Already assigned** row per API. If only one assignment succeeded, verify both in Entra under **Enterprise applications → Managed identities → Permissions** before retrying. No sign-in, PIM activation, Azure role change or site grant is performed by this script.

The operator separately approves [site access](https://learn.microsoft.com/en-us/graph/permissions-selected-overview) in SPMove. Each approved destination site requires `fullcontrol` for the Worker client ID. This is separate from application permissions and the website identity.

## Standalone copy

If you received only this document, run the following block instead of the file.

```powershell
#requires -Version 7.0
# Run only after reviewing the destination Worker and both Sites.Selected assignments.
& {
    $ErrorActionPreference = 'Stop'
    $tenant = '4d47c882-a02f-47b6-9335-89ea4dd168e8'
    $principal = 'e918fb48-1600-4c78-9b8c-5062c8d9b14c'
    $client = 'baf970ad-9a6c-4af1-9245-5aee6a52cbc3'
    $context = Get-MgContext
    if (!$context) { throw 'Sign in to Microsoft Graph in the destination tenant first.' }
    $actual = $context.TenantId
    if (!$actual) {
        $org = @((Invoke-MgGraphRequest -Method GET -Uri 'https://graph.microsoft.com/v1.0/organization?$select=id').value)
        if ($org.Count -ne 1) { throw 'Cannot verify the Graph tenant.' }
        $actual = $org[0].id
    }
    if ($actual -ne $tenant) { throw "Expected destination tenant $tenant." }
    $worker = Get-MgServicePrincipal -ServicePrincipalId $principal -Property Id,AppId,ServicePrincipalType
    if ($worker.Id -ne $principal -or $worker.AppId -ne $client -or $worker.ServicePrincipalType -ne 'ManagedIdentity') {
        throw 'Unexpected Worker identity. Check the deployment handoff.'
    }
    $apis = [ordered]@{
        'Microsoft Graph' = '00000003-0000-0000-c000-000000000000'
        'Office 365 SharePoint Online' = '00000003-0000-0ff1-ce00-000000000000'
    }
    # Resolve both roles in this tenant before making the first assignment.
    $plan = foreach ($name in $apis.Keys) {
        $api = @(Get-MgServicePrincipal -Filter "appId eq '$($apis[$name])'" -Property Id,AppId,AppRoles)
        if ($api.Count -ne 1 -or $api[0].AppId -ne $apis[$name]) { throw "Cannot verify $name." }
        $role = @($api[0].AppRoles | Where-Object {
            $_.Value -eq 'Sites.Selected' -and $_.IsEnabled -and 'Application' -in $_.AllowedMemberTypes
        })
        if ($role.Count -ne 1 -or !$role[0].Id) { throw "Cannot resolve Sites.Selected for $name." }
        [pscustomobject]@{ API=$name; ResourceId=$api[0].Id; RoleId=$role[0].Id }
    }
    $existing = @(Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $principal -All)
    foreach ($item in $plan) {
        $status = 'Already assigned'
        if (!($existing | Where-Object { $_.ResourceId -eq $item.ResourceId -and $_.AppRoleId -eq $item.RoleId })) {
            $body = @{ principalId=$principal; resourceId=$item.ResourceId; appRoleId=$item.RoleId }
            $result = New-MgServicePrincipalAppRoleAssignedTo -ServicePrincipalId $item.ResourceId -BodyParameter $body
            if ($result.PrincipalId -ne $principal -or $result.ResourceId -ne $item.ResourceId -or $result.AppRoleId -ne $item.RoleId) {
                throw "Could not confirm $($item.API). Check the assignment before retrying."
            }
            $status = 'Assigned'
        }
        [pscustomobject]@{ API=$item.API; Permission='Sites.Selected'; Status=$status }
    }
}
```
