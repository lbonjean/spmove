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

The side is mandatory. Use `-Side Destination` and leave `-CreateClientSecret` off. Setup never changes site grants.

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination | Format-List
```

Check the tenant, client and application object against the table. Expect `ConfigurationVerified = True`, two user role IDs and `ClientSecretCreated = False`. Compatible existing role IDs remain in place. Resolve conflicting role definitions with the registration owner before retrying. Keep the verified non-secret registration handoff available to the deployment owner.

The required delegated declarations are Graph `Sites.FullControl.All` and `User.Read`, plus SharePoint `AllSites.FullControl`. Check their consent separately in **App registrations → API permissions**. The registration shares these permissions across both sign-in flows. Sharing the client makes both managed identities part of its trust boundary.

## 2. Azure owner prepares the identity handoff

Keep the existing Function identity. Attach a dedicated user-assigned identity exclusively to the SWA. It needs no Worker, storage, vault or SharePoint grant. Use the existing Azure CLI session for the subscription above. The deployment owner needs resource deployment, identity attachment and readback rights.

### While a copy is running

Defer the full deployment, policy migration and publication. If the Azure owner separately prepares the SWA identity, limit that operation to the identity and its attachment. Verify both host identities against Azure and record their resource, client and principal IDs in the instance handoff. Set `keepLegacyDestinationReference` to `true` in this preparation record. The administrator can then perform PostDeploy and role assignment. The Worker, existing SWA settings, sign-in flow and backend link stay unchanged.

### First application deployment in the approved cutover window

For the [prepared test installation](README.md#application-only-upgrade), run this step once the copy is idle. Both identities and the log table must already be in place. The scoped update preserves networking and capacity. For a new installation or missing infrastructure, review the complete resource deployment and omit the scoped switch. Check the existing vault access, website provider, deployment policy, inbound address, traffic splitting, settings and backend link before a full deployment.

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext -ApplicationOnly -KeepLegacyDestinationReference
Get-Content -Raw -LiteralPath ./infra/instances/devtestspmove/deployment.json | ConvertFrom-Json |
    Select-Object instance, destinationTenantId, subscriptionId, siteHostname, workerClientId, workerPrincipalId, swaClientId, swaPrincipalId, keepLegacyDestinationReference
```

`-KeepLegacyDestinationReference` preserves the previous Worker's versionless destination reference during preparation. During this check only, the script accepts the original sign-in redirect and enabled built-in providers with empty registrations. The deployed backend must reject anonymous requests with HTTP 401 and disable all providers except the linked website. It leaves job actions disabled. Keep `-DeploySecrets` off throughout this upgrade. A fresh installation without the old Worker omits both `-ApplicationOnly` and `-KeepLegacyDestinationReference`.

Wait for host identity readback and verification of the [production backend link](https://learn.microsoft.com/en-us/rest/api/appservice/static-sites/get-linked-backends?view=rest-appservice-2025-03-01). The Function must require the linked SWA provider, with HTTPS, no anonymous paths and `Return401`. Review the regenerated `deployment.json` with the administrator. If PostDeploy was performed against a separately prepared handoff, compare the registration, identities and hostname again. A mismatch requires another administrator review before publication.

## 3. Destination administrator runs PostDeploy

Use the updated records from the same commit in the destination Graph session.

```powershell
./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Destination | Format-List
```

Expect both **Web** redirect URIs, two `FederatedSubjects`, the original role IDs, `WebsiteIdTokensEnabled = True` and `ConfigurationVerified = True`. If an earlier handoff omitted the ID-token check, run this phase again on the destination.

SWA requests `code id_token` at sign-in. [Microsoft Entra hybrid flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow#request-an-id-token-as-well-or-hybrid-flow) requires Web ID-token issuance. Destination PostDeploy enables it and verifies that the separate implicit access-token setting stayed unchanged. The delegated library callbacks continue to use an authorization code. Keep browser sign-in responses out of diagnostics.

The recorded hostname gives these callbacks

- `https://proud-grass-031bde403.3.azurestaticapps.net/.auth/login/aad/callback` for SWA.
- `https://proud-grass-031bde403.3.azurestaticapps.net/auth/destination/callback` for delegated access.

Each [federated credential](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity) uses issuer `https://login.microsoftonline.com/4d47c882-a02f-47b6-9335-89ea4dd168e8/v2.0`, one identity's **principal ID** as subject and only `api://AzureADTokenExchange` as audience. The two identity client IDs select the workloads at runtime. Matching trusts are reused, including administrator-named entries. Review any conflicting issuer, subject, audience or identity binding. After propagation a repeat run should show `ApplicationUpdated = False`.

## 4. Administrator assigns the approved people

In the destination tenant, open **Enterprise applications** and select the client ID above. Under **Users and groups → Add user/group**, select the authorized users or groups, choose the exact app role and confirm **Assign**. Follow [Microsoft's assignment guidance](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/assign-user-or-group-access-portal) for group licensing and direct membership.

| App role | SWA roles | Access |
| --- | --- | --- |
| `Operator` | `spmoveoperator` | Submit and manage personal jobs |
| `Administrator` | `spmoveoperator`, `spmoveadministrator` | Personal jobs plus all installation job details, file logs, stop and archive controls |
| Neither | None for this application | No API access |

Keep a roleless test user for rejection checks. Remove assignments through the same enterprise application. Review direct and group membership, then require a fresh sign-in to test revocation. Existing sessions can remain valid until assignments refresh. Invitations confer no privileges.

## 5. Application owner switches to federated sign-in

1. Complete the first deployment and PostDeploy checks. Keep users signed out while upgrading the private policy and publishing the compatible Worker through the [cutover runbook](README.md#browser-cutover-and-acceptance). The preparation handoff allows Worker publication. It blocks frontend publication and activation of library selection. Leave new job actions disabled.
2. Verify all instances running the previous code have drained. Apply the scoped deployment below with both legacy and job-action switches omitted. This replaces the [Function app settings collection](https://learn.microsoft.com/en-us/azure/azure-functions/functions-rollback-deployments). The new code uses the Function identity to prove the client for both authorization code redemption and silent renewal. It never falls back to a destination password.

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext -ApplicationOnly
```

3. Wait for the settings rollout to finish. Confirm the preparation marker has gone from the handoff. Check the Function setting **names** and [Key Vault reference metadata](https://learn.microsoft.com/en-us/rest/api/appservice/web-apps/get-app-settings-key-vault-references?view=rest-appservice-2025-03-01). Expect `SOURCE_CLIENT_SECRET` to remain available and `DESTINATION_DELEGATED_CLIENT_SECRET` to be absent. Leave the existing vault secret and Entra credential untouched. Never print setting values or raw provider output.
4. Publish the frontend. The [SWA provider](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom) uses the destination app client ID and the dedicated SWA identity client ID. The [SWA user ID](https://learn.microsoft.com/en-us/azure/static-web-apps/user-information) identifies a website account. The destination tenant and [immutable Entra object ID](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference) identify the job owner, even after a username change. Microsoft's [role assignment tutorial](https://learn.microsoft.com/en-us/azure/static-web-apps/assign-roles-microsoft-graph) labels function-based role management as preview. Verify the internal callback and denial of direct calls in the approved installation.
5. Test two operators, an administrator and a roleless user. Verify account switching and assignment removal after fresh sign-in. Exercise each delegated sign-in and the first site checks that acquire Graph access through silent renewal. Open another selection page when selection is approved. The [MSAL cache](https://learn.microsoft.com/en-us/entra/msal/python/advanced/msal-python-token-cache-serialization) stays in the same private per-owner, per-side blob. Renewal preserves the active browsing session and a new sign-in invalidates its old page handles.
6. Only enable job actions and selection after the relevant [acceptance checks](README.md#verify-the-approved-test-installation) and reconciliation. Keep compatible consumers available during rollback to finish accepted decisions. Reintroducing the old reference alone cannot restore the old login flow.

Verify the [file log permissions](README.md#file-log-access) without assigning users any storage roles. The administrator sees other submitters' logs but cannot pause or resume their jobs, adjust their transfer settings or use their delegated sessions.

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

The original administrator guidance was reviewed on 14 December 2026. The linked cutover guidance, [Entra app roles](https://learn.microsoft.com/en-us/entra/identity-platform/howto-add-app-roles-in-apps) and managed identity federation were checked on 15 December 2026. Azure MCP Best Practices was unavailable.
