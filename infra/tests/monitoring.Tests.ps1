Describe 'Worker queue scheduling' {
    It 'opts the rehearsal into rolling updates independently of always-ready capacity' {
        $main = Get-Content -Raw "$PSScriptRoot/../main.bicep"
        $instance = Get-Content -Raw "$PSScriptRoot/../instances/devtestspmove/main.bicepparam"
        $main | Should -Match "@allowed\(\['Recreate', 'RollingUpdate'\]\)\s+param workerUpdateStrategy string = 'Recreate'"
        $main | Should -Match "siteUpdateStrategy: \{ type: workerUpdateStrategy \}"
        $instance | Should -Match "(?m)^param workerUpdateStrategy = 'RollingUpdate'\s*$"
        $instance | Should -Not -Match '(?m)^param warmTransfer'
    }

    It 'keeps dedicated Flex capacity opt-in and limited to the four pre-import queues' {
        $main = Get-Content -Raw "$PSScriptRoot/../main.bicep"
        $main | Should -Match 'param warmTransfer bool = false'
        $main | Should -Match 'alwaysReady: warmTransfer \? \['
        foreach ($trigger in 'process_job','copy_download','copy_package','copy_import') {
            $main | Should -Match "name: 'function:$trigger', instanceCount: 1"
        }
        [regex]::Matches($main, 'instanceCount: ').Count | Should -Be 4
    }
    It 'processes one message per queue per instance while packages use internal parallelism' {
        $queues = (Get-Content -Raw "$PSScriptRoot/../../api-ui/host.json" | ConvertFrom-Json).extensions.queues
        $queues.batchSize | Should -Be 1
        $queues.newBatchThreshold | Should -Be 0
        $queues.maxPollingInterval | Should -Be '00:00:02'
    }
}

Describe 'Worker telemetry' {
    It 'links the Function to its local workspace without exporting connection details' {
        $main = Get-Content -Raw "$PSScriptRoot/../main.bicep"
        $module = Get-Content -Raw "$PSScriptRoot/../modules/monitoring.bicep"
        $main | Should -Match "name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString"
        $module | Should -Match 'WorkspaceResourceId: workspace.id'
        $module | Should -Match 'retentionInDays: 30'
        ($main + $module) | Should -Not -Match '(?im)^output .*ConnectionString'
    }
    It 'limits telemetry to host execution results and aggregate metrics' {
        $config = (Get-Content -Raw "$PSScriptRoot/../../api-ui/host.json" | ConvertFrom-Json).logging
        $config.logLevel.default | Should -Be 'None'
        $config.logLevel.'Host.Results' | Should -Be 'Information'
        $config.logLevel.'Host.Aggregator' | Should -Be 'Information'
        $ai = $config.applicationInsights
        $ai.enableDependencyTracking | Should -BeExactly $false
        $ai.enableLiveMetrics | Should -BeExactly $false
        $ai.httpAutoCollectionOptions.enableHttpTriggerExtendedInfoCollection | Should -BeExactly $false
        $ai.samplingSettings.isEnabled | Should -BeTrue
    }
}
