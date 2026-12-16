# Design

## Context

See [the proposal](proposal.md), [operator access](specs/operator-access/spec.md), [job visibility](specs/job-overview/spec.md) and [stop behavior](specs/job-stop/spec.md).

The Standard SWA links to the Python Function App. Today `register-operator.ps1` binds invitation-based SWA identifiers to destination object IDs in the private `spmove-ui` policy. `operator_api.py` filters jobs by that object ID and `site_access.py` separates delegated sessions by operator and side. The current Worker already uses its own user-assigned managed identity for unattended destination work.

The operator API lists job containers on every refresh. The Worker maintains their metadata under renewable leases. Inventory cancellation already has a separate durable request, while direct transfers involve independent queues and SharePoint submissions that can outlive an invocation.

## Goals / Non-Goals

### Goals

- Preserve the same ownership key for historical and new jobs across the sign-in transition.
- Separate a user's authority to supervise jobs from their authority to access either SharePoint site.
- Make pause, resume, stop and archive decisions durable under concurrent API requests, leases, restarts and delayed messages. Keep the cost of supervision independent of the number of documents in a job.

### Non-goals

- No new destination app registration, source identity changes, SharePoint grants, automatic role assignments or PIM activation.
- No impersonation, sharing of delegated sessions, changes to version policy, deletion of job history or reversal of completed work.
- The SWA is the submission boundary. Internal packages and child documents belong to their user-submitted parent. Direct submission through storage is outside this workflow.

## Decisions

### 1. Reuse the delegated destination registration with separate identities

Use the instance's `destinationDelegatedClientId` for SWA sign-in and delegated destination authorization. For devtestspmove this is `spmovedest`. A second registration would duplicate setup. Sharing a registration also shares its consent and credentials' trust boundary. Keep each workload's identity exclusive to its host and give the SWA identity no Worker storage or SharePoint roles.

| Flow | Client and proof | Web callback |
| --- | --- | --- |
| SWA browser sign-in | Destination app and a dedicated SWA user-assigned managed identity | `/.auth/login/aad/callback` |
| Delegated destination | Same app and the existing Function user-assigned managed identity | `/auth/destination/callback` |
| Delegated source | Existing source app and source credential | `/auth/source/callback` |

Extend the destination branch of `infra/scripts/entra.ps1` and `delegated-application.ps1`. Reuse the operator's existing Graph context, verify the expected tenant and app object, and keep the two phases idempotent.

1. **PreDeploy** merges enabled user [Entra app roles](https://learn.microsoft.com/en-us/entra/identity-platform/howto-add-app-roles-in-apps) with values `Operator` and `Administrator`. Preserve existing IDs and unrelated declarations. Use stable IDs for new roles and reject conflicting definitions. Preserve the non-secret `predeploy.json` binding. The tenant administrator assigns users or groups through Enterprise Applications.
2. **Bicep and deploy.ps1** attach the dedicated identity only to the SWA. Point the provider's `clientIdSettingName` at a SWA setting containing the destination **app client ID**. Set `clientSecretSettingName` to `OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID`. That setting contains the **SWA identity's client ID**, as specified by [SWA managed identity authentication](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom?tabs=aad%2Cfunction#use-a-managed-identity-instead-of-a-secret). Extend `deployment.json` with both identity client and principal IDs, tenant, instance and hostname. Preserve the Function's existing `AZURE_CLIENT_ID`.
3. **PostDeploy** validates the handoffs, merges both destination Web callbacks and configures two [federated identity credentials](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity) on the destination app. Each trust uses the destination tenant v2 issuer, its identity's **principal** ID as subject and `api://AzureADTokenExchange` as audience. Verify both trusts, role definitions and callbacks by readback. A conflicting subject or issuer requires review.

In `site_access.py`, use the existing Function identity to obtain a short-lived assertion for `api://AzureADTokenExchange/.default`. Supply it on demand through [MSAL Python's confidential client](https://learn.microsoft.com/en-us/python/api/msal/msal.application.confidentialclientapplication?view=msal-py-latest) for authorization code redemption and silent renewal. Keep the PKCE, state, expiry, site ownership and owner-bound delegated cache checks. A direct managed identity site token would lose the user's delegated context. An offline test with MSAL 1.40.0 confirmed both request shapes with a simulated transport. Entra acceptance still needs a live test.

### 2. Establish the principal at sign-in and check each action

Publish a tenant-specific SWA configuration using the verified instance handoff. Validate the effective deployed configuration, including both existing static relay pages. Configure the Entra v2 issuer, `prompt=select_account`, the SWA app settings above and [auth.rolesSource](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom?tabs=aad%2Cfunction#manage-roles) at a dedicated platform-only function. Function-based role assignment supersedes invitations.

Use only the platform-protected sign-in callback for claims. Require the configured provider, destination tenant, one unambiguous user object ID and a recognized app role. Map `Operator` to `spmoveoperator` and `Administrator` to both `spmoveoperator` and `spmoveadministrator`. Ignore unrelated roles. Return no application roles on missing or conflicting identity. Discard any optional access token immediately. Do not log the callback body.

The ordinary [SWA API principal](https://learn.microsoft.com/en-us/azure/static-web-apps/user-information) omits raw claims. At validated sign-in, save a private, versioned binding from installation, provider and SWA user ID to tenant, object ID, verified login label and effective role set. A changed website ID can map to the same Entra identity. Reject rebinding an existing website ID to another identity. Refresh or invalidate the binding on changed roles. Enforce the intersection of current platform roles and that binding. Reauthentication refreshes assignments. Do not promise instant revocation of an issued session.

Keep the linked backend protected from direct calls. Put administrator-only GET rules before general [SWA route rules](https://learn.microsoft.com/en-us/azure/static-web-apps/configuration#secure-routes-with-roles). Preserve same-origin checks for writes. The API reads the trusted principal, validates its binding and checks each requested action against the actual parent job. The UI uses returned permissions only for presentation. Remove invitation lookup from the authorization path. Retain origin, site defaults and reviewed author mapping as installation configuration, with an initialization path independent of user registration.

| Action | Operator | Administrator |
| --- | --- | --- |
| Submit, confirm, continue, pause, resume and edit transfer settings | Own jobs and sessions | Own jobs and sessions |
| View job details and file logs, stop, archive and unarchive | Own jobs | All user jobs in this installation |
| Change site access | Existing explicit site workflow and checks | Same checks |

Preserve `submitter` as the destination Entra object ID. Validate the destination tenant and installation on every read or action. For historical records without an explicit tenant, require trusted instance provenance. Keep ambiguous records out of personal results and block changes pending review. Never match by email. A missing former user's registration does not hide a demonstrably local job from administrators.

### 3. Keep personal jobs separate from installation-wide supervision

Keep `GET /api/operator/jobs` personal by default. Add `GET /api/operator/all-jobs` for administrators. Use a shared authorization predicate before filtering, counting, sorting and pagination. Validate any continuation against the viewer, view and filters. Exclude child records such as `library-document`. Show the same operational details across the installation, including the relative document path, revision and author-mapping labels, transfer settings, aggregate outcomes and coded issues. Validate these fields explicitly. Exclude raw provider messages, internal references, credentials, delegated data, private selection rules and owner-only action flags. Use tenant and library labels where available, with an explicit unknown value for older records.

In `App.vue`, default to **Mijn opdrachten**. Add **Alle opdrachten** for administrators and preserve active-first ordering, live progress and filters across refreshes. Poll only the active view. Clear results and reject late requests when the identity, authorization or filters change. Preserve private responses as `no-store`. Keep **Gearchiveerde opdrachten tonen** off initially and remember only its boolean value per installation and viewer. The checkbox changes the listing query. **Archiveren** and **Uit archief halen** are explicit shared actions.

Avoid one storage read per document or child job per viewer. Maintain a private paged list of parent summaries partitioned by installation and submitter, using the existing job creation, parent state updates and periodic dispatcher inventory for repair. Reconcile older jobs from their original metadata. Batch or coalesce progress updates at the UI refresh cadence. Apply lifecycle decisions immediately to affected results. Preserve the last successful refresh time and surface unavailable data instead of reporting an empty list. A stale summary never grants permission to read the file log or mutate a job.

For eligible library jobs, **Overzicht** and **Bestandslogboek** are separate tabs. The second tab loads a bounded page on demand. The API checks the current viewer, installation and real parent on every request. It returns the relative source path, outcome, reason and observed differences, with no change or retry action. Refresh an open tab when the count or phase changes, including final settlement. Clear it on account changes and ignore late responses. Never rebuild a historical file log from an existing job.

### 4. Separate operator actions from progress and document cleanup

Use a versioned private control record per parent job in the existing jobs container. It holds the lifecycle decision, pause or stop actor and time, pending submission reservations, archive flag and revision. Use conditional writes against its ETag. This avoids overwriting Worker progress or waiting for the long-running job lease. Initialize records for existing jobs from verified parent state before enabling controls. Missing or invalid control state on an enrolled job blocks new actions and dispatch until reconciled.

Use same-origin POST actions for pause, resume, stop and explicit archive state changes. Read the actual parent and its current control state on the server. Reject unknown, unauthorized and internal job targets uniformly. Record an idempotency key and expected revision. Persist the actor, action, job, time and resulting revision with each effective decision. Use the same conditional update to stage an audit event and flush it idempotently to private history. A lost response can be replayed safely. A stale inverse action returns a conflict.

Archive settled jobs and allow two additional visibility changes for idle libraries. Confirmation and archiving of an unconfirmed preview compete on the same control revision. Restore the preview before confirming it. A completed review with historical unconfirmed files keeps its review status, evidence and reservation. Pending submissions, active imports and recovery still block archiving. Refresh older projections of both kinds on reconciliation. Archive flags never alter job phases, Worker cleanup, modification times used for transfer metrics, prior-run matching, verification evidence, selection profiles or delta links. A personal-only hide flag would leave the administrative list inconsistent with the operator's archive.

### 5. Pause only the submitting operator's library copy

**Pauzeren** changes an open queued or running library copy to **Wordt gepauzeerd**. Recheck the decision before admitting new work. Settle accepted submissions by their existing identities, keep unsent packages durable and retain the original claim. An uncertain submission goes to review. Pausing never publishes a success checkpoint or releases a destination. Inventory, pending previews, single documents and terminal jobs do not offer this action.

Only the submitter can choose **Hervatten** once the control record is **Gepauzeerd**, the destination reservation still belongs to the job and no unresolved submission remains. Resume the same job with its original selection, progress, package identities and last successful checkpoint. A permanent stop may supersede a pause. A delayed resume cannot undo it. A site-wide selection pause remains independent of this decision.

### 6. Stop admission and settle work already in progress

```text
Open job ─── stop accepted ──→ Wordt gestopt ── settled ──→ Gestopt
    │                                 │                   or cancelled inventory
    └── completion wins ──→ Final     └── uncertain ──→ Handmatige controle nodig
```

- **Order decisions.** Serialize pause, resume, stop, preview confirmation, continuation, final completion and checkpoint promotion against the same parent control revision. Record the first accepted stop durably before acknowledging it. Reserve finalization only after all work is settled. Recover a partially persisted finalization from that decision. An accepted stop prevents checkpoint promotion, and a completed job keeps its original outcome.
- **Stop scheduling.** Use the existing inventory cancellation path for inventory and extend it to administrators and pending previews. Check the durable decision at parent refill, lookahead, bounded work boundaries, queue stage transitions and recovery. Remove unstarted work for this parent from consideration. Queue consumers acknowledge stale deliveries without starting work. Preserve status and reconciliation deliveries. Never clear shared queues or stop the Function host.
- **Order submissions.** Immediately before an irreversible import or independent publication, conditionally reserve the specific package or operation while its parent is open. Persist its identity in the existing dispatch journal. A stop that wins this race denies admission. If the reservation wins, abandon it when known unsent or reconcile it as in flight. A crash or lost response after a possible submission must not cause another submission. Keep checks per bounded unit of work and use existing safety checks inside long operations.
- **Settle.** Use [SharePoint import progress](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-job-progress-api-reference) for known import IDs. Complete the selected verification and protected publication steps only for previously admitted work. Preserve existing files and never mirror deletions. Retain the destination lock and evidence while any write is unresolved. Hand uncertain results to review without automatic retry, archive or release.
- **Finish.** Persist confirmed counters separately from unfinished work, label unknown remaining totals and preserve the previous checkpoint. Release only this job's destination claim once safe. Keep the existing inventory cancellation outcome. Exclude stopped jobs from automatic recovery and stale continuation paths. Archival is a separate choice.

## Risks / Trade-offs

- Shared destination app → both identities authenticate the same client. Keep tenant, issuer, subjects and callback paths explicit. Never assign the Worker identity to the SWA.
- Role changes and account switches → test real SWA sign-in, callback protection, a fresh sign-in after removal and the absence of stale rows. Private sessions cannot pass between operators.
- Concurrent stops and irreversible submissions → allow already accepted SharePoint work to finish. Display the distinction between requested, settled and uncertain outcomes in the confirmation and progress views.
- Additional storage overhead → bound control records by active work, maintain summaries outside the per-file path and measure refresh cost and copy throughput with multiple viewers.

## Migration Plan

1. Preserve existing job identifiers, policy defaults, private sessions and checkpoints. Verify historical ownership and backfill the private controls and overview under an idempotent migration. This upgrade excludes file log history. Keep new actions disabled while any older consumer can bypass a decision.
2. Run the destination setup phases around the infrastructure deployment. Verify both trusts, role assignments by the tenant administrator, website callbacks and site authorization with approved test users. Keep the source configuration intact.
3. Deploy compatible Worker and API behavior before the new interface. Switch the SWA provider, require fresh sign-in and verify both operator and administrator views, including denial for a roleless account. Exercise confirmation, owner pause and resume, stopping, remote completion, file log visibility and archiving on controlled jobs.
4. After secretless website sign-in, destination code exchange and silent renewal are proven, remove the destination secret prompt, parameter, vault deployment, verification and Function reference. Keep `-DeploySecrets` for the source. Never automatically delete a deployed credential or vault entry. Its retirement is a separate administrator operation.
5. For rollback, disable new controls, preserve all accepted decisions and finish reconciliation with compatible consumers. Keep role enforcement closed on failure. Restore a prior identity configuration only through a deliberate, authorized rollback with valid prerequisites. Do not silently restore invitation privileges or a secret fallback.

The linked Microsoft documentation was consulted on 14 December 2026. The plan requires deployed integration checks. No live sign-in, credential change or migration action was performed to prepare it.
