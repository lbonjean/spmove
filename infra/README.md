# Cross-tenant migration infrastructure

Use PowerShell 7 from the repository root. Directory work requires Microsoft.Graph.Authentication in the intended tenant. Resource deployment and publication reuse the destination Azure CLI session. Use an approved change window with the current installation backed up. Wait for active copies and prior Worker versions to drain before changing incompatible consumers or restarting the host.

The Function, Worker identity, storage, vault and private endpoints default to the existing resource group's region. The generated `main.bicepparam` sets `staticSiteLocation` to `westeurope` for the Standard Static Web App and its separate sign-in identity. This allows deployments in regions such as North Europe and Belgium Central where the subscription may lack `Microsoft.Web/staticSites`. Azure [distributes static files globally](https://learn.microsoft.com/en-us/azure/static-web-apps/faq). The [separately linked Function](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own) handles the copy in the Worker's region.

Check [available locations for the resource type](https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/resource-providers-and-types) in the destination subscription with `az provider show --namespace Microsoft.Web --subscription $subscription --query "resourceTypes[?resourceType=='staticSites'].locations[]" --output table --only-show-errors`. The static site, storage and four private endpoints incur charges. The installation VNet uses `10.46.0.0/24`.

## Install a new instance or resume an interrupted trial

Follow the [first installation guide](first-installation.md). Run Source PreDeploy with `-Initialize` first, then Destination PreDeploy with the same reviewed instance files. The source Graph site ID is sufficient to recover a reader created by the old trial, even after a 403 on site permissions. Entra setup makes no SharePoint requests. Site URLs belong to the separate [installation defaults](#prepare-installation-defaults) step.

### Verify or repair backend authentication

Use `./infra/scripts/deploy.ps1` for the complete deployment. The first Bicep step provisions the hosts and links the SWA to the Function. The link can report success before Azure exposes the registration in `authsettingsV2`. The script reads both resources up to 25 times with five seconds between attempts while data is missing. It uses the linked provider's own client ID to apply `modules/linked-backend-auth.bicep` if Azure returned the default login redirect or enabled empty provider defaults. It verifies the link, the same provider ID, HTTPS, required authentication, `Return401`, no excluded paths and no other active provider before saving the handoff. A successful `main.bicep` deployment alone is insufficient for publication.

If a verified `deployment.json` exists and the link has reverted to the default redirect, use the following scoped command with the reviewed installation values from [step 3](first-installation.md#3-azure-owner-deploys-to-the-destination).

```powershell
./infra/scripts/deploy.ps1 -Instance $instance -ResourceGroup $group -SubscriptionId $subscription -NoGhContext -BackendOnly
```

Expect `Linked backend authentication verified (Return401).` This mode checks the recorded identities against both live hosts. It makes no write when the policy is already correct. Only the Function's authentication configuration can change. The link, job settings, capacity, permissions, secrets and handoff files remain intact. Use this mode on its own.

If the first install stopped before creating `deployment.json`, review the completed Azure operations. Once any pending link has settled, rerun the regular installation step with the approved settings. Omit `-DeploySecrets` and `-DeployRbac` for work that already succeeded. Investigate an unexpected host, provider, access denial or unresolved registration before publishing. Never supply the browser registration ID as the backend ID.

## Upgrade an existing browser installation

Use the [administrator handoff](delegated-app-handoff.md) for copyable commands and the exact devtestspmove IDs. Keep phases separate and exchange the reviewed non-secret files under `infra/instances/<instance>/` through version control. The upgrade reuses the destination registration and requires no new SharePoint grants.

1. **Destination PreDeploy.** In the destination Graph session run `./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination`. Verify the app object, delegated permission declarations and enabled user roles `Operator` and `Administrator`. The `predeploy.json` record binds the instance, source and destination tenant IDs, source site and registration IDs, and destination delegated application client and object IDs. Consent is a separate administrator decision.
2. **Resource deployment.** Wait for an approved maintenance window after the active copy. Follow the [identity-only preparation](delegated-app-handoff.md) if the previous Worker must keep running. For the [prepared test installation](#application-only-upgrade), preserve its credential reference during the first application deployment with `./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext -ApplicationOnly -KeepLegacyDestinationReference`. The script validates the existing subscription, resource group and tenant pair. A full deployment provisions both identities. The scoped deployment uses the identities already attached. The script rechecks each host's single identity before replacing `deployment.json`. Check the optional [warm-capacity setting](#worker-performance) before redeployment.
3. **Destination PostDeploy.** Use the updated handoff in the destination Graph session with `./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Destination`. The script verifies both principals and merges both Web callbacks and federated trusts on the recorded app. It enables Web ID tokens for SWA and preserves the implicit access-token setting. Check `WebsiteIdTokensEnabled = True` before testing sign-in. Repeating the phase preserves unrelated callbacks, permissions and trust entries. Resolve any conflict with the application owner.
4. **Administrator assignment.** In **Enterprise applications → Users and groups** assign `Operator` or `Administrator` to approved users or groups on the destination app. Administrator includes personal operator capability. SWA invitations and directory administrator status grant no job access. The setup scripts leave role assignments, consent, PIM and existing credentials to the administrator.
5. **Application owner.** Follow [browser cutover and acceptance](#browser-cutover-and-acceptance) before activating job controls.

### Worker application permissions

After a verified deployment, send `infra/instances/<instance>/worker-permissions.md` and optionally its companion `Grant-WorkerPermissions.ps1` to the destination administrator. See the [generated test handoff](instances/devtestspmove/worker-permissions.md). Only the administrator runs the permission command. Neither `deploy.ps1` nor `entra.ps1` assigns these application roles. Keep destination site grants separate.

### Application-only upgrade

For a prepared installation, `-ApplicationOnly` limits the incremental deployment to the Function settings, [linked backend authentication](https://learn.microsoft.com/en-us/rest/api/appservice/web-apps/update-auth-settings-v-2?view=rest-appservice-2025-03-01) and website settings. It leaves the host resources, warm capacity, networking, Key Vault, storage, permissions and deployment container untouched. Updating application settings can restart the Worker. Wait until the active migration is idle and use an approved window.

Use this option only after the two managed identities, linked website, monitoring, private endpoints, queues, table and table-scoped Worker role are provisioned. The deployment handoff must describe this exact installation. The script checks the actual identity on each host and the link before applying changes. It requests only the [Function setting names](https://learn.microsoft.com/en-us/rest/api/appservice/web-apps/list-application-settings?view=rest-appservice-2025-03-01) and [website setting names](https://learn.microsoft.com/en-us/rest/api/appservice/static-sites/list-static-site-app-settings?view=rest-appservice-2025-03-01) for comparison. Unknown keys interrupt the upgrade because each complete collection is replaced. Review the installation before continuing. A failed readback preserves the previous handoff and requires a check of the actual resources.

For initial provisioning or a change to the infrastructure itself, omit `-ApplicationOnly` and review the complete resource plan. The scoped option rejects `-DeploySecrets`, `-DeployRbac` and `-WarmTransfer`. Its settings come from the same approved app and tenant bindings as the full deployment.

### Identity handoff and permissions

The deployment record contains the instance, both tenant IDs, subscription, resource group, destination delegated client ID, static site name and hostname, Function name, storage account and vault URI. The `swa` and `worker` fields each include `ClientId`, `PrincipalId` and `IdentityResourceId`. A pre-upgrade record lacks the SWA fields. Regenerate it with deployment and review the diff before PostDeploy. Never infer these IDs or copy them from another installation.

| Host | Sign-in settings | Resource access |
| --- | --- | --- |
| Standard SWA | `DESTINATION_DELEGATED_CLIENT_ID` holds the app client ID. `OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID` holds the SWA identity client ID. | Dedicated identity for browser sign-in only. No Worker, storage, vault or SharePoint roles. |
| Function | `AZURE_CLIENT_ID` selects the existing Worker identity. `DESTINATION_DELEGATED_CLIENT_ID` selects the app for delegated redemption and renewal. | Existing Worker permissions. The Function requests `api://AzureADTokenExchange/.default` for client proof. Delegated calls retain the user's permissions. |

Keep both identities exclusive to their hosts. The shared app trusts both identities. Each trust uses the verified principal ID as subject. The linked backend's platform registration is a separate binding that Azure creates during linking. Bicep reads that registration after linking, keeps only its provider enabled, requires authentication and rejects unauthenticated requests with HTTP 401. A missing linked registration stops the deployment.

The deployment owner and publisher need read access to the Function's non-secret authentication settings. The scripts verify HTTPS, required authentication, the linked provider, anonymous rejection and absence of excluded routes before replacing the deployment record or publishing either component. If readback fails, inspect the link and its provider in Azure. The previous handoff stays in place even if Azure has already applied resource changes.

For an authorized first installation, add `-DeployRbac` to the deployment invocation when the project must create the existing Worker permissions. The operator needs assignment rights at those scopes. The Worker uses Storage Blob Data Owner for Functions host storage, Storage Queue Data Contributor on its dedicated account and Key Vault Secrets User on its dedicated vault. Routine deployments leave RBAC changes off. Omitting the switch leaves prior grants in place.

### File log access

The `file-log` Bicep module creates `SpmoveFileLog` in the same storage account. The Function identity needs [Storage Table Data Contributor scoped to that table](https://learn.microsoft.com/en-us/azure/storage/tables/assign-azure-role-data-access). The SWA identity and end users need no table role. A full `-DeployRbac` affects other resources too. If approval covers only the table, deploy only the module at that scope with the approved Worker identity. An existing grant requires no new assignment. The Worker uses the table private endpoint.

The independent `project_file_logs` timer runs every 30 seconds. Only library jobs submitted with the new log marker participate. It checks private parent summaries for changed issue counts and reads the job's own checkpoint or assigned packages. Ordinary successful files and folder warnings do not generate table operations. The partition is the job UUID and the row key is a digest of the stable source item ID. Each row contains an authorized relative source path, outcome, allowlisted codes and observed byte counts. Treat this as private business data.

The [Table client](https://learn.microsoft.com/en-us/python/api/azure-data-tables/azure.data.tables.tableclient) replaces the same entity after a lost response. Transactions group at most 100 unique rows for one job. A separate conditional progress marker advances after the writes succeed. No SharePoint action depends on the table. The authenticated API rechecks installation, tenant, actual parent, owner or administrator and viewer identity before reading a page. Neither the browser nor the log receives a storage key, provider URL or access token.

During acceptance use a new controlled library job. Verify that only the owner and an administrator see the log, a second operator is denied and a temporary log fault leaves transfers running. Check a single known discrepancy and a duplicate delivery. Never replay previous jobs into the log or change a file automatically to clear its entry.

## Managed secrets during the transition

Both destination flows use managed identity assertions. Only an explicit upgrade with `-KeepLegacyDestinationReference` can preserve the existing versionless reference for an older Worker. That switch never writes a destination password. Leave it off on new installations. Existing credentials and vault entries remain under their owners' control.

The only application password input for `-DeploySecrets` is `SPMOVE_SOURCE_CLIENT_SECRET`. Keep the switch off for normal deployments. When delivery is expressly authorized, supply the existing source input securely in the current PowerShell process or use the masked prompt. Deployment sends the secure source parameter to Key Vault as `source-client-secret`. The Function reads it through the versionless `SOURCE_CLIENT_SECRET` reference. The CLI arguments and handoff contain no credential values. The script restores the caller's environment on success and failure.

To issue a new credential only when authorized, run `./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source -CreateClientSecret` in the existing source Graph session. A populated input or existing managed credential blocks duplicate issuance. Preserve all earlier credentials and deliver the new value from the same process, then clear the input. The destination side rejects issuance and uses its two managed identity trusts.

An authorized readback compares exact UTF-8 input hashes. Treat a red mismatch or unavailable readback warning as requiring separate operator review. Do not expose the value or widen vault access for verification. A separate owner decision is required to remove any stored credential.

## Setup for existing registrations

Keep a reviewed `predeploy.json` in the instance directory. It identifies the instance, source and destination tenant IDs, source Graph site ID and two existing client IDs. Use `sourceClientId` for the reader and `destinationDelegatedClientId` for website and destination sign-in. PreDeploy checks and records the application object IDs. For a new instance, use its own handoff and deployment parameters. Do not copy a deployment record from another instance.

In each tenant's existing Graph session, run the corresponding PreDeploy before deploying resources and PostDeploy after checking the deployment record. The selected side is mandatory. Only explicit PreDeploy initialization can create a registration. The tenant administrator handles consent and user assignments separately. Site access is a separate, explicit SWA operation.

Keep the IDs of all resources, grants and credentials that belong to an installation. Coordinate any retirement with its owner and check the resource group for shared resources. Removing credentials, permissions, documents or infrastructure requires its own authorization.

## Source inventory

With the source credential in `SPMOVE_SOURCE_CLIENT_SECRET`, run `python api-ui/source_inventory.py --handoff infra/instances/devtestspmove/predeploy.json --drive <drive-id> --item <item-id>`. Compare the returned revisions against a known document, including any minor revisions. This command streams content for hashing and reports stable source author IDs, UTC times, labels and sizes.

For a canonical document URL, use `--document-url <https-file-url>` instead of the drive and item IDs. The inventory resolves the path only among libraries on the configured source site.

For an exact filename search, use `--name <filename>`. Duplicate names require the direct document URL. This optional read-only utility is independent of the Worker.

## Submitting a copy

Use the authenticated SWA to select both libraries and submit a single document or a library job. The Worker requires the source site, drive and item IDs resolved by the submission. A missing binding cannot silently select a file of the same name elsewhere. Author mappings can come from the approved installation policy and private `jobs/author-map.json`, keyed by source tenant and stable author ID. Resolutions are retained per revision.

The Worker stages encrypted snapshots in SharePoint-provisioned storage, records the import ID and schedules a delayed status check. Each delivery uses the saved cursor. A lost acknowledgement requires review. Never reset `dispatching` to `requested` or resubmit that package. Import progress and a bounded set of counters suffice for normal operation. Do not retrieve provider traces, authorization codes or tokens.

Storage defaults to private endpoints only. The `devtestspmove` parameter file allows one operator IP for authenticated access. All other public traffic is denied. Remove `storageOperatorIp` on an authorized deployment to return to private endpoints only. The SWA works with either configuration.

## Browser cutover and acceptance

Schedule an approved cutover after the new deployment and PostDeploy checks. Keep the existing private job containers, delegated sessions, destination claims, controls and checkpoints intact. Use a single installation administrator for the policy upgrade in the existing destination Azure CLI session.

### Prepare installation defaults

For an **existing installation**, use the retained entrypoint without a user argument.

```powershell
./infra/scripts/register-operator.ps1 -Instance devtestspmove
```

This command validates the deployment, hostname, subscription and existing private `spmove-ui` policy. It preserves the exact origin, source and destination site defaults and reviewed author mapping. It converts the old invitation directory to a deduplicated `legacyOwners` list of tenant and object IDs for historical ownership checks. Login labels confer no ownership. A conflicting installation, site or owner record requires review. The previous invitation-based API loses access when this policy is upgraded. Keep users signed out until both components are ready.

For a **fresh installation**, supply both approved site defaults once. The source hostname must match the source site in `predeploy.json`. An optional `-AuthorMapJob` can reference a previously reviewed private job mapping.

```powershell
$source = Read-Host 'Approved source SharePoint site URL'
$destination = Read-Host 'Approved destination SharePoint site URL'
./infra/scripts/register-operator.ps1 -Instance devtestspmove -SourceSiteUrl $source -DestinationSiteUrl $destination
```

Both paths use management-plane access to the private policy container. Expect `ConfigurationVerified = True`. The next unchanged run returns `PolicyUpdated = False`. Do not register individual users in storage. Entra assignments control access.

### Publish compatible consumers first

Use the existing subscription and the reviewed deployment record. The publishing script temporarily removes the Entra setup inputs and any previous website deployment token from the process environment. Dependency installation skips npm lifecycle scripts. Only the SWA deployment step receives its freshly requested token. The script restores the original environment when it exits, including on failure.

The Worker package includes the API, timers and queue consumers. Wait for old consumers to drain and confirm the parent index and private controls have been reconciled. Ambiguous historical ownership remains blocked for review.

```powershell
$d = Get-Content -Raw -LiteralPath ./infra/instances/devtestspmove/deployment.json | ConvertFrom-Json
./infra/scripts/publish.ps1 -Instance devtestspmove -ResourceGroup $d.resourceGroup -FunctionName $d.functionName -Component Worker -SubscriptionId $d.subscriptionId
```

### Switch to federated settings

On an existing installation, wait for the compatible Worker to replace every previous instance. Run the following deployment in the maintenance window. It removes the previous destination reference from the Function settings and keeps job actions disabled. The credential and its vault entry stay intact. The policy migration and publication can interrupt access, so keep users signed out through the frontend upgrade.

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext -ApplicationOnly
```

Check the new handoff and linked backend authentication. A preparation record with `keepLegacyDestinationReference` set to `true` prevents both frontend publication and selection activation. If the federation tests fail, keep job actions disabled and troubleshoot the identity bindings. Do not remove any credentials.

### Publish the frontend

```powershell
$d = Get-Content -Raw -LiteralPath ./infra/instances/devtestspmove/deployment.json | ConvertFrom-Json
./infra/scripts/publish.ps1 -Instance devtestspmove -ResourceGroup $d.resourceGroup -FunctionName $d.functionName -Component Frontend -SubscriptionId $d.subscriptionId
```

The public SWA configuration contains an unresolved issuer marker. Publication binds the built copy to the verified destination tenant and directs SWA CLI to that exact output. Use the script for publication. The reserved `/api/roles` callback converts Entra user roles to `spmoveoperator` and `spmoveadministrator`. API requests require both the linked SWA principal and the private current assignment. The administrative GET rule precedes the remaining operator routes. Both static delegated return pages accept a code-only fragment, clear it and relay it by same-origin POST under the operator session. They use no-store, no-referrer and a restrictive content security policy.

### Roll out library selection

The private installation policy starts with selection hidden. An ordinary upgrade preserves the current setting, including an explicit pause. After the compatible API, Worker and frontend have passed acceptance and older consumers have drained, use the same installer to select an approved setting.

```powershell
./infra/scripts/register-operator.ps1 -Instance devtestspmove -Selection Preview
```

| Selection | Effect |
| --- | --- |
| `Preview` | Allow browsing and scoped inventory with confirmation |
| `Direct` | Also allow one-time direct selections |
| `Profiles` | Also allow private saved profiles and matching change feeds |
| `Off` | Hide selection for new requests and let compatible consumers finish existing work |
| `Paused` | Suspend open selected work and let accepted stop and completion decisions settle. Whole-library work continues |

Verify `ConfigurationVerified` and the returned `Selection` value. Resume from a pause by explicitly choosing the previous mode. Preserve private selection evidence and profile checkpoints during rollback. Keep compatible consumers available for accepted decisions and outstanding imports. No user role or SharePoint grant changes with this setting.

### Publish destination selection

Use the existing installation and delegated permissions. No new environment variables, role assignments, site grants, consent, secrets or Entra callbacks are part of this release. Publish the compatible Worker first and verify that `create_destination_library`, `destination_folders` and `create_destination_folder` are registered. Publish the frontend after the existing delivery checks. Follow [Choose the destination](../process.md#choose-the-destination) with an approved test site. Open and select a folder again after refreshing the library list. Prepare test objects only when the operator explicitly requests them. Creating a folder starts no copy.

For rollback, hide the selection controls by restoring the prior frontend first. Keep a compatible Worker and private storage until every folder-bound job, pending preview, outstanding package and cleanup has settled. Older Workers cannot safely execute those jobs. Keep the reservation and control records intact. Root jobs retain their existing key format and require no conversion.

### Verify the approved test installation

The [SWA Functions hosting table](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-functions) does not explicitly list the existing Flex Consumption plan. Verify the link, the internal callback and direct access restrictions on that plan before allowing users to sign in. A failed check blocks cutover.

1. Read the Function's [authentication settings without secrets](https://learn.microsoft.com/en-us/rest/api/appservice/web-apps/get-auth-settings-v-2-without-secrets?view=rest-appservice-2025-03-01) after linking and after redeployment. Verify HTTPS, platform authentication, `requireAuthentication`, `Return401`, no excluded paths and only the linked SWA provider enabled. Verify anonymous and forged requests directly to the Function fail with 401. Confirm external POSTs to the role callback cannot change bindings through either host.
2. Use real browser sessions for two operators, an administrator and a roleless account. Verify a fresh sign-in offers account selection, `/.auth/me` and the API agree, administrator-only results disappear on switch or fresh sign-in after removal, and an invitation alone grants no access. Exercise each delegated callback and site ownership check. Test destination code exchange and silent renewal with the legacy secret unavailable to the test process. Keep the original secret and vault entry intact.
3. Record only sanitized results. Include the installation, check, status and time. Exclude user details, tokens, cookies, codes and callback bodies. Keep the deployment and runtime acceptance results distinct.
4. Only after compatible consumers have fully replaced older versions and reconciliation is complete, opt in to job actions on the authorized installation. The deployment may restart the host. The scoped update retains any existing warm capacity.

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -SubscriptionId b36d7c89-0bae-4170-8907-ff075eae1dea -NoGhContext -ApplicationOnly -EnableJobActions
```

Full and application-only deployments set `SPMOVE_JOB_ACTIONS` to `false` unless explicitly enabled. The Worker accepts only lowercase `true`. Both templates emit literal strings. The application-only deployment checks the exact value without displaying application settings. Recheck backend authentication after deployment. Exercise pause and resume on a separate authorized job, then a confirmed stop through settlement, archive and restoration with concurrent viewers. For rollback, omit `-EnableJobActions`, retain all accepted decisions and finish reconciliation with compatible consumers. Never reinstall a consumer that can ignore an accepted stop. See the [operator process](../process.md) for permitted actions.

Microsoft guidance consulted on 14 December 2026 included [custom SWA authentication and managed identity](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom), [SWA API principals](https://learn.microsoft.com/en-us/azure/static-web-apps/user-information), [route ordering](https://learn.microsoft.com/en-us/azure/static-web-apps/configuration), [linked Functions](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own), [provider settings](https://learn.microsoft.com/en-us/azure/templates/microsoft.web/2024-04-01/sites/config), [MSAL confidential clients](https://learn.microsoft.com/en-us/python/api/msal/msal.application.confidentialclientapplication?view=msal-py-latest) and [managed identity federation](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity). Azure MCP Best Practices was unavailable. Offline tests use the locked MSAL version and a simulated transport. Real login, linked-backend rejection and federation still require deployed verification.

The browser receives a durable job ID. A timer enqueues active job IDs. Workers claim a per-job container lease, renew it during transfer and condition state changes on its lease and ETag. Private revision blocks can resume at their first missing byte range. An acknowledged import is polled by its existing import ID. A missing acknowledgement triggers readback against the immutable file GUID, the original revision inventory and the author resolution report. An inconclusive readback stops after ten attempts. Verified jobs release their temporary content, manifests and snapshots. Failed jobs retain them for seven days. The job reports remain private.

## Worker performance

The `devtestspmove` instance selects `workerUpdateStrategy = 'RollingUpdate'`. The default for other instances remains `Recreate`. Rolling updates let an existing queue invocation finish while Azure starts instances with the new code. Keep the queue format, leases and persisted records compatible across both releases. For incompatible changes let active copies finish before switching versions. Apply the strategy separately before publishing code. A first change in a region still receiving the feature may restart the host using its previous strategy. Check for idle writers first.

Check the effective setting with `az functionapp update-strategy config show` and verify the host and new queue activity after publishing. Active and new versions can overlap. A deployment acknowledgement does not show that every earlier instance has drained. See [Flex Consumption update strategies](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-site-updates), checked 2026-12-14.

For a sustained transfer, the optional `-WarmTransfer` switch on `scripts/deploy.ps1` keeps one 2 GB Flex instance ready for each of `process_job`, `copy_download`, `copy_package` and `copy_import`. The operator's package limits and SharePoint backoff still apply. The four instances incur baseline charges while idle. Check regional pricing and preview the infrastructure changes before enabling this option. Deploy the same instance without the switch to return to on-demand scaling. Publishing code alone leaves this choice unchanged.

To compare the effects, use equivalent hour-long windows and record queue admission to upload start, import coverage from completed SharePoint events, document mix and accepted bytes. An invocation count alone cannot establish continuous import. See [Flex Consumption scaling and billing](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-plan) and [configuring always-ready counts](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-how-to#set-always-ready-instance-counts), checked 2026-12-13.

The deployment creates Application Insights and a Log Analytics workspace in the Worker region. The workspace defaults to 30 days of retention. Check table-specific retention and ingestion costs in Azure Monitor. The connection string is resolved by ARM. No extra role assignments are required by this template for telemetry.

The Functions host reports invocation results and aggregate metrics. Dependency tracing, extended HTTP collection and Live Metrics are disabled. Adaptive sampling targets five telemetry items per second per host instance. Use the private job record for file outcomes and throughput. A successful invocation can schedule a retry and one package can span many invocations.

Run this query in the workspace to compare queue stages over the last hour.

```kusto
AppRequests
| where TimeGenerated > ago(1h) and Name startswith "copy_"
| summarize invocations=sum(ItemCount), failed=sumif(ItemCount, Success == false),
    meanMs=avg(DurationMs), p95Ms=percentile(DurationMs, 95) by Name
| order by meanMs desc
```

See [Functions monitoring](https://learn.microsoft.com/en-us/azure/azure-functions/configure-monitoring) and the [host.json reference](https://learn.microsoft.com/en-us/azure/azure-functions/functions-host-json), checked 2026-12-12.
