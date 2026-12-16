Describe 'Instance-bound publishing' {
    BeforeAll {
        . "$PSScriptRoot/handoff-fixture.ps1"
        $root = Join-Path $TestDrive 'publish'
        $scriptPath = Join-Path $root 'infra/scripts/publish.ps1'
        foreach ($directory in 'infra/scripts','infra/instances/test','api-ui','frontend/dist') {
            $null = New-Item -ItemType Directory -Path (Join-Path $root $directory)
        }
        Copy-Item -LiteralPath "$PSScriptRoot/../scripts/publish.ps1" -Destination $scriptPath
        Copy-Item -LiteralPath "$PSScriptRoot/../scripts/deployment-handoff.ps1" -Destination (Join-Path $root 'infra/scripts')
        foreach ($name in 'api-ui/test.py','api-ui/requirements.txt','api-ui/host.json') {
            $null = New-Item -ItemType File -Path (Join-Path $root $name)
        }
        Copy-Item -Recurse -LiteralPath "$PSScriptRoot/../../frontend/public" -Destination (Join-Path $root 'frontend')
        $instance = New-TestDeployment -ResourceGroup 'example-rg'
        $registrationPath = Join-Path $root 'infra/instances/test/predeploy.json'
        $deploymentPath = Join-Path $root 'infra/instances/test/deployment.json'
        $params = @{FunctionName=$instance.functionName; ResourceGroup='example-rg'; Instance='test'}

        function Assert-PublishEnvironment {
            param([switch]$Website)
            if ($env:SPMOVE_SOURCE_CLIENT_SECRET -or $env:SPMOVE_TEST_CLIENT_SECRET) { throw 'Application input exposed to publication tool' }
            if (!$Website -and $env:SWA_CLI_DEPLOYMENT_TOKEN) { throw 'Unexpected publication credential' }
        }

        function az {
            Assert-PublishEnvironment
            $command = $args -join ' '
            if ($command -like 'account show --only-show-errors*') { return $fixture.active | ConvertTo-Json }
            if ($command -notlike "*--subscription $($instance.subscriptionId)*") { throw 'Unexpected subscription' }
            if ($command -like 'account show *') { return $fixture.target | ConvertTo-Json }
            if ($command -like 'rest --method get */swa-spmove-fixture/linkedBackends?api-version=2025-03-01 *') {
                return $fixture.links | ConvertTo-Json -Depth 6
            }
            if ($command -like 'rest --method get */func-spmove-fixture/config/authsettingsV2?api-version=2025-03-01 *') {
                $fixture.backendChecks++
                return $fixture.backend | ConvertTo-Json -Depth 6
            }
            $fixture.lookups++
            switch -Wildcard ($command) {
                'functionapp show *' { return $fixture.worker }
                'staticwebapp list *' { return '[{"name":"swa-spmove-fixture","defaultHostname":"fixture.azurestaticapps.net"}]' }
                'staticwebapp secrets list *' { return [guid]::NewGuid().ToString() }
                default { throw 'Unexpected Azure command' }
            }
        }
        function func { Assert-PublishEnvironment; $fixture.published = $args -join ' ' }
        function uv { Assert-PublishEnvironment; if ($args[0] -ne 'pip') { throw 'Unexpected dependency command' } }
        function npm {
            Assert-PublishEnvironment
            if ($args[0] -eq 'ci' -and '--ignore-scripts' -notin $args) { throw 'Dependency install scripts enabled' }
            if ($args[0] -notin 'ci','run') { throw 'Unexpected frontend command' }
            if ($args[0] -eq 'run') {
                Copy-Item -Path './public/*' -Destination './dist' -Force
                if ($fixture.mutate) { & $fixture.mutate }
            }
        }
        function swa {
            Assert-PublishEnvironment -Website
            if (!$env:SWA_CLI_DEPLOYMENT_TOKEN) { throw 'Missing publication credential' }
            if ($fixture.failPublish) { throw 'Synthetic publication failure.' }
            $fixture.published = $args -join ' '
            $fixture.config = Get-Content -Raw -LiteralPath './dist/staticwebapp.config.json' | ConvertFrom-Json -AsHashtable
        }
    }

    BeforeEach {
        $LASTEXITCODE = 0
        $instance | ConvertTo-Json | Set-Content -LiteralPath $deploymentPath
        $registration = @{
            instance='test'; sourceTenantId=$instance.sourceTenantId; destinationTenantId=$instance.destinationTenantId
            destinationDelegatedClientId=$instance.destinationDelegatedClientId
            destinationDelegatedApplicationObjectId='00000000-0000-0000-0000-000000000022'
        }
        $registration | ConvertTo-Json | Set-Content -LiteralPath $registrationPath
        $fixture = @{
            active=@{id=[guid]::NewGuid().ToString(); tenantId=$instance.destinationTenantId; user=@{type='user';name='operator'}}
            target=@{id=$instance.subscriptionId; tenantId=$instance.destinationTenantId; user=@{type='user';name='operator'}}
            worker="/subscriptions/$($instance.subscriptionId)/resourceGroups/example-rg/providers/Microsoft.Web/sites/$($instance.functionName)"
            published=''; lookups=0; backendChecks=0; backend=New-TestLinkedBackend
        }
        $fixture.links = @{value=@(@{properties=@{backendResourceId=$fixture.worker}})}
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
        $fixture.published | Should -Be "azure functionapp publish $($instance.functionName) --subscription $($instance.subscriptionId) --python --no-build"
        $fixture.lookups | Should -Be 1
        $fixture.active.id=$instance.subscriptionId
        & $scriptPath @params
        $fixture.lookups | Should -Be 2
        $fixture.backendChecks | Should -Be 2
    }

    It 'allows a compatible Worker during preparation and waits for federated settings before frontend cutover' {
        ($instance + @{keepLegacyDestinationReference=$true}) | ConvertTo-Json | Set-Content -LiteralPath $deploymentPath
        { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*legacy Worker*'
        $fixture.lookups | Should -Be 0
        & $scriptPath @params -Component Worker -SubscriptionId $instance.subscriptionId
        $fixture.published | Should -Match 'azure functionapp publish'
    }

    It 'requires the production SWA to point at the same Function even if the linked provider still exists' {
        $link = $fixture.links.value[0]
        foreach ($links in @{value=@()}, @{value=@($link,$link)}, @{value=@($link);nextLink='more'},
                           @{value=@(@{properties=@{backendResourceId="$($fixture.worker)/slots/other"}})}) {
            $fixture.links = $links
            foreach ($component in 'Frontend','Worker') {
                { & $scriptPath @params -Component $component -SubscriptionId $instance.subscriptionId } | Should -Throw '*linked backend*'
            }
        }
        $fixture.lookups | Should -Be 0
        $fixture.published | Should -Be ''
        $link.properties.backendResourceId = $fixture.worker.ToUpperInvariant() + '/'
        $fixture.links = @{value=@($link)}
        & $scriptPath @params -Component Worker -SubscriptionId $instance.subscriptionId
        $fixture.published | Should -Match 'azure functionapp publish'
    }

    It 'blocks both components before publication when the linked backend policy is incomplete or unsafe' {
        $mutations = @(
            { $fixture.backend.platform.enabled = $false }
            { $fixture.backend.httpSettings.requireHttps = $false }
            { $fixture.backend.globalValidation.requireAuthentication = $false }
            { $fixture.backend.globalValidation.requireAuthentication = 'false' }
            { $fixture.backend.globalValidation.unauthenticatedClientAction = 'AllowAnonymous' }
            { $fixture.backend.globalValidation.unauthenticatedClientAction = 'RedirectToLoginPage' }
            { $fixture.backend.globalValidation.excludedPaths = @('/api/roles') }
            { $fixture.backend.identityProviders.azureStaticWebApps.enabled = $false }
            { $fixture.backend.identityProviders.azureStaticWebApps.registration.clientId = '' }
            { $fixture.backend.identityProviders.azureActiveDirectory.enabled = $true }
            { $fixture.backend.identityProviders.customOpenIdConnectProviders = @{another=@{enabled=$true}} }
        )
        foreach ($component in 'Frontend','Worker') {
            foreach ($mutate in $mutations) {
                $fixture.backend = New-TestLinkedBackend
                & $mutate
                { & $scriptPath @params -Component $component -SubscriptionId $instance.subscriptionId } | Should -Throw '*linked backend*'
            }
        }
        $fixture.backendChecks | Should -Be (2 * $mutations.Count)
        $fixture.lookups | Should -Be 0
        $fixture.published | Should -Be ''
    }

    It 'pins both frontend lookups and clears the temporary credential' {
        $prior = $env:SWA_CLI_DEPLOYMENT_TOKEN
        try {
            $env:SWA_CLI_DEPLOYMENT_TOKEN = $null
            & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId
            $fixture.published | Should -Be 'deploy ./dist --swa-config-location ./dist --env production --no-use-keychain'
            $fixture.lookups | Should -Be 2
            $env:SWA_CLI_DEPLOYMENT_TOKEN | Should -BeNullOrEmpty
        } finally { $env:SWA_CLI_DEPLOYMENT_TOKEN = $prior }
    }

    It 'isolates setup secrets for both components and restores them after failed publication' {
        $sourceBefore = $env:SPMOVE_SOURCE_CLIENT_SECRET
        $testBefore = $env:SPMOVE_TEST_CLIENT_SECRET
        $tokenBefore = $env:SWA_CLI_DEPLOYMENT_TOKEN
        try {
            $sourceValue = [guid]::NewGuid().ToString()
            $testValue = [guid]::NewGuid().ToString()
            $tokenValue = [guid]::NewGuid().ToString()
            $env:SPMOVE_SOURCE_CLIENT_SECRET = $sourceValue
            $env:SPMOVE_TEST_CLIENT_SECRET = $testValue
            $env:SWA_CLI_DEPLOYMENT_TOKEN = $tokenValue
            foreach ($target in 'Worker', 'Frontend') {
                & $scriptPath @params -Component $target -SubscriptionId $instance.subscriptionId
                $env:SPMOVE_SOURCE_CLIENT_SECRET -ceq $sourceValue | Should -BeTrue
                $env:SPMOVE_TEST_CLIENT_SECRET -ceq $testValue | Should -BeTrue
                $env:SWA_CLI_DEPLOYMENT_TOKEN -ceq $tokenValue | Should -BeTrue
            }
            $fixture.failPublish = $true
            { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*Synthetic publication failure*'
            $env:SPMOVE_SOURCE_CLIENT_SECRET -ceq $sourceValue | Should -BeTrue
            $env:SPMOVE_TEST_CLIENT_SECRET -ceq $testValue | Should -BeTrue
            $env:SWA_CLI_DEPLOYMENT_TOKEN -ceq $tokenValue | Should -BeTrue
        } finally {
            $env:SPMOVE_SOURCE_CLIENT_SECRET = $sourceBefore
            $env:SPMOVE_TEST_CLIENT_SECRET = $testBefore
            $env:SWA_CLI_DEPLOYMENT_TOKEN = $tokenBefore
        }
    }

    It 'hides any prior publication token during builds and restores it on success and failure' {
        $prior = $env:SWA_CLI_DEPLOYMENT_TOKEN
        try {
            $synthetic = [guid]::NewGuid().ToString()
            $env:SWA_CLI_DEPLOYMENT_TOKEN = $synthetic
            & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId
            $env:SWA_CLI_DEPLOYMENT_TOKEN | Should -BeExactly $synthetic
            $fixture.failPublish = $true
            { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*Synthetic publication failure*'
            $env:SWA_CLI_DEPLOYMENT_TOKEN | Should -BeExactly $synthetic
        } finally { $env:SWA_CLI_DEPLOYMENT_TOKEN = $prior }
    }

    It 'rejects build changes to access rules, callback headers or either relay asset before requesting a token' {
        $mutations = @(
            { (Get-Content -Raw dist/staticwebapp.config.json).Replace('spmoveadministrator','spmoveoperator') | Set-Content dist/staticwebapp.config.json }
            { (Get-Content -Raw dist/staticwebapp.config.json).Replace('no-store','public') | Set-Content dist/staticwebapp.config.json }
            { Add-Content -LiteralPath 'dist/auth-callback.html' -Value 'unexpected' }
            { Add-Content -LiteralPath 'dist/auth-callback.js' -Value 'unexpected' }
        )
        foreach ($mutate in $mutations) {
            $fixture.mutate = $mutate
            { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*changed during the build*'
        }
        $fixture.published | Should -Be ''
        $fixture.lookups | Should -Be $mutations.Count
    }

    It 'publishes a tenant-bound provider, only the reserved role callback and ordered API rules' {
        & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId
        $config = $fixture.config
        $provider = $config.auth.identityProviders.azureActiveDirectory
        $provider.registration.openIdIssuer | Should -BeExactly "https://login.microsoftonline.com/$($instance.destinationTenantId)/v2.0"
        $provider.registration.clientIdSettingName | Should -BeExactly 'DESTINATION_DELEGATED_CLIENT_ID'
        $provider.registration.clientSecretSettingName | Should -BeExactly 'OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID'
        $provider.login.loginParameters[0] | Should -BeExactly 'prompt=select_account'
        $config.auth.rolesSource | Should -BeExactly '/api/roles'
        $rules = @($config.routes | Where-Object { $_.route.StartsWith('/api/') })
        $rules.Count | Should -Be 4
        $rules[0].route | Should -BeExactly '/api/operator/all-jobs'
        $rules[0].methods -join ',' | Should -BeExactly 'GET'
        $rules[0].allowedRoles -join ',' | Should -BeExactly 'spmoveadministrator'
        $rules[1].route | Should -BeExactly '/api/operator/all-jobs'
        $rules[1].statusCode | Should -Be 404
        $rules[2].route | Should -BeExactly '/api/operator/*'
        $rules[2].allowedRoles -join ',' | Should -BeExactly 'spmoveoperator'
        $rules[2].methods -join ',' | Should -BeExactly 'GET,POST'
        $rules[3].route | Should -BeExactly '/api/*'
        $rules[3].statusCode | Should -Be 404
        (Get-Content -Raw -LiteralPath (Join-Path $root 'frontend/public/staticwebapp.config.json')) | Should -Match '__DESTINATION_TENANT_ID__'
    }

    It 'keeps the two public static callbacks and direct relay page isolated in the published file' {
        & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId
        foreach ($path in '/auth/source/callback','/auth/destination/callback','/auth-callback.html') {
            $rule = $fixture.config.routes | Where-Object { $_.route -ceq $path }
            if ($path -ne '/auth-callback.html') {
                $rule.rewrite | Should -BeExactly '/auth-callback.html'
                $rule.methods -join ',' | Should -BeExactly 'GET'
            }
            $rule.allowedRoles | Should -BeNullOrEmpty
            $rule.headers.'Cache-Control' | Should -BeExactly 'no-store'
            $rule.headers.'Referrer-Policy' | Should -BeExactly 'no-referrer'
            $rule.headers.'Content-Security-Policy' | Should -Match "default-src 'none'.*script-src 'self'.*connect-src 'self'.*frame-ancestors 'none'"
        }
    }

    It 'rejects a conflicting handoff tenant before obtaining a frontend token' {
        $registration.destinationTenantId = [guid]::NewGuid().ToString()
        $registration | ConvertTo-Json | Set-Content -LiteralPath $registrationPath
        { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*handoffs disagree*'
        $fixture.lookups | Should -Be 0
        $fixture.published | Should -Be ''
    }

    It 'requires a distinct destination registration object before publishing the issuer' {
        foreach ($id in $null, 'invalid', [guid]::Empty.ToString(), $instance.destinationDelegatedClientId) {
            $registration.destinationDelegatedApplicationObjectId = $id
            $registration | ConvertTo-Json | Set-Content -LiteralPath $registrationPath
            { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*ID*'
        }
        $fixture.lookups | Should -Be 0
        $fixture.published | Should -Be ''
    }

    It 'rejects missing or unexpected tenant markers, wrong settings and incomplete relays before obtaining a token' {
        foreach ($replacement in '', 'common', [guid]::NewGuid().ToString(), '__WRONG_TENANT__') {
            $fixture.mutate = {
                $configPath = 'dist/staticwebapp.config.json'
                (Get-Content -Raw -LiteralPath $configPath).Replace('__DESTINATION_TENANT_ID__', $replacement) | Set-Content -LiteralPath $configPath
            }
            { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*destination tenant*'
        }
        $fixture.mutate = {
            $configPath = 'dist/staticwebapp.config.json'
            (Get-Content -Raw -LiteralPath $configPath).Replace('OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID', 'other') | Set-Content -LiteralPath $configPath
        }
        { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*authentication configuration*'
        $fixture.mutate = { Remove-Item -LiteralPath 'dist/auth-callback.html' }
        { & $scriptPath @params -Component Frontend -SubscriptionId $instance.subscriptionId } | Should -Throw '*Incomplete frontend*'
        $fixture.published | Should -Be ''
        $fixture.lookups | Should -Be 6
    }
}
