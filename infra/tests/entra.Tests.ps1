Describe 'Source PreDeploy' {
    BeforeAll {
        Import-Module Microsoft.Graph.Authentication
        $scripts = New-Item -ItemType Directory -Path "$TestDrive/infra/scripts"
        $scriptPath = Join-Path $scripts 'entra.ps1'
        Copy-Item -LiteralPath "$PSScriptRoot/../scripts/entra.ps1" -Destination $scriptPath
        $parameters = @{
            Phase='PreDeploy'; Instance='test'; SourceTenantId=[guid]::NewGuid()
            DestinationTenantId=[guid]::NewGuid(); SourceSiteUrl='https://example.sharepoint.com/sites/trial'
        }
    }

    It 'rejects a different tenant before any Graph request' {
        Mock Get-MgContext { @{TenantId='other'; AuthType='Delegated'} }
        Mock Invoke-MgGraphRequest { throw 'Unexpected request' }
        { & $scriptPath @parameters } | Should -Throw '*explicit source tenant*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    It 'rejects a supplied delegated token from a different organization before provisioning' {
        Mock Get-MgContext { @{AuthType='UserProvidedAccessToken'} }
        Mock Invoke-MgGraphRequest {
            switch -Wildcard ($Uri) {
                '*/organization[?]*' { return @{value=@(@{id='other'})} }
                default { throw 'Unexpected request' }
            }
        }
        { & $scriptPath @parameters } | Should -Throw '*explicit source tenant*'
        Should -Invoke Invoke-MgGraphRequest -Times 1 -Exactly
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }

    It 'reuses the registration, consent and site grant across consecutive runs' {
        Mock Get-MgContext { @{TenantId="$($parameters.SourceTenantId)"; AuthType='Delegated'} }
        $state = @{assigned=$false; granted=$false}
        Mock Invoke-MgGraphRequest {
            switch -Wildcard ("$Method $Uri") {
                'GET */sites/example.sharepoint.com:*' { return @{id='host,site,web'; webUrl=$parameters.SourceSiteUrl} }
                'GET */servicePrincipals(appId=*' { return @{id='graph'; appRoles=@(@{id='selected';value='Sites.Selected';isEnabled=$true;allowedMemberTypes=@('Application')})} }
                'GET */applications/object[?]*' { return @{id='object';appId='reader';displayName='trial'} }
                'GET */applications(uniqueName=*' { return @{id='object';appId='reader';displayName='trial'} }
                'GET */servicePrincipals[?]*' { return @{value=@(@{id='principal'})} }
                'GET */appRoleAssignments' {
                    return @{value=@(if ($state.assigned) { @{resourceId='graph';appRoleId='selected'} })}
                }
                'POST */appRoleAssignedTo' { $state.assigned=$true; return }
                'GET */permissions' {
                    return @{value=@(if ($state.granted) { @{roles=@('read');grantedToIdentitiesV2=@(@{application=@{id='reader'}})} })}
                }
                'POST */permissions' { $state.granted=$true; return }
                default { throw "Unexpected Graph operation $Method $Uri" }
            }
        }
        $first = & $scriptPath @parameters
        $second = & $scriptPath @parameters
        ($second | ConvertTo-Json) | Should -BeExactly ($first | ConvertTo-Json)
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 2 -Exactly
    }
}

Describe 'Destination PostDeploy' {
    BeforeAll {
        Import-Module Microsoft.Graph.Authentication
        $instancePath = New-Item -ItemType Directory -Path "$TestDrive/infra/instances/test"
        $scripts = New-Item -ItemType Directory -Path "$TestDrive/infra/scripts"
        Copy-Item "$PSScriptRoot/../scripts/*.ps1" -Destination $scripts
        $entry = Join-Path $scripts 'entra.ps1'
        $params = @{
            Phase='PostDeploy'; Instance='test'; SourceTenantId=[guid]::NewGuid()
            DestinationTenantId=[guid]::NewGuid(); DestinationSiteUrl='https://target.sharepoint.com/sites/trial'
        }
        $principal = [guid]::NewGuid().ToString()
        $client = [guid]::NewGuid().ToString()
        @{instance='test';sourceTenantId=$params.SourceTenantId;destinationTenantId=$params.DestinationTenantId
          workerPrincipalId=$principal;workerClientId=$client} | ConvertTo-Json |
            Set-Content -LiteralPath (Join-Path $instancePath 'deployment.json')
    }
    It 'rejects a source context before any destination request' {
        Mock Get-MgContext { @{TenantId=$params.SourceTenantId} }
        Mock Invoke-MgGraphRequest { throw 'Unexpected request' }
        { & $entry @params } | Should -Throw '*destination tenant*'
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }
    It 'confirms both API roles and the site grant on a repeat run' {
        Mock Get-MgContext { @{TenantId=$params.DestinationTenantId} }
        Mock Invoke-MgGraphRequest {
            switch -Wildcard ("$Method $Uri") {
                'GET */sites/target.sharepoint.com:*' { return @{id='target';webUrl=$params.DestinationSiteUrl} }
                "GET */servicePrincipals/$principal" { return @{appId=$client;servicePrincipalType='ManagedIdentity'} }
                'GET */appRoleAssignments' { return @{value=@(@{resourceId='graph';appRoleId='role'},@{resourceId='spo';appRoleId='role'})} }
                'GET */servicePrincipals(appId=*' {
                    $api = if ($Uri -like '*0ff1-ce00*') { 'spo' } else { 'graph' }
                    return @{id=$api;appRoles=@(@{id='role';value='Sites.Selected';isEnabled=$true;allowedMemberTypes=@('Application')})}
                }
                'GET */permissions' { return @{value=@(@{roles=@('fullcontrol');grantedToIdentitiesV2=@(@{application=@{id=$client}})})} }
                default { throw "Unexpected Graph operation $Method $Uri" }
            }
        }
        $result = & $entry @params
        $result.selectedApis.Count | Should -Be 2
        Should -Invoke Invoke-MgGraphRequest -ParameterFilter { $Method -ne 'GET' } -Times 0 -Exactly
    }
}
