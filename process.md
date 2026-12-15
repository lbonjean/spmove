# Site access setup

## Sign in and change accounts

This branch requires the [destination application handoff](infra/delegated-app-handoff.md) and the [installation and publication steps](infra/README.md#browser-cutover-and-acceptance) before use. The change affects access to the entire installation. Schedule the switch after existing jobs drain. Keep the existing source application and source permissions unchanged for this upgrade.

1. An authorized application administrator runs destination **PreDeploy** on the existing registration. The deployment owner then runs the instance Bicep deployment and hands off the two distinct managed identities. Destination **PostDeploy** verifies both Web callbacks and the two federated trusts. The tenant administrator handles consent and user or group assignments separately. A SWA invitation alone provides no access.
2. Run `./infra/scripts/register-operator.ps1 -Instance devtestspmove` to upgrade the private installation defaults. A fresh installation also needs the approved site defaults. This sets the installation boundaries and preserves verified former owners and author mapping. Individual sign-ins need no enrollment script.
3. Publish the compatible Worker, wait for the prior consumers to drain and [switch to federated settings](infra/README.md#switch-to-federated-settings) before publishing the frontend. Check that the linked backend rejects direct access, the platform-only role callback works and the private index is current. The deployment leaves pause, resume, stop and archive controls disabled unless explicitly enabled. Complete the [acceptance checks](infra/README.md#verify-the-approved-test-installation) with approved accounts before enabling them with `-EnableJobActions`. Confirm that all older consumers have drained. A rollback must retain compatible consumers for decisions already accepted.
4. Choose **Aanmelden met Microsoft** and use the destination account assigned to this installation. The personal page opens first. **Afmelden** ends this website session. Choose **Afmelden of account wisselen** if a signed-in account lacks access, then sign in again and select the intended account. Keep passwords and MFA in the browser. Never copy callback URLs, one-time codes, tokens or cookies into a report.

| Assigned role | Personal jobs | Other submitters' jobs |
| --- | --- | --- |
| None or obsolete invitation only | Access denied | Access denied |
| `Operator` | View, submit, confirm and manage eligible work | Access denied |
| `Administrator` or both | Same personal actions and site checks | View all job details and file logs, stop eligible work, archive and restore settled jobs |

A new username with the same destination tenant and object ID recovers the original jobs. Reusing an address for another account confers no ownership. Older jobs with incomplete owner evidence stay out of both lists until verified. The administrator removes assignments in the destination enterprise application, including applicable group assignments. An existing session can outlive that change. Sign out and verify with a fresh sign-in that the removed privileges have disappeared. During account or role changes the page clears previous results, filters and pending form data.

The website sign-in uses the SWA identity and `/.auth/login/aad/callback`. The two delegated SharePoint sign-ins use their own accounts and callbacks. **Aanmelden bij brontenant** and **Aanmelden bij doeltenant** refer to those checks. Each submitter needs the required access on both selected sites. Administrators can view all application-level job details. Each owner retains control of delegated sessions, saved selection profiles, confirmation, continuation, transfer settings, pause and resume.

## Find and manage jobs

**Mijn opdrachten** lists your own submissions. **Alle opdrachten** is available to administrators and lists every submitted job in this installation once. Package records and child jobs stay with their parent. Combine **Ingediend door**, **Status**, **Bronbibliotheek** and **Doelbibliotheek** to filter them. The heading identifies the libraries, submitter, job ID, kind, status and last change. Expand **Tenant- en gebruikersgegevens** for the tenant and submitter IDs. Available progress, volume, rates, transfer and outcome counts are shown as aggregates. Administrators can read the single-document name, file log paths and details and the active transfer ceilings. The API excludes credentials, sign-in responses, private Worker evidence, tokens and raw provider messages. For an older job a missing label can appear as **Onbekend** or the recorded owner ID.

Active work appears first. Each page contains up to 25 submissions. Only the visible view refreshes, every 15 seconds while the document is visible. Check the last successful refresh time separately from the last Worker change. **Vernieuwen** requests an immediate update. Changed ordering or an expired page returns the viewer to the first page with filters preserved. A failed refresh leaves the previous snapshot marked as stale. Every action checks the current authorization and job decision on the server.

### Pause and resume a copy

In **Mijn opdrachten**, choose **Pauzeren** on a queued or running library copy. **Wordt gepauzeerd** blocks new work while existing submissions reach a safe boundary. This can take time if SharePoint is still importing. A pause preserves the original destination reservation, package identities, selection and last checkpoint. The queuing system can redeliver messages during a pause. They cannot start another import.

**Gepauzeerd** means the owner can select **Hervatten** when there are no unresolved submissions. The Worker continues the same job. Changing an installation's selection policy is a separate operation. A paused job can also be stopped permanently. A stop wins over a pending pause. Refresh the card if another viewer has already changed the decision.

### Review file issues

New library jobs have two tabs, **Overzicht** and **Bestandslogboek**. The submitter and administrators can open the latter during or after the copy. Older jobs retain their existing private evidence and have no retroactive log. A log entry identifies the relative source path, outcome, reason and affected fields. It includes the source, staged and destination sizes in bytes when observed. A missing value means the size is unknown.

- **Gekopieerd met afwijking** records a stable new publication with a clean SharePoint receipt and a metadata difference. Check the named document manually if needed.
- **Conflict** means SPMove protected an existing or changed destination.
- **Mislukt** and **Onzeker resultaat** indicate failure or an unresolved outcome. These entries do not authorize a retry.

The open tab refreshes every 30 seconds while visible. Use **Logboek vernieuwen** for an immediate check, or **Vorige pagina** and **Volgende pagina** to browse up to 50 entries at a time. There is one entry per source file per job. Page order is by stable file key. Return to the first page to review new entries. The copy continues if the log is temporarily unavailable. The log provides no repair, retry or deletion actions.

### Stop a job

Choose **Inventarisatie afbreken**, **Preview sluiten** or **Stoppen**. Check the job ID, submitter and libraries in the prompt. Dismissing it sends no request. Closing a preview prevents its later confirmation. Once a stop is accepted, **Wordt gestopt** indicates that the Worker has blocked new work. It may still poll and verify previously admitted imports and publish a safely verified result. Existing copies remain in place. Allow those operations to settle even if the browser is closed.

**Gestopt** records a partial result. Inspect created, updated, skipped, failed and conflict counts. The remaining count can be unknown if discovery was incomplete. A stopped job cannot be resumed and does not advance the completed change checkpoint. **Handmatige controle nodig** means the outcome remains uncertain. Preserve the evidence and destination reservation where present. Check the prior import before considering any new action. Repeating a stop cannot undo completion or start another import.

### Archive and restore

For example, operator A submits a job. Administrator B opens **Alle opdrachten** and filters by A. Once work is settled, B selects **Archiveren**. On refresh the job disappears from both default lists. Each viewer can select **Gearchiveerde opdrachten tonen** to include the archived job alongside active work. New viewers start with this box clear. The browser remembers just this preference per installation and account. Toggling it retains B's other filters and leaves A's preference unchanged.

A selects **Uit archief halen** on the archived card. Both default views show the original result again on refresh. Archive and restore only change shared visibility. The same files, outcome, history, cleanup, rate evidence and checkpoints remain. These actions submit no copy. Starting another copy requires a separate submission. An idle library preview can be archived before confirmation. Restore it before starting a copy. A completed library under review with historical unconfirmed files can be archived once no work is pending. The warning and destination reservation remain in place. Active imports still block archiving. The service records the actor, decision, time, revision and request ID privately.

## Choose the destination

1. Enter the two site links and choose **Bibliotheken ophalen**. Sign in to each tenant when prompted. Select the source library and an existing **Doelbibliotheek**. To create a document library, use the destination **site** link, choose **Nieuwe bibliotheek**, enter one name and choose **Bibliotheek aanmaken**. After verification the new library is selected at **Hoofdmap**. This action works even if no destination libraries were listed.
2. Keep **Hoofdmap** or choose **Map kiezen**. Open a folder, use the path to return to an ancestor and choose **Deze map kiezen**. Use **Meer mappen laden** when available, including after pages that only contained files. **Annuleren** keeps the previous choice.
3. To create a subfolder, open its parent and choose **Nieuwe map**. Check the displayed parent, enter a single name and choose **Map aanmaken**. SPMove selects the new folder after verification. Repeat one level at a time for a deeper path. A library reserved by another copy cannot be used for manual folder creation.
4. Check **Doelbibliotheek** and **Doelmap** before starting. Creation changes only the destination and starts no migration. If SharePoint does not confirm creation, cancel the form, refresh the libraries or folders and check for the name before trying again. Do not retry a write based on a timeout. Existing items are never renamed or replaced by these actions.

For example, choosing **Proef** copies the library path `Projecten/Notities.docx` to `Proef/Projecten/Notities.docx`. **Eén bestand** places the selected file directly in the chosen subfolder. Existing files are protected. The job card shows the saved subfolder in both views. A preview retains its original destination even if you change the form. A moved or recreated target requires a new selection. SPMove verifies its path and identifier before proceeding and never redirects those writes to the root.

The reservation covers the entire destination library. Selection profiles, comparison evidence and change points are separate for each destination folder. Use the same folder for subsequent change or version passes. Switching libraries returns the form to **Hoofdmap**.

## Whole-library operation

The browser defaults to **Hele bibliotheek**. For **Bibliotheek met preview**, choose the source and destination libraries, **Alle versies** or **Alleen de huidige versie**, and an optional positive document limit (blank means unlimited). **Bibliotheek inventariseren** creates a private asynchronous preview job. It makes no SharePoint writes and may take multiple timer deliveries. Its card shows the original library names, revision mode, selected/available document counts, folders, revisions, decimal MB/GB and destination-setting compatibility. Only **Deze bibliotheekkopie starten** confirms that frozen selection. Changing the form leaves a saved preview intact. Both ownership checks run again at confirmation.

In preview mode the Worker imports new files, skips proven matches and preserves existing files that cannot be verified. For the limited cases in which a later direct pass can replace a previously verified SPMove copy, see [Direct library synchronization](#direct-library-synchronization). The Worker stages imports in unique destination folders. Publication requires a conditional move with conflict behavior set to fail. A new collision is preserved. Current-only jobs transfer only the current payload and allow a destination-native version number. A cap includes skipped and conflicted documents and only ancestors of selected documents. An unlimited selection also includes empty folders.

The Worker continues the job after the browser closes. The UI shows created, updated, skipped, conflicted and failed counts, written volume, warnings and staging cleanup. Compatible attributes on new folders, including color where readable, are updated conditionally and verified. Unsupported fields produce warnings while siblings continue. Existing folder values are protected. Folder warnings are counted separately from the [file log](#review-file-issues).

The destination reservation applies to library and single-file jobs. Preserve the reservation of an unresolved import. Polling retries use the same import ID. Never reset an import phase or remove a reservation to force another submission.

The operator must own both selected sites through their respective tenant accounts. The SWA principal is bound to the submitting operator. Each delegated session is verified separately. Both ownership checks run again for library lookup, grant setup and submission. Site administrators and members of the site's associated Owners group are accepted; group members must also have effective Full Control on the web, allowing only AddAndCustomizePages to be absent. The delegated check reads /_api/web/effectivebasepermissions after proving membership. A denied or incomplete response blocks setup. Read or edit access and existing application grants do not establish ownership. If group-based ownership cannot be established, setup fails closed.

The configured source and destination URLs are initial values and tenant hostname boundaries, not a list of permitted site pairs. New sites on those hostnames are resolved with tenant-specific delegated sessions. Direct library URLs still preselect a library. The source tenant, client, site and drive and the destination tenant, runtime client, site and drive are persisted with each submitted document job. Changed worker identity configuration blocks runtime calls for that job.

## Browse the source library

After **Bibliotheken ophalen**, choose the libraries. **Hele bibliotheek** remains the default. Where enabled, **Bestanden en mappen selecteren** opens the root. Use a folder arrow to open only that folder and **Meer laden** for the next page. Arrow keys navigate the tree and Space toggles a choice. Each open or load-more action reads at most 100 direct children. Selecting a closed folder does not fetch any contents. The single-file trial and the whole-library choice never open the tree.

The browser retains up to 300 rows per folder and 1,200 rows across the tree. Reopen a closed branch or use **Eerdere items opnieuw laden** to reach earlier rows. Choices survive these actions. **Lege map** means a successful empty read. For failed reads use **Opnieuw proberen** after the displayed delay. An expired page can be reloaded from the start. Changing the account or source clears the tree and its choices.

The protected `POST /api/operator/children` action requires the two site links, `sourcedrive` and `parent` (null initially). Send the returned parent ID and opaque `page` handle for the next page. The server verifies both owners and the chosen source drive on every request. It uses delegated metadata GETs and rotates the private continuation after a successful page. Each handle is valid for ten minutes in one operator session, drive and folder. No file contents, revision history, destination writes or grants are involved.

For timing, complete sign-in and library selection first. Time from switching scope until the first checkbox can receive focus. Measure a cold browser context, repeat after returning to whole-library mode in the same context and report sign-in and backend cold starts separately. Observe request counts without recording bodies, names or URLs. A local headless Chromium rehearsal with 205 synthetic rows measured 296 ms cold and 208, 204 and 218 ms warm. Three pages took three children requests and opening a subfolder added one. The local fixture mocked both authentication and the API. The two-second target still needs measurement with a deployed Worker and SharePoint.

### Review the selection

Start with all boxes clear. Tick **Projects**, clear **Projects/Archive**, then tick **Projects/Archive/Keep.pdf**. This creates three rules. Future files in Projects inherit inclusion. Inside Archive only Keep.pdf is included. Selecting every visible file on a page leaves its parent partially selected. Tick a mixed folder to include its entire contents, or use **Alles uitsluiten** to clear it and its exceptions. Tick the library root to include all pages before adding exceptions.

Open **Keuzes controleren** and review the exact names, paths and exceptions before submitting. Include at least one item. The limit is 256 explicit choices and 512 KiB of serialized rules. A folder choice covers unloaded descendants without a per-file rule. The server checks identities, item types and every parent in the original path, including exclusions. If an item or ancestor moves, disappears or is replaced, reopen the selection and review its scope. A saved preview and a running copy retain their private, immutable rules.

### Preview and direct copy

For **Bibliotheek met preview**, choose a version policy and optionally limit the number of documents. The Worker filters the source first, sorts eligible paths and IDs, then applies the limit. A capped preview contains only the parent folders needed for those documents. Leave the cap empty to include selected empty folders. Review the counts and version policy on the **Geselecteerde bestanden en mappen** card. **Inventarisatie afbreken** stops an inventory before confirmation. Confirmation rechecks ownership, both libraries and the frozen choices. A changed reviewed file requires another preview.

For a one-off direct copy, choose current versions or history and select **Synchronisatie starten**. Check the source, destination library, folder and selection in **Synchronisatie bevestigen**. **Nu starten** sends the request. **Annuleren** or Escape leaves the selection unchanged. The start button shows progress while the request is pending. Acknowledgement displays the job ID below the button and brings the new job card into view when it appears. If the overview takes time to update, wait for the status instead of starting another copy. Use **Voortgang bekijken** to return to the card. The Worker can transfer the first eligible group while it continues reading selected folders. Excluded files do not enter the revision, download or import stages. Paths use their original names. A required parent outside the selection is created only as a container, with no attribute updates. One-off traversal covers the items observed during the scan. Use a saved profile to track changes during copying.

The progress card counts selected document outcomes and stays indeterminate while the selected total is unknown. A library-wide count includes folders and cannot estimate this total. Existing destination protections and the reservation for the entire target library still apply. A history pass carries forward closed failures and conflicts from the latest matching completed direct pass for this operator, library pair and selection. Check the results before reusing a target. Previews and one-off selections leave every change checkpoint intact.

### Save and reuse a profile

1. Choose both libraries and **Bestanden en mappen selecteren**. Make the choices above, enter a **Profielnaam** and choose **Selectie opslaan**. Profiles are private to the submitting operator and bound to both tenants, sites, libraries and the selected destination folder. Saving performs delegated metadata checks and private storage writes. It grants no permissions and writes no SharePoint content.
2. Select a saved profile and choose **Profiel openen**. Review the paths under **Keuzes controleren**. Exceptions take effect even when their folders are closed. **Profiel bijwerken** preserves the revision on a rename and creates a new revision for changed rules. If another session saved first, reopen and review before retrying. **Profiel losmaken** keeps the checkboxes for a one-off copy. Changing the destination library or folder also detaches the profile.
3. Choose a direct current or history pass. An initial profile copy reads metadata across the entire source library with Graph delta. This may take time even for a small selection. Eligible transfers can start before enumeration ends. The Worker records a private change point immediately before the scan so the next run can consider edits made during copying. Only a successful uncapped direct pass can establish tracking.
4. After the baseline finishes, reopen the profile to refresh its available policies. Choose **Wijzigingen sinds de vorige kopie** and the same version policy. Use **Directe profielkopie kiezen** if a matching successful baseline is missing. Folder choices include new children. A moved folder can require reading all its affected descendants. A known item leaving the selection is counted once and its target copy stays in place. A move can leave a copy at the previous path.

The private profile catalog uses conditional edits. A separate checkpoint binds the operator, library pair and destination folder to the profile ID, rule revision, canonical rules digest and version policy. The Worker publishes the validated link and immutable paged membership reference together with one conditional update. A one-off selection, a preview, a stopped or failed job, conflicts, unresolved imports and concurrent updates cannot overwrite a successful checkpoint. Jobs already submitted keep their original rules when the profile changes.

For an expired change point or missing membership evidence, inspect the last results and run a new direct baseline for the same selection and policy. A moved or missing explicit choice requires a fresh review, including any exclusions. If the old profile cannot open, choose the current items again and save a new profile. Retain the target reservation for any unconfirmed import or move until reconciliation. Do not copy a checkpoint between profiles or switch to a whole-library baseline to repair a selection.

### Controlled profile rehearsal

With the API dependencies installed and `api-ui` on the Python module path, run `python -m unittest discover -s api-ui/tests -p "test_selection_feed.py"`. The operator and storage fixtures exercise the submission, enumeration and checkpoint paths. They simulate publication in memory. The independent-progress test uses the Projects example plus a selected empty folder, a second profile selecting **Other.pdf**, and a whole-library checkpoint. After both version policies have baselines for the first profile, add a file under Projects, remove a previously copied file there and report a change to Other.pdf. Only the added file enters the first profile's transfer. The prior destination file survives. The second profile, first profile's history policy and whole-library checkpoint keep their previous values. The fixture accepts source metadata GETs only.

The rehearsal also covers shifted pages, a mid-copy edit, a missing membership page, an expired link, a folder moving in and out with unreported descendants, a stale exclusion and conditional-write races. These are local results. Deployed performance and tenant behavior still require a separately authorized pilot.

### Staged activation and rollback

Keep the optional `selection` property absent from the private `spmove-ui` policy until every API, timer and queue consumer supports the guard. Publish compatible consumers before exposing the UI. Use the [operator installer](infra/README.md#roll-out-library-selection) to set the mode. Its `-Selection` switch is independent of the job action setting.

Each selected job carries `scopeformat=1` and private binding digests. The combined Worker stores active and preview phases as `selected-v1/control-v1/<phase>`. Terminal phases keep the outer selection marker. Queue messages still contain only job and package UUIDs. The Worker checks the immutable `scope.json` on resume, the active parent assignment for each package, and current item ancestry before publication. Missing or unsupported evidence blocks further copying.

| Policy value | Behavior |
|---|---|
| Absent | Hide selection and reject new selective submissions. Existing selected work can drain. |
| `preview` | Allow browsing, preview and confirmation. Rehearse a capped preview, exceptions, empty folders and a stale choice. |
| `direct` | Also allow one-off direct copies after testing replay, interruption and protected target paths. |
| `profiles` | Also allow profiles and their independent changes after verifying checkpoint isolation. |
| `paused` | Suspend open selected jobs and reject new selections. Accepted stop and completion decisions can settle. Whole-library jobs continue. |

For rollback, choose `-Selection Off` to drain existing jobs on a compatible Worker, or choose `-Selection Paused` to suspend open work. Allow active deliveries to settle. A submitted SharePoint import can still finish. Preserve its evidence, reservations, snapshots, private cursors and checkpoints. To resume, explicitly restore the previous mode on a compatible Worker and allow the timer to rediscover work. Restore older consumers only once no guarded job or continuation can reach them. Never remove phase prefixes manually.

A local fixture rehearsal against the previous consumers at `db9e88a` confirmed rejection of new preview and sync payloads before persistence. Its timer, replayed job UUID and all five package stages left the prefixed controls untouched. The compatible Worker also skipped paused selections while the timer continued dispatching ordinary jobs. This exercise used synthetic storage and no tenant calls.

Microsoft references checked on 14 December 2026 include [children paging](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0), [drive item IDs](https://learn.microsoft.com/en-us/graph/onedrive-addressing-driveitems), [initial and incremental delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0), [throttling](https://learn.microsoft.com/en-us/graph/throttling), [conditional blob writes](https://learn.microsoft.com/en-us/azure/storage/blobs/concurrency-manage), [Functions best practices](https://learn.microsoft.com/en-us/azure/azure-functions/functions-best-practices), [queue delivery](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-storage-queue-trigger) and [linked Functions](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own).

## Delegated configuration

The source session uses `SOURCE_CLIENT_ID` and the existing server-side `SOURCE_CLIENT_SECRET`. The destination registration uses `DESTINATION_DELEGATED_CLIENT_ID` and trusts the Function managed identity for on-demand client assertions during redemption and renewal. The runtime has no fallback to the old destination secret. The dedicated SWA identity authenticates website sign-in separately. Keep the previous credential intact through live federation validation. The deployment scripts retain the prior secure inputs during this transition. Do not issue or rotate a credential for this upgrade. Keep credentials out of browser configuration, URLs, source files and reports.

For `devtestspmove`, the configured source client is `fd9a70f7-1ecb-4d55-a3da-222b45d9099b` in tenant `c49ed456-5b96-40d7-b0a9-018e2e631e07`. The operator confirmed on 2026-12-11 that the existing destination delegated registration is `89043e56-b073-4bda-9271-fe65fa5c485b` in tenant `4d47c882-a02f-47b6-9335-89ea4dd168e8`. The destination worker client `baf970ad-9a6c-4af1-9245-5aee6a52cbc3` remains the separate unattended identity. Follow the [tenant administrator handoff](infra/delegated-app-handoff.md) for the applicable phase commands.

Verify these Web redirect URIs on the respective registrations during PostDeploy.

- The source delegated callback is `https://proud-grass-031bde403.3.azurestaticapps.net/auth/source/callback`
- The destination delegated callback is `https://proud-grass-031bde403.3.azurestaticapps.net/auth/destination/callback`
- The destination website callback is `https://proud-grass-031bde403.3.azurestaticapps.net/.auth/login/aad/callback`

An authorized administrator must consent Microsoft Graph delegated `Sites.FullControl.All` and `User.Read`, and SharePoint delegated `AllSites.FullControl` on each registration for the respective tenant. `User.Read` resolves only the signed-in user's own transitive group memberships and group ownerships when the site's Owners group contains Entra security or Microsoft 365 group claims. This avoids directory-wide membership scopes and handles indirect site ownership. Sign-in requests the SharePoint resource; server-side MSAL obtains the preconsented Graph resource through the same account's token cache. Missing consent, a different tenant or client, an expired session or an unverified account blocks lookup. MSAL handles state, nonce and authorization-code exchange. A one-time ten-minute flow binds the operator, side, tenant, client and both selected URLs. Sessions last at most one hour. Tokens and caches stay in private backend blob storage and are never returned to the browser. The callback restores both URLs.

The authorization response lands on an isolated static page outside `/api/*`, following the separate frontend callback pattern in [cxnmsp-panel](https://github.com/cxnmsp/cxnmsp-panel/blob/1d3220a350a652799daf0fc4da7a3e626875bf68/docs/ADR/0001-tenant-token-acquisition-and-reuse.md). The response contains only a code and state, using `response_mode=fragment`; it requests no implicit access or ID token. The fragment is not sent to SWA and the page removes it from browser history before making any request. A same-origin POST to `/api/operator/session/{side}/callback` still requires the current SWA `spmoveoperator` role, the verified private operator binding and the exact Origin. The backend checks the one-time flow, PKCE, nonce, side, tenant and client before saving its private token cache. The page uses no browser storage, third-party scripts or token diagnostics. Errors display fixed text without echoing provider input. Its CSP permits only same-origin scripts and connections and prevents framing.

The earlier direct API callback received a platform HTTP 401. The isolated return pages avoid depending on a session cookie on the cross-site redirect. Verify both callbacks again with the new sign-in configuration.

## Grant setup and execution

After both ownership checks, the browser shows the selected sites, runtime application client IDs and missing roles. It writes no grants during preview. Only **Ontbrekende sitegrants toestaan** requests grant creation. Both grant inventories are checked before either write. Matching grants are reused and each new grant is read back. A retry preserves a successful source grant when destination setup failed. Conflicting existing roles require operator review rather than silently broadening or replacing them.

- Source runtime app: Microsoft Graph application `Sites.Selected` consent plus site **read**.
- Destination runtime managed identity: Microsoft Graph and SharePoint application `Sites.Selected` consent plus site **fullcontrol**.
- Delegated grant operator: ownership of both sites, consented Graph `Sites.FullControl.All`, and the required SharePoint administrative role and site membership. Ownership and delegated consent alone do not guarantee that Graph permits a grant write.

No role is activated and no permission is elevated automatically. Errors identify the side, operation and sanitized service code, plus the site and runtime principal for grant failures. Submission additionally probes both unattended library readers, checks destination version settings and effective permissions, and resolves the submitter. Configured grants and successful mocked tests are not proof of actual runtime access.

The copy source client remains GET-only. The delegated setup client permits only the explicitly authorized Graph site-permission POST; it cannot write source files, fields, versions or progress markers. After submission, workers use runtime credentials and the persisted selection rather than delegated sessions.

## Live acceptance and historical evidence

The earlier December 2026 pilot used invitation-based access and vault references for both credentials. Those references resolved and the operator later reached library selection using the static callbacks. The original deployment could not verify the input hashes. Those observations predate the change to assigned application roles and federated sign-in. Require fresh evidence from the approved test installation. The destination credential deployment path can be retired only after the real website and delegated sign-in and renewal checks pass. Preserve the existing credential for its owner.

Microsoft guidance consulted on 2026-12-10: [Graph site grant creation](https://learn.microsoft.com/en-us/graph/api/site-post-permissions?view=graph-rest-1.0), [grant readback](https://learn.microsoft.com/en-us/graph/api/site-list-permissions?view=graph-rest-1.0), [selected-site permissions](https://learn.microsoft.com/en-us/sharepoint/dev/sp-add-ins-modernize/understanding-rsc-for-msgraph-and-sharepoint-online), [the user's own transitive memberships](https://learn.microsoft.com/en-us/graph/api/user-list-transitivememberof?view=graph-rest-1.0), [owned objects](https://learn.microsoft.com/en-us/graph/api/user-list-ownedobjects?view=graph-rest-1.0) and [MSAL authorization-code flow](https://learn.microsoft.com/en-us/entra/msal/python/getting-started/acquiring-tokens). An Azure MCP best-practices tool was unavailable; official Microsoft documentation was used.

## Reading library progress

Active jobs appear first under **Mijn opdrachten**. The browser checks status every 15 seconds. The check time indicates a successful refresh. Each card separately shows the most recent worker record change. During traversal, the worker checkpoints up to four groups of pages per delivery, targeting an update after about 25 seconds of reads per group. Service latency, queue delays and throttling can extend the interval. Closing the page does not cancel the job.

Selecting the source library requests SharePoint ItemCount using the delegated source session. The total includes folders. Tree progress divides documents plus folders found by this optional item count, capped at 99% until traversal finishes. If the total is missing, zero or already exceeded, the bar switches to indeterminate mode. The authoritative document count comes from the validated tree.

An eligible inventory can be stopped using the [job controls](#stop-a-job). Once stopped, it cannot be confirmed. Start a new inventory to try again.

A document cap applies after sorting the full tree. Revision inventory and copy show progress against selected documents. The copy counts all processed outcomes, including conflicts and failures. Check those counts and the written volume separately before treating a completed job as successful.

## Direct library synchronization

This section describes the default **Hele bibliotheek** behavior. For selective change tracking, follow [Save and reuse a profile](#save-and-reuse-a-profile).

In **Wat wil je kopiëren?**, select the source and destination and confirm the operation. The existing **Bibliotheek met preview** option still supports a document limit and read-only inventory. The following direct operations are unlimited.

- **Direct kopiëren · huidige versies** reads a page of the source and transfers current revisions before fetching the next page. There is no separate inventory confirmation.
- **Wijzigingen sinds de vorige kopie** requires a successful direct run for this exact source and destination pair. The worker follows its private Graph delta link and retains the previous run's version policy. Deletions are reported and destination files remain in place. A move can leave the prior path intact. For a folder rename, run a full pass to include descendants.
- **Volledige historie in dezelfde bibliotheek** reads the source again, including documents that have not changed. The worker imports all available versions where needed. A later changes-only pass uses full history. A current-only pass cannot downgrade a changed full-history file.

A direct job that encounters conflicts or failures does not advance the shared change checkpoint. A missing or expired checkpoint requires a full direct pass. Jobs and credentials remain separate. Only the worker accesses the saved continuation links.

Only a matching SPMove baseline with the exact source identity, path, destination item and ETag permits replacement. The worker checks the staged import first, moves the unchanged old copy into temporary storage in the same library and verifies the new final file before conditionally recycling the backup. This is a sequence of moves. The path may be briefly unavailable and links tied to the old item ID may stop working. An uncertain move or a failed verification can leave the previous file in the job's temporary folder. Preserve that folder for reconciliation. Never clear a destination reservation without checking the recorded import and move status.

### Verification policy for direct jobs

Use **Opdrachtinstellingen** to set maximum concurrent download and import packages. The defaults are 2 and 10. Download accepts 1 through 8 and import accepts 1 through 10. Pressure, capacity and destination safety can reduce actual concurrency. Changes apply to new packages. An active package keeps its selected verification policy. Check the verification mode in **Synchronisatie bevestigen** before starting. Existing jobs retain their settings. Requests with no verification option use full content checks.

| Choice | Effect |
| --- | --- |
| Both boxes off | Full content checks. Clear both boxes to use this mode. |
| **Steekproef bij nieuwe bestanden** | For eligible current-only creations, select one random file per started group of 100 inside the package. Notebook components retain full checks. A failed sample disables sampling for that job. |
| **Vertrouw op import en metadata** | Preselected for new direct jobs in the SWA. Skip content hashing, destination content downloads and sampling. Keep identity and conditional publication checks. A content change that leaves the observed metadata intact can go undetected. |

For a new file under import trust, a single matching SharePoint `JobEnd` with zero errors and no partial count can support **Gekopieerd met afwijking**. Only observed differences in size, time, author or revision count qualify. SPMove still checks staging location and tags, the intended destination, the final identity and absence of a conflict. The result has no reusable replacement baseline. The [file log](#review-file-issues) lets a person inspect the difference. An error, ambiguous submission, missing identity, unsafe file or concurrent edit cannot be waived by this setting. A failed item stays closed while other eligible files proceed.

## Direct copy queues

The SWA remains the submission boundary. The work queue owns the parent cursor, selected libraries and aggregate counts. Deploy the queues defined in infra/main.bicep before publishing the Worker. Use the existing managed identity and private storage endpoint. A running job finishes any previously recorded import before handing new files to the pipeline. Never run an older worker against a parent checkpoint containing a pipeline.

| Queue | Responsibility |
| --- | --- |
| copy-download | Read source revisions and persist per-file inventory and private block staging |
| copy-package | Validate settings and resolve authors against the recorded inventory |
| copy-import | Produce encrypted manifests, persist dispatch intent and submit once |
| copy-status | Delay the first poll according to package size, then use the saved cursor once per delivery at 60 second intervals while pending |
| copy-verify | Verify staged files, publish conditionally and check the final file under the selected policy |

Messages identify the parent and package by UUID only. The coordinator holds up to sixteen packages across all stages, with two downloads by default. Prepared packages wait in durable storage until a slot opens. The parent starts at two slots and probes additional slots under the configured upload ceiling after verified successes or independent acknowledgements without readback pressure. An unknown submission continues to occupy a slot. Pressure reduces admission to one and the shared cooldown still applies. The current-version pass can read up to 48 pages ahead, stopping at conflicting events and checking for 2,000 outstanding or 8,000 total documents before each read. Up to three clean completed imports awaiting publication release look-ahead capacity. They still occupy their package reservations and retain all publication checks. The parent persists the combined batch before scheduling new work and advances the cursor only after all results are accounted for. Packages own disjoint files and each has a renewable lease. The parent timer reissues missing notifications from the durable stage and deadline. Duplicate messages must acquire the same lease and match the current stage. Keep the queue trigger's base64 encoding aligned with the Python SDK sender. A lost submission acknowledgement triggers readback of the original staged identities. Do not manually replay an uncertain POST. A throttling response records a shared cooldown and reduces concurrency. Review any indeterminate result before resuming the job. Guarded replacements use the existing serial owner. Quotas, retries and document checks still apply.

The job view shows the last sampled approximate message count across the download queue, the number of files assigned to download for this job and the staged files waiting for a processing slot. Each message represents one package. An empty queue can be normal when downloads are running or staging is full. Check repeated empty samples together with both file counts and the created count. A missing measurement or a gap over 150 seconds breaks the empty interval. The coordinator samples once per pipeline report. There is no per-file queue telemetry.


### Import pressure and recovery

The coordinator reserves up to three verification slots. Completed imports wait durably for readback when all slots are busy. A full waiting window normally restricts new admissions to one import for a healthy current-version run with spare package capacity. When three packages await verification and three fully checked packages have already published at least half their members, one acknowledged import can overlap with a second within the owner limit. This exception requires at least 96 members in verification, two spare package slots and no shared or publication cooldown. A larger backlog returns to one lane. Errors and shared pressure pause admissions. The parent releases waiting checks before admitting further imports. An unacknowledged submission retains its import reservation and original recovery deadline while waiting for readback. The initial current-version copy targets at least 225 MB per package. Keep multi-file packages strictly below 250 MB and 250 items, using decimal bytes and counting revisions. Retain the earliest eligible file, compare a pair of files with the largest single fit, then fill remaining space with smaller files. A refill below 90 percent may read another page within the coordinator budget. Dispatch smaller packages when the item cap, available files, distinct names or safe page boundaries prevent further filling. Existing destinations stay with the serial owner. A new current file of 250 MB or more receives an individual package. The initial two large-file slots can grow within the import limit after successful large publications. For current files over the memory buffer, stage uncommitted blocks while reading the source. Validate the size and source ETag before saving inventory and conditionally committing blocks. When hashing is enabled, compare the staged digest before dispatch. Previously admitted package identities and memberships stay fixed. A shared pause is recorded separately from an actual remote rejection. Workers respect the shared deadline without extending it on behalf of another worker. After the deadline the coordinator resumes from one slot and can increase capacity after verified work. The queue statistics describe job reservations, including accepted jobs waiting inside SharePoint.

Transient transport errors can retry the same active transfer. A closed file remains closed. The Worker never reopens a failed document to fill spare capacity. A stalled lane can allow bounded additional work only when recent scheduled polls still confirm the same incomplete service state and the pressure gates allow it. No extra event replay or staging scan is needed to make that decision.
