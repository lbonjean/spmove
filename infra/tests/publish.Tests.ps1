Describe 'Instance-bound publishing' {
    BeforeAll {
        $root = Join-Path $TestDrive 'publish'
        $scriptPath = Join-Path $root 'infra/scripts/publish.ps1'
        foreach ($directory in 'infra/scripts','infra/instances/test','api-ui','frontend/dist') {
            $null = New-Item -ItemType Directory -Path (Join-Path $root $directory)
        }
        Copy-Item -LiteralPath "$PSScriptRoot/../scripts/publish.ps1" -Destination $scriptPath
        foreach ($name in 'api-ui/test.py','api-ui/requirements.txt','api-ui/host.json','frontend/dist/staticwebapp.config.json') {
            $null = New-Item -ItemType File -Path (Join-Path $root $name)
        }
        $instance = @{
            instance='test'; resourceGroup='example-rg'; destinationTenantId=[guid]::NewGuid().ToString()
            subscriptionId=[guid]::NewGuid().ToString(); siteHostname='example.invalid'
        }
        $instance | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'infra/instances/test/deployment.json')
        $params = @{FunctionName='func-example'; ResourceGroup='example-rg'; Instance='test'}

        function az {
            $command = $args -join ' '
            if ($command -like 'account show --only-show-errors*') { return $fixture.active | ConvertTo-Json }
            if ($command -notlike "*--subscription $($instance.subscriptionId)*") { throw 'Unexpected subscription' }
            if ($command -like 'account show *') { return $fixture.target | ConvertTo-Json }
            $fixture.lookups++
            switch -Wildcard ($command) {
                'functionapp show *' { return $fixture.worker }
                'staticwebapp list *' { return '[{"name":"test","defaultHostname":"example.invalid"}]' }
                'staticwebapp secrets list *' { return [guid]::NewGuid().ToString() }
                default { throw 'Unexpected Azure command' }
            }
        }
        function func { $fixture.published = $args -join ' ' }
        function uv { if ($args[0] -ne 'pip') { throw 'Unexpected dependency command' } }
        function npm { if ($args[0] -notin 'ci','run') { throw 'Unexpected frontend command' } }
        function swa {
            if (!$env:SWA_CLI_DEPLOYMENT_TOKEN) { throw 'Missing publication credential' }
            $fixture.published = $args -join ' '
        }
    }

    BeforeEach {
        $LASTEXITCODE = 0
        $fixture = @{
            active=@{id=[guid]::NewGuid().ToString(); tenantId=$instance.destinationTenantId; user=@{type='user';name='operator'}}
            target=@{id=$instance.subscriptionId; tenantId=$instance.destinationTenantId; user=@{type='user';name='operator'}}
            worker="/subscriptions/$($instance.subscriptionId)/resourceGroups/example-rg/providers/Microsoft.Web/sites/func-example"
            published=''; lookups=0
        }
    }

    It 'keeps the existing default check and rejects an unrelated subscription' {
        { & $scriptPath @params } | Should -Throw '*publication subscription*'
        { & $scriptPath @params -SubscriptionId $fixture.active.id } | Should -Throw '*publication subscription*'
        $fixture.lookups | Should -Be 0
    }

    It 'rejects a tenant or account change even with an explicit subscription' {
        $fixture.target.user.name='other'
        { & $scriptPath @params -SubscriptionId $instance.subscriptionId } | Should -Throw '*publication account*'
        $fixture.target.user.name='operator'
        $fixture.target.tenantId=[guid]::NewGuid().ToString()
        { & $scriptPath @params -SubscriptionId $instance.subscriptionId } | Should -Throw '*publication account*'
        $fixture.active.tenantId=$fixture.target.tenantId
        { & $scriptPath @params -SubscriptionId $instance.subscriptionId } | Should -Throw '*publication context*'
        $fixture.lookups | Should -Be 0
    }

    It 'requires the exact resource ID before invoking Core Tools' {
        $fixture.worker+='/slots/other'
        { & $scriptPath @params -SubscriptionId $instance.subscriptionId } | Should -Throw '*Function lookup failed*'
        $fixture.published | Should -Be ''
    }

    It 'pins the verified subscription in worker lookup and publication' {
        & $scriptPath @params -SubscriptionId $instance.subscriptionId
        $fixture.published | Should -Be "azure functionapp publish func-example --subscription $($instance.subscriptionId) --python --no-build"
        $fixture.lookups | Should -Be 1
        $fixture.active.id=$instance.subscriptionId
        & $scriptPath @params
        $fixture.lookups | Should -Be 2
    }

    It 'pins both frontend lookups and clears the temporary credential' {
        $prior = $env:SWA_CLI_DEPLOYMENT_TOKEN
        try {
            & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId
            $fixture.published | Should -Be 'deploy ./dist --env production --no-use-keychain'
            $fixture.lookups | Should -Be 2
            $env:SWA_CLI_DEPLOYMENT_TOKEN | Should -BeNullOrEmpty
        } finally { $env:SWA_CLI_DEPLOYMENT_TOKEN = $prior }
    }
}
