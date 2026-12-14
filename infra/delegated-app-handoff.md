# Destination sign-in for devtestspmove

The destination Entra administrator and Azure deployment owner configure the existing `spmovedest` app for browser sign-in and delegated site checks. Run each phase from the repository root in PowerShell 7 with its own existing authenticated context. Use an approved cutover window. Application setting changes and code publication can restart the running Worker.

| Binding | Expected value |
| --- | --- |
| Destination tenant | `4d47c882-a02f-47b6-9335-89ea4dd168e8` |
| Destination app client ID | `89043e56-b073-4bda-9271-fe65fa5c485b` |
| Destination app object ID | `9f845bfb-4bb9-435d-8ee4-c8a0ad5c068c` |
| Azure subscription | `b36d7c89-0bae-4170-8907-ff075eae1dea` |
| Resource group | `2026-12-testspmove-rg` |
| Instance records | `infra/instances/devtestspmove/predeploy.json` and `deployment.json` |

Both directory phases require an existing Microsoft.Graph.Authentication session in the destination tenant. A supplied token is supported in the same PowerShell process. When the SDK omits the tenant, Graph organization readback must confirm it. Use an authorized application owner or administrator with effective application management and service principal read access. For delegated calls, Microsoft lists `Application.ReadWrite.All` for [updating the app](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0) and [creating trusts](https://learn.microsoft.com/en-us/graph/api/federatedidentitycredential-post?view=graph-rest-1.0). The script never signs in, activates privileges, grants consent or assigns users.

## 1. Destination administrator runs PreDeploy

Keep `-Side Destination` explicit. The original modes without `-Side` manage site grants and are outside this change. Leave `-CreateClientSecret` off.

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination | Format-List
```

Check the tenant, client and application object against the table. Expect `ConfigurationVerified = True`, two user role IDs and `ClientSecretCreated = False`. Compatible existing role IDs remain in place. Resolve conflicting role definitions with the registration owner before retrying. Keep the verified non-secret registration handoff available to the deployment owner.

The required delegated declarations are Graph `Sites.FullControl.All` and `User.Read`, plus SharePoint `AllSites.FullControl`. Check their consent separately in **App registrations → API permissions**. The registration shares these permissions across both sign-in flows. Sharing the client makes both managed identities part of its trust boundary.

## 2. Azure owner deploys the two managed identities

Use the existing Azure CLI session for the subscription above. The deployment owner needs resource deployment, identity attachment and readback rights. This upgrade reuses existing Worker permissions. Keep job controls disabled while older consumers can run. Check the [runbook](README.md) for the independent warm-capacity and first-installation options.

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext
Get-Content -Raw -LiteralPath ./infra/instances/devtestspmove/deployment.json | ConvertFrom-Json |
    Select-Object instance, destinationTenantId, subscriptionId, siteHostname, workerClientId, workerPrincipalId, swaClientId, swaPrincipalId
```

The previous deployment record lacks the SWA identity. Wait for successful deployment, host identity readback and verification of the linked Function's authentication settings. Check that the existing Function identity remains on the Function and the new SWA identity is attached exclusively to the static site. Review and commit the regenerated `deployment.json` for the administrator. The credential deployment switch stays off.

## 3. Destination administrator runs PostDeploy

Use the updated records from the same commit in the destination Graph session.

```powershell
./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Destination | Format-List
```

Expect both **Web** redirect URIs, two `FederatedSubjects`, the original role IDs and `ConfigurationVerified = True`. With the recorded hostname, the callbacks are

- `https://proud-grass-031bde403.3.azurestaticapps.net/.auth/login/aad/callback` for SWA.
- `https://proud-grass-031bde403.3.azurestaticapps.net/auth/destination/callback` for delegated access.

Each [federated credential](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity) uses issuer `https://login.microsoftonline.com/4d47c882-a02f-47b6-9335-89ea4dd168e8/v2.0`, one identity's **principal ID** as subject and only `api://AzureADTokenExchange` as audience. The two identity client IDs select the workloads at runtime. Matching trusts are reused, including administrator-named entries. Review any conflicting issuer, subject, audience or identity binding. After propagation a repeat run should show `ApplicationUpdated = False`.

## 4. Administrator assigns the approved people

In the destination tenant, open **Enterprise applications** and select the client ID above. Under **Users and groups → Add user/group**, select the authorized users or groups, choose the exact app role and confirm **Assign**. Follow [Microsoft's assignment guidance](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/assign-user-or-group-access-portal) for group licensing and direct membership.

| App role | SWA roles | Access |
| --- | --- | --- |
| `Operator` | `spmoveoperator` | Submit and manage personal jobs |
| `Administrator` | `spmoveoperator`, `spmoveadministrator` | Personal jobs plus installation-wide summaries, stop and archive controls |
| Neither | None for this application | No API access |

Keep a roleless test user for rejection checks. Remove assignments through the same enterprise application. Review direct and group membership, then require a fresh sign-in to test revocation. Existing sessions can remain valid until assignments refresh. Invitations confer no privileges.

## Source administrator, only for source setup or a changed hostname

The existing source tenant `c49ed456-5b96-40d7-b0a9-018e2e631e07` and client `fd9a70f7-1ecb-4d55-a3da-222b45d9099b` remain independent. This destination upgrade requires no source changes. For a separate source setup, run the following in the authorized source Graph context before deployment.

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source | Format-List
```

Verify the delegated permissions above and the existing Graph application `Sites.Selected` declaration. Source consent is a separate administrator decision. After deployment, configure the source Web callback in the source Graph context.

```powershell
./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Source | Format-List
```

Check `https://proud-grass-031bde403.3.azurestaticapps.net/auth/source/callback`. The source uses its established confidential client credential. Neither source phase creates destination roles or trusts.

## Return and acceptance

Return only non-secret phase summaries, verified IDs, callback URLs and the status of consent and role assignments. Exclude usernames, codes, callback bodies, cookies, credentials and tokens. The application owner then follows [publication and acceptance](README.md#browser-cutover-and-acceptance). Registration readback alone cannot demonstrate sign-in or renewal.

The previous operator reports from 11 December 2026 cover earlier registration and callback work. The original source consent was shown. Both legacy vault references subsequently resolved. Those results predate the new trusts. Do not remove any credential until both destination flows pass authorized live checks and the credential owner separately approves retirement.

Microsoft guidance linked above and [Entra app roles](https://learn.microsoft.com/en-us/entra/identity-platform/howto-add-app-roles-in-apps) was reviewed on 14 December 2026. Azure MCP Best Practices was unavailable.
