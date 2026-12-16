Describe 'Explicit two-phase app registration' {
    BeforeAll {
        Import-Module Microsoft.Graph.Authentication
        $scripts = New-Item -ItemType Directory -Path "$TestDrive/infra/scripts"
        $entry = Join-Path $scripts 'entra.ps1'
        Copy-Item -LiteralPath "$PSScriptRoot/../scripts/entra.ps1" -Destination $entry
        $instancePath = New-Item -ItemType Directory -Path "$TestDrive/infra/instances/test"
    }

    BeforeEach {
        $binding = @{
            instance='test'
            sourceTenantId=[guid]::NewGuid().ToString()
            destinationTenantId=[guid]::NewGuid().ToString()
            sourceClientId=[guid]::NewGuid().ToString()
            destinationDelegatedClientId=[guid]::NewGuid().ToString()
        }
        $run = @{Phase='PreDeploy'; Instance='test'; Side='Source'}
        Mock Get-MgContext { throw 'Unexpected tenant access' }
        Mock Invoke-MgGraphRequest { throw 'Unexpected request' }
    }

    It 'requires an explicit side and provides no tenant-wide or site setup mode' {
        $parameters = (Get-Command $entry).Parameters
        $parameters['Side'].Attributes.Mandatory | Should -Contain $true
        $parameters.Keys | Should -Not -Contain 'SourceSiteUrl'
        $parameters.Keys | Should -Not -Contain 'DestinationSiteUrl'
    }

    It 'rejects a missing handoff before checking the account' {
        $run.Instance = 'missing'
        { & $entry @run } | Should -Throw '*valid predeploy.json*'
        Should -Invoke Get-MgContext -Times 0 -Exactly
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }

    It 'rejects mismatched instance names and tenant overrides locally' {
        $binding | ConvertTo-Json | Set-Content -LiteralPath "$instancePath/predeploy.json"
        { & $entry @run -SourceTenantId ([guid]::NewGuid()) } | Should -Throw '*tenant IDs disagree*'
        { & $entry @run -DestinationTenantId ([guid]::NewGuid()) } | Should -Throw '*tenant IDs disagree*'
        $binding.instance = 'foreign'
        $binding | ConvertTo-Json | Set-Content -LiteralPath "$instancePath/predeploy.json"
        { & $entry @run } | Should -Throw '*valid predeploy.json*'
        Should -Invoke Get-MgContext -Times 0 -Exactly
    }

    It 'requires separate tenants and registrations before changing the destination' {
        $run.Side = 'Destination'
        $run.Phase = 'PostDeploy'
        $binding.destinationTenantId = $binding.sourceTenantId
        $binding | ConvertTo-Json | Set-Content -LiteralPath "$instancePath/predeploy.json"
        { & $entry @run } | Should -Throw '*distinct*tenant*'
        $binding.destinationTenantId = [guid]::NewGuid().ToString()
        $binding.destinationDelegatedClientId = $binding.sourceClientId
        $binding | ConvertTo-Json | Set-Content -LiteralPath "$instancePath/predeploy.json"
        { & $entry @run } | Should -Throw '*distinct*app client*'
        Should -Invoke Get-MgContext -Times 0 -Exactly
        Should -Invoke Invoke-MgGraphRequest -Times 0 -Exactly
    }
}
