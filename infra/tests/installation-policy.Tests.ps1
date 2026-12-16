Describe 'Private installation defaults' {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
        $scripts = New-Item -ItemType Directory -Path "$TestDrive/infra/scripts"
        $instancePath = New-Item -ItemType Directory -Path "$TestDrive/infra/instances/test"
        Copy-Item "$PSScriptRoot/../scripts/register-operator.ps1","$PSScriptRoot/../scripts/deployment-handoff.ps1" -Destination $scripts
        $entry = Join-Path $scripts 'register-operator.ps1'
        $deployment = New-TestDeployment
        $deploymentPath = Join-Path $instancePath 'deployment.json'
        @{
            instance='test'; sourceTenantId=$deployment.sourceTenantId; destinationTenantId=$deployment.destinationTenantId
            destinationDelegatedClientId=$deployment.destinationDelegatedClientId
            destinationDelegatedApplicationObjectId='00000000-0000-0000-0000-000000000022'
            sourceSiteId='src.sharepoint.com,site,web'
        } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $instancePath 'predeploy.json')

        # Fail on any user lookup, Graph activity or invitation call.
        function az {
            $global:LASTEXITCODE = 0
            $command = $args -join ' '
            if ($command -like 'account show *') { return ($fixture.context | ConvertTo-Json) }
            if ($command -like 'staticwebapp show *') { return $fixture.hostName }
            if ($command -like 'storage container-rm list *') {
                if ($fixture.metadata) { return '["jobs","spmove-ui"]' }
                return '["jobs"]'
            }
            if ($command -notlike 'rest --method *' -or $command -notlike '*/stspmovefixture/blobServices/default/containers/spmove-ui?*') {
                throw 'Unexpected command or resource.'
            }
            if ($args[2] -eq 'get') {
                $metadata = if ($fixture.badReadback -and $fixture.writes) { @{policy='{}'} } else { $fixture.metadata }
                return (@{etag='original';properties=@{publicAccess='None';metadata=$metadata}} | ConvertTo-Json -Depth 10)
            }
            if ($args[2] -notin 'put','patch') { throw 'Unexpected method.' }
            $fixture.method = $args[2]
            $fixture.condition = $args[[array]::IndexOf($args, '--headers') + 1]
            $body = $args[[array]::IndexOf($args, '--body') + 1] | ConvertFrom-Json -AsHashtable
            if ($body.properties.publicAccess -ne 'None') { throw 'Expected private access.' }
            $fixture.writes++
            $fixture.metadata = $body.properties.metadata
        }
    }

    BeforeEach {
        $deployment | ConvertTo-Json | Set-Content -LiteralPath $deploymentPath
        $fixture = @{
            context=@{id=$deployment.subscriptionId;tenantId=$deployment.destinationTenantId}
            hostName=$deployment.siteHostname;metadata=$null;writes=0
        }
        $fresh = @{Instance='test';SourceSiteUrl='https://src.sharepoint.com/sites/original';DestinationSiteUrl='https://dst.sharepoint.com/sites/new'}
        $author = [guid]::NewGuid().ToString()
        $owner = [guid]::NewGuid().ToString()
        $old = @{
            origin="https://$($deployment.siteHostname)";source=$fresh.SourceSiteUrl;destination=$fresh.DestinationSiteUrl
            authorMapJob=$author
            operators=@{
                old=@{id=$owner;tenant=$deployment.destinationTenantId;upn='old@example.test'}
                newer=@{id=$owner;tenant=$deployment.destinationTenantId;upn='renamed@example.test'}
            }
        }
    }

    It 'keeps selection unavailable during legacy preparation while allowing installation and pause' {
        ($deployment + @{keepLegacyDestinationReference=$true}) | ConvertTo-Json | Set-Content -LiteralPath $deploymentPath
        foreach ($mode in 'Preview','Direct','Profiles') {
            { & $entry @fresh -Selection $mode } | Should -Throw '*federated settings*'
        }
        $fixture.writes | Should -Be 0
        (& $entry @fresh).Selection | Should -Be 'off'
        (& $entry -Instance test -Selection Paused).Selection | Should -Be 'paused'
    }

    It 'creates a private policy without any user and verifies a repeat run without writes' {
        $result = & $entry @fresh
        $result.ConfigurationVerified | Should -BeTrue
        $result.HistoricalOwnerCount | Should -Be 0
        $result.HasAuthorMap | Should -BeFalse
        $fixture.method | Should -Be 'put'
        $fixture.condition | Should -BeExactly 'If-None-Match=*'
        $policy = $fixture.metadata.policy | ConvertFrom-Json -AsHashtable
        $policy.instance | Should -BeExactly 'test'
        $policy.tenant | Should -Be $deployment.destinationTenantId
        $policy.origin | Should -BeExactly $old.origin
        $policy.source | Should -BeExactly $fresh.SourceSiteUrl
        $policy.destination | Should -BeExactly $fresh.DestinationSiteUrl
        $policy.Contains('operators') | Should -BeFalse
        $policy.legacyOwners.Count | Should -Be 0
        (& $entry -Instance test).PolicyUpdated | Should -BeFalse
        $fixture.writes | Should -Be 1
    }

    It 'archives verified owner provenance once while preserving both boundaries and the author mapping' {
        $fixture.metadata = @{policy=($old | ConvertTo-Json -Compress -Depth 6); unrelated='preserved'}
        $result = & $entry -Instance test
        $result.HistoricalOwnerCount | Should -Be 1
        $result.HasAuthorMap | Should -BeTrue
        $fixture.method | Should -Be 'patch'
        $fixture.condition | Should -BeExactly 'If-Match=original'
        $fixture.metadata.unrelated | Should -BeExactly 'preserved'
        $fixture.metadata.policy | Should -Not -Match 'operators|@example|upn'
        $policy = $fixture.metadata.policy | ConvertFrom-Json -AsHashtable
        $policy.legacyOwners[0].id | Should -BeExactly $owner
        $policy.legacyOwners[0].tenant | Should -BeExactly $deployment.destinationTenantId
        foreach ($key in 'origin','source','destination','authorMapJob') { $policy[$key] | Should -BeExactly $old[$key] }
        (& $entry @fresh).PolicyUpdated | Should -BeFalse
        $fixture.writes | Should -Be 1
    }

    It 'refuses a different tenant or resource without replacing the private policy' {
        { & $entry @fresh -StorageAccount other } | Should -Throw '*differs*'
        { & $entry @fresh -StaticSite other } | Should -Throw '*differs*'
        $fixture.hostName = 'other.azurestaticapps.net'
        { & $entry @fresh } | Should -Throw '*hostname*'
        $fixture.context.tenantId = [guid]::NewGuid().ToString()
        { & $entry @fresh } | Should -Throw '*tenant*'
        $fixture.writes | Should -Be 0
    }

    It 'rejects untrusted or incomplete installation defaults' {
        { & $entry -Instance test } | Should -Throw '*both direct*'
        $fresh.SourceSiteUrl = 'https://other.sharepoint.com/sites/site'
        { & $entry @fresh } | Should -Throw '*tenant boundaries*'
        $fresh.SourceSiteUrl = $old.source
        foreach ($url in 'http://site.sharepoint.com/','https://site.sharepoint.com.example.test/',
                         'https://user@site.sharepoint.com/','https://site.sharepoint.com/?param=value') {
            $fresh.DestinationSiteUrl = $url
            { & $entry @fresh } | Should -Throw '*direct HTTPS*'
        }
        $fixture.writes | Should -Be 0
    }

    It 'preserves existing site and author choices and rejects invalid historical provenance' {
        $fixture.metadata = @{policy=($old | ConvertTo-Json -Compress -Depth 6)}
        { & $entry -Instance test -DestinationSiteUrl 'https://dst.sharepoint.com/sites/other' } | Should -Throw '*defaults differ*'
        { & $entry -Instance test -AuthorMapJob ([guid]::NewGuid()) } | Should -Throw '*mapping differs*'
        foreach ($invalid in $null, @(), @($deployment.destinationTenantId), [guid]::NewGuid().ToString()) {
            $old.operators.old.tenant = $invalid
            $fixture.metadata.policy = $old | ConvertTo-Json -Compress -Depth 6
            { & $entry -Instance test } | Should -Throw '*historical owner*'
        }
        $old.origin = 'https://wrong.example.test'
        $fixture.metadata.policy = $old | ConvertTo-Json -Compress -Depth 6
        { & $entry -Instance test } | Should -Throw '*another installation*'
        $fixture.writes | Should -Be 0
    }

    It 'requires private policy readback after writing' {
        $fixture.badReadback = $true
        { & $entry @fresh -AuthorMapJob $author } | Should -Throw '*readback*'
    }

    It 'keeps selection hidden on a new installation and preserves the exact rollout state across upgrades' {
        (& $entry @fresh).Selection | Should -BeExactly 'off'
        ($fixture.metadata.policy | ConvertFrom-Json -AsHashtable).Contains('selection') | Should -BeFalse
        foreach ($mode in 'Preview','Direct','Profiles','Paused') {
            $result = & $entry -Instance test -Selection $mode
            $result.Selection | Should -BeExactly $mode.ToLowerInvariant()
            $result.PolicyUpdated | Should -BeTrue
            $fixture.condition | Should -BeExactly 'If-Match=original'
            ($fixture.metadata.policy | ConvertFrom-Json).selection | Should -BeExactly $result.Selection
            (& $entry -Instance test).PolicyUpdated | Should -BeFalse
        }
        (& $entry -Instance test -Selection Off).Selection | Should -BeExactly 'off'
        ($fixture.metadata.policy | ConvertFrom-Json -AsHashtable).Contains('selection') | Should -BeFalse
        $fixture.writes | Should -Be 6
    }

    It 'keeps a pause across owner migration and refuses unknown settings before any write' {
        $old.selection = 'paused'
        $fixture.metadata = @{policy=($old | ConvertTo-Json -Compress -Depth 6)}
        $result = & $entry -Instance test
        $result.Selection | Should -BeExactly 'paused'
        $result.HistoricalOwnerCount | Should -Be 1
        $result.HasAuthorMap | Should -BeTrue
        foreach ($invalid in 'unknown', 'Profiles', $null, @('direct')) {
            $old.selection = $invalid
            $fixture.metadata.policy = $old | ConvertTo-Json -Compress -Depth 6
            { & $entry -Instance test } | Should -Throw '*selection policy*'
        }
        $fixture.writes | Should -Be 1
    }
}
