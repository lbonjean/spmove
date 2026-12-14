function New-TestLinkedBackend {
    return @{
        platform=@{enabled=$true}
        httpSettings=@{requireHttps=$true}
        globalValidation=@{requireAuthentication=$true;unauthenticatedClientAction='Return401';excludedPaths=@()}
        identityProviders=@{
            azureStaticWebApps=@{enabled=$true;registration=@{clientId='platform-link'}}
            azureActiveDirectory=@{enabled=$false}
            customOpenIdConnectProviders=@{}
        }
    }
}

function New-TestDeployment {
    [CmdletBinding()]
    param(
        [string]$SourceTenantId = '00000000-0000-0000-0000-000000000001',
        [string]$DestinationTenantId = '00000000-0000-0000-0000-000000000002',
        [string]$DestinationClientId = '00000000-0000-0000-0000-000000000003',
        [string]$SubscriptionId = '00000000-0000-0000-0000-000000000004',
        [string]$ResourceGroup = 'test-rg'
    )
    $identities = "/subscriptions/$SubscriptionId/resourceGroups/$ResourceGroup/providers/Microsoft.ManagedIdentity/userAssignedIdentities"
    return @{
        instance='test'; sourceTenantId=$SourceTenantId; destinationTenantId=$DestinationTenantId
        subscriptionId=$SubscriptionId; resourceGroup=$ResourceGroup; destinationDelegatedClientId=$DestinationClientId
        workerIdentityResourceId="$identities/id-spmove-fixture"; swaIdentityResourceId="$identities/id-swa-spmove-fixture"
        workerClientId='00000000-0000-0000-0000-000000000011'; workerPrincipalId='00000000-0000-0000-0000-000000000012'
        swaClientId='00000000-0000-0000-0000-000000000013'; swaPrincipalId='00000000-0000-0000-0000-000000000014'
        siteHostname='fixture.azurestaticapps.net'; staticSite='swa-spmove-fixture'; functionName='func-spmove-fixture'
        storageAccount='stspmovefixture'; vaultUri='https://kv-spmove-fixture.vault.azure.net/'
    }
}
