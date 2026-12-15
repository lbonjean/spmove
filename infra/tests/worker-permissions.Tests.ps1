Describe 'Destination Worker administrator handoff' {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
        . "$PSScriptRoot/../scripts/deployment-handoff.ps1"
        $deployment = New-TestDeployment
        Write-WorkerPermissionHandoff -Deployment $deployment -InstancePath $TestDrive
        $entry = Join-Path $TestDrive 'Grant-WorkerPermissions.ps1'
        function Get-MgContext { @{TenantId=$state.tenant} }
        function Invoke-MgGraphRequest { param($Method,$Uri)
            if ($Method -ne 'GET' -or $Uri -notlike '*/organization?*') { throw 'Unexpected call' }
            @{value=@(@{id=$deployment.destinationTenantId})}
        }
        function Get-MgServicePrincipal {
            param($ServicePrincipalId,$Filter,$Property)
            if ($ServicePrincipalId) {
                return @{Id=$deployment.workerPrincipalId;AppId=$state.client;ServicePrincipalType=$state.kind}
            }
            $id = ($Filter -split "'")[1]
            if ($id -notin @('00000003-0000-0000-c000-000000000000','00000003-0000-0ff1-ce00-000000000000')) {
                throw 'Unexpected API'
            }
            $enabled = !$state.missing -or $id -notmatch '0ff1'
            @{ Id="resource-$id";AppId=$id;AppRoles=@(
                @{Id="role-$id";Value='Sites.Selected';AllowedMemberTypes=@('Application');IsEnabled=$enabled}
                @{Id='wrong';Value='Sites.Selected';AllowedMemberTypes=@('User');IsEnabled=$true}
            )}
        }
        function Get-MgServicePrincipalAppRoleAssignment {
            param($ServicePrincipalId,[switch]$All)
            if (!$All -or $ServicePrincipalId -ne $deployment.workerPrincipalId) { throw 'Unexpected lookup' }
            $state.assignments
        }
        function New-MgServicePrincipalAppRoleAssignedTo {
            param($ServicePrincipalId,$BodyParameter)
            if ($BodyParameter.principalId -ne $deployment.workerPrincipalId -or
                $ServicePrincipalId -ne $BodyParameter.resourceId -or
                $BodyParameter.appRoleId -ne ($ServicePrincipalId -replace '^resource-', 'role-')) { throw 'Unexpected grant' }
            $state.assignments += $BodyParameter
            $BodyParameter
        }
    }
    BeforeEach {
        $state = @{tenant=$deployment.destinationTenantId;client=$deployment.workerClientId;kind='ManagedIdentity';assignments=@()}
    }
    It 'assigns both application roles only once and can complete a partial grant' {
        $state.tenant = $null
        @(& $entry).Status | Should -Be @('Assigned','Assigned')
        @(& $entry).Status | Should -Be @('Already assigned','Already assigned')
        $state.assignments = @($state.assignments[0])
        @(& $entry).Status | Should -Be @('Already assigned','Assigned')
        $state.assignments.Count | Should -Be 2
    }
    It 'fails before either assignment for incorrect <key>' -ForEach @(
        @{key='tenant'; value='wrong'}
        @{key='client'; value='wrong'}
        @{key='kind'; value='Application'}
        @{key='missing'; value=$true}
    ) {
        $state[$key] = $value
        { & $entry } | Should -Throw
        $state.assignments.Count | Should -Be 0
    }
}
