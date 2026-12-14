# Cross-tenant trial setup

Use PowerShell 7 and Microsoft.Graph.Authentication for the directory steps. Use an existing Azure CLI session in the destination tenant for the resource deployment. The worker and private resources use the existing resource group region. The trial static site uses West Europe because Static Web Apps is unavailable in Belgium Central. The Standard static site, storage and four private endpoints incur charges. The isolated trial VNet uses 10.46.0.0/24.

1. Run `scripts/entra.ps1 -Phase PreDeploy` with the instance, source and destination tenant IDs, and the HTTPS source site URL. Use an authorized source operator. The script reuses the registration and principal, confirms Graph Sites.Selected application consent and establishes read on that site. The resulting non-secret identity handoff is `instances/<instance>/predeploy.json`.
2. Run `scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup <group> -NoGhContext -DeployRbac` in the destination Azure context. The first run needs resource deployment and role assignment permission on the trial resource group. Ordinary deployments omit the RBAC switch. The managed identity needs Storage Blob Data Owner for Functions host storage, Storage Queue Data Contributor on the dedicated trial storage account and Key Vault Secrets User on its dedicated vault. Resource provisioning produces `deployment.json` in the same instance directory.
3. For deliberate credential deployment, provide the existing source credential through `SPMOVE_SOURCE_CLIENT_SECRET` and the destination delegated credential through `SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET`, or enter missing values at the masked prompts. Run the same deployment with `-DeploySecrets`; Bicep writes both declared secrets to the trial vault. Both inputs are required when this switch is enabled. Routine deployments leave stored values unchanged and do not request secret input. The Function uses versionless Key Vault references. An operator outside the private network may be unable to perform secret readback; the script then reports a red verification warning without failing a completed deployment.
4. In the destination operator context run `scripts/entra.ps1 -Phase PostDeploy` with the same instance and tenant IDs and the HTTPS destination site URL. It grants the worker Sites.Selected on Microsoft Graph and SharePoint and confirms fullcontrol on the one destination site. The linked SWA backend uses platform authentication. Provisioning does not prove SharePoint will accept a migration job.
5. Exercise the source app-only read and the destination import on the designated revision fixture before expanding to unattended jobs. Private staging is reachable from the worker VNet. For SharePoint ingestion use the service-provisioned import containers accessible to SharePoint.

Directory setup requires permissions to read and manage the application and service principal and to assign application roles. For delegated Graph application consent use an authorized Privileged Role Administrator or equivalent. For site grants use an operator with delegated Sites.FullControl.All, the required SharePoint administrative role and membership of the trial site. The operator session and the worker have separate grants. [Application role assignment](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto) · [Site grants](https://learn.microsoft.com/en-us/graph/api/site-post-permissions).

For the whole-library change's existing delegated source and destination registrations, use `scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source` or `-Side Destination` in the matching existing Graph session. This configures permission declarations and records application IDs. The matching PostDeploy phase consumes deployment outputs to set Web callbacks. The [tenant administrator handoff](delegated-app-handoff.md) provides the short invocation blocks. Each administrator handles consent; backend credential configuration and live acceptance follow separately.

## Managed secrets

Both secrets target the instance's existing vault, `https://kv-spmove-bw2sh6xkibqgm.vault.azure.net/` for devtestspmove.

| Key Vault secret | Operator input | Function setting |
| --- | --- | --- |
| source-client-secret | SPMOVE_SOURCE_CLIENT_SECRET | SOURCE_CLIENT_SECRET |
| destination-delegated-client-secret | SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET | DESTINATION_DELEGATED_CLIENT_SECRET |

The destination client ID is read from the verified Entra PreDeploy handoff. If that application has no password credentials, explicitly run `scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination -CreateClientSecret`. It creates one 90-day credential and holds its value only in the current process's named input variable; its returned summary contains no credential value. It refuses to issue a replacement when credentials or an input value already exist. Keep that PowerShell process open for `scripts/deploy.ps1 -DeploySecrets`, then clear the input after successful delivery. Reuse the valid source credential when providing the source input.

When explicitly requested because the source value is unavailable, `scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source -CreateClientSecret` adds a source credential and places its one-time value in SPMOVE_SOURCE_CLIENT_SECRET. Earlier source credentials are preserved. A source setup credential with the same managed name, or an already populated matching input, blocks repeat issuance. The current source Graph session is required. Ordinary phases remain idempotent and do not issue credentials.

Bicep is the secret writer. The operator script passes values through environment-backed secure parameters, restores modified environment state in finally, and verifies literal UTF-8 input hashes against authorized versionless readback. It neither creates credentials nor writes secrets through a separate CLI data-plane path. Never put credential values in command arguments, output, chat or tracked handoffs.

Readback warnings distinguish an input mismatch from unavailable verification. Recognized CLI service codes are reported without raw response text. A completed Bicep deployment can still have unverified readback when the operator cannot reach or read the private vault. Diagnose with a metadata-only query; do not broaden permissions or vault networking solely to verify secrets.

## Teardown

Record ownership before provisioning and retain the accepted verification report. Identify trial-created credentials, site permission IDs, application role assignments, registration, and Azure resources from the handoffs and operator records. Coordinate removal of the test copy with the site owner, revoke only trial-created grants and credentials, and remove only trial-owned Azure resources. Check the resource group for pre-existing resources before considering deletion. Key Vault soft-delete retention applies.

## Source inventory

With the source credential in `SPMOVE_SOURCE_CLIENT_SECRET`, run `python api-ui/source_inventory.py --handoff infra/instances/devtestspmove/predeploy.json --drive <drive-id> --item <item-id>`. Compare the returned revisions against the independently known fixture, including its minor revision. This command streams content for hashing and reports stable source author IDs, UTC times, labels and sizes.

For a canonical document URL, use `--document-url <https-file-url>` instead of the drive and item IDs. The inventory resolves the path only among libraries on the configured source site.

For a new source app with zero password credentials, `scripts/initialize-source-secret.ps1 -Instance devtestspmove -ResourceGroup <group> -SubscriptionId <id>` issues the first credential with a 90-day lifetime and invokes the secret deployment in the same process. Run after the initial Azure deployment, using an existing source Graph context and destination Azure CLI session. A repeat invocation stops if a password credential exists. If delivery fails after issuance, inspect the Azure deployment and the non-secret credential key ID before any explicit recovery or rotation.

Use `--name testfile001.md` for an exact filename search across accessible folders in the source site's libraries. Duplicate names require the direct document URL. Initial credential setup accepts `-FixtureName testfile001.md` to run the same read-only inventory before releasing the credential from memory.

## Operator import trial

Publish the timer worker with `infra/scripts/publish.ps1 -Instance devtestspmove -ResourceGroup <group> -FunctionName <function>`. For both Worker and Frontend, the default subscription must match the instance unless you specify `-SubscriptionId <instance-subscription-id>`. This option requires the same Azure CLI account and destination tenant. The script validates the deployment record and passes the chosen subscription to each resource operation without changing the CLI default.

The timer worker polls the private storage container `spmove-trial`. Only a trusted destination operator may submit the trial through the storage management plane. The request names one source file, one destination site, a new UUID, and the submitter object ID and UPN obtained from the operator's authenticated Graph session.

The worker writes source inventory, per-version fallback resolutions and import intent to the private jobs container. It stages individual versions and XML files, uploads encrypted snapshots into separate SharePoint-provisioned containers and records the import ID before polling. A crash with phase `dispatching` requires reconciliation. Never reset that phase to `requested`. A confirmed failed import may be investigated by polling the same ID again; a deliberate fresh test uses a new UUID and a new destination folder.

Storage defaults to private endpoints only. The `devtestspmove` parameter file allows one operator IP for authenticated diagnostics. All other public traffic is denied. Remove `storageOperatorIp` and redeploy to return to private endpoints only. The legacy single-file trial script requires this private-only setting. The SWA library workflow works with either configuration.

Use `infra/scripts/start-trial.ps1` with the instance, its private storage account, the exact destination site URL and the source filename. The command creates an initial job and refuses an existing control record. Inspect the record's phase and import ID using `az storage container-rm show`. For author conversions the worker reads the optional private blob `jobs/author-map.json`, keyed by source tenant ID and stable source author ID. Each mapping contains the destination object ID (`id`) and login (`login`). The worker persists per-revision choices under the job UUID.

For a one-document trial with a specific author conversion, pass -SourceAuthorLogin, -DestinationAuthorLogin and -DestinationAuthorId to start-trial.ps1. The source login can be a full address or its local part when it uniquely identifies a version author on that document. The operator checks the destination login and object ID against Graph. The worker verifies the mapping against the site, saves the job-specific conversion and records the fallback for other authors. Each new job uses a fresh destination folder.

## Browser trial

Use the built-in Microsoft sign-in provider. An operator invites the intended destination UPN to the SWA role migrationoperator. After acceptance, run register-operator.ps1 with the tenant-bound instance, SWA name, storage account, source and destination sites, and the verified destination user object ID and UPN. An optional AuthorMapJob refers to a reviewed, private job mapping to reuse. The operator script binds the SWA user identifier to the Entra account. Publish the frontend with publish.ps1 -Component Frontend. The linked backend authenticates the SWA, and the UI filters private job records by the submitter's Entra object ID.

The browser receives a durable job ID. A timer enqueues active job IDs. Workers claim a per-job container lease, renew it during transfer and condition state changes on its lease and ETag. Private revision blocks can resume at their first missing byte range. An acknowledged import is polled by its existing import ID. A missing acknowledgement triggers readback against the immutable file GUID, the original revision inventory and the author resolution report. An inconclusive readback stops after ten attempts. Verified jobs release their temporary content, manifests and snapshots. Failed jobs retain them for seven days. The job reports remain private.

## Worker performance

The `devtestspmove` instance selects `workerUpdateStrategy = 'RollingUpdate'`. The default for other instances remains `Recreate`. Rolling updates let an existing queue invocation finish while Azure starts instances with the new code. Keep the queue format, leases and persisted records compatible across both releases. For incompatible changes let active copies finish before switching versions. Apply the strategy separately before publishing code. A first change in a region still receiving the feature may restart the host using its previous strategy. Check for idle writers first.

Check the effective setting with `az functionapp update-strategy config show` and verify the host and new queue activity after publishing. Active and new versions can overlap. A deployment acknowledgement does not show that every earlier instance has drained. See [Flex Consumption update strategies](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-site-updates), checked 2026-12-14.

For a sustained transfer, the optional `-WarmTransfer` switch on `scripts/deploy.ps1` keeps one 2 GB Flex instance ready for each of `process_job`, `copy_download`, `copy_package` and `copy_import`. The operator's package limits and SharePoint backoff still apply. The four instances incur baseline charges while idle. Check regional pricing and preview the infrastructure changes before a trial. Deploy the same instance without the switch to return to on-demand scaling. Publishing code alone leaves this choice unchanged.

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
