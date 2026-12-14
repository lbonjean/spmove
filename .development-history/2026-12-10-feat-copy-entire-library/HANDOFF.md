# Session handoff — SPMove

## Resume the ITCE rehearsal

Check the published SWA and the current conversation before taking any action. Work in `/spmove` on `feat/copy-entire-library` with the active OpenSpec change `copy-entire-library`. Consult [the latest measurements](research/library-copy.md) and [the acceptance checklist](../../openspec/changes/copy-entire-library/tasks.md). The earlier setup record below predates the queue implementation and the live run.

- Use the persistent Belgian Playwright profile with the published SWA. Select the matching existing account if available. The user completes authentication and MFA. Do not copy tokens, cookies, callback URLs, credentials or sensitive file data into output or version control.
- The source site is `https://itcebvba.sharepoint.com/sites/ITCE`. Match the library by the exact URL segment `Gedeelde%20%20documenten` with **two spaces**. The destination site is `https://lubon2.sharepoint.com/sites/testmove`.
- At 20:38 UTC on 2026-12-14 the current-only rehearsal `42c37022-dac2-40ff-b427-4b0463d6fa31` to **ITCE - Gedeelde documenten** showed 315,565 creations, zero updates, 4 skipped, 18 conflicts and 2,095 failures. The 83 reconciled sealed reports account for 313,843 creations and 821,983,589,690 bytes, including 288,014 metadata-only outcomes. Check new closures from zero-based report 83 onwards. A OneNote section still in the open report failed the staged size check. At 12:24 the SWA owner action continued only remaining work. An isolated unacknowledged OneNote index was excluded as DispatchUnconfirmed. Keep the two reserved import slots for six unresolved files. Five initially locked OneNote sections reached their final locations after bounded waits. A later section with a 503 followed by a 423 remained closed. The first 60 sections with a 330-second pre-move wait reached the final directory with verified 1.0 metadata baselines. Fifteen required one or two further lock deferrals. One candidate notebook has six confirmed sections and two indexes, including three of those locked sections. All 14 IDs, paths and source ETags across three user test notebooks also matched the earlier enumeration. 13 have a confirmed destination baseline. The user has links for client testing. Whole-notebook readability remains unconfirmed. Keep watching both files and bytes per hour for small mail files. Check [the published SWA](https://proud-grass-031bde403.3.azurestaticapps.net) again before taking action.
- The UI returned five libraries on each side and passed both access checks. **ITCE - Gedeeld - Eindtest** is a distinct, existing library. It was selected without submission. The operator permits switching only once reliability has been demonstrated. Source interruptions and live history validation remain open. Do not assume the target is empty. Do not run competing copies.
- The approved plan starts with the current versions and follows with complete applicable histories in the same library. Only an unchanged, verified SPMove baseline may qualify for conditional replacement. Preserve external changes and prior failures. Investigate aggregate failure patterns and prevent recurrence on new work. Never relaunch failed documents. Do not infer completion of a history pass from a current-only run.
- Use the published controls to adjust rates. Current settings are two downloads and ten uploads. Four simultaneous downloads had repeated source disconnections on large videos. Keep the operator's metadata assurance choice. No independent content downloads on the target. Track the full trailing hour and whole job, plus confirmed SharePoint service time. One withheld status fault and one unacknowledged submission each consume an admission slot. The temporary reservation of one 2,048 MB import Worker ended at 09:56 UTC on December 14. The app returned to zero always-ready instances and the original scale limits. Account for the intervening quota event and Worker publication in any comparison.
- The six-stage SWA view reports whole package counts, documents and planned bytes. Its last two columns include imports awaiting a terminal observation and work awaiting publication. A list-number hold defers new target folders until protected ranges are safe. Do not disable the hold to clear a backlog. One missing member in an earlier 249-file service result had a staging folder occupying its planned number. Another failure had no observed overlap. No closed package is eligible for replay.
- Azure CLI reported `AADSTS70043` for management and storage at 18:01 UTC. The operator renewed using `lubaz.ps1` at 20:17 UTC. Pass the instance's explicit `-SubscriptionId` to `publish.ps1` because the default may differ. `RollingUpdate` is active on the test Worker. Keep queue and checkpoint formats compatible across releases. The Worker reported 11 healthy triggers at 16:50 UTC on December 14. Partial mail groups of 180–227 can share the first source listing with 180 eligible buffered messages. Medium secondary mail imports now have a first status delay of 50–68 seconds. One 185-message group reused the prior complete observation in 0.05 seconds. At 16:46 the planner completed 66 larger target probes in 300 requests for 15,522 absence hints. Check `precedingRangeReady` and the existing paired folder evidence for live overlap following a filled number range. A different package transferred 249 messages twice after an HTTP 503 at the source check. Only a complete buffered assignment qualifies for reuse on this error once the backoff is published. Two complete packages retained 484 buffered mail bodies during shared pauses, saving 727 repeated reads. The pilot on 90 compressed pages and 90 ordinary pages saved 85.5 percent of the JSON transfer. The first complete mail listings used about 3.27 MB of 22.65 MB per download observation and 1.64 MB of 3.64 MB before admission. Live `mailcheck.shared` saved 23 Graph reads for the first 248 affected messages. The complete package reached its destination after a local shared pause with all 248 carried messages checked again. Measure `sync.planning.largeTarget` on the next Worker. Only a complete listing can replace individual planning checks. The first two full post-download observations in the 22,837-item mail parent each matched 249 items in 23 reads. The first waiting paths led to verified new 396 MB and 212 MB files. One Word template changed size before transfer. The existing metadata diagnosis enabled future `.dotx` checks. A local backoff is now checked before the durable dispatch intent. After a shared pause, both affected groups of 151 and 249 files closed with all members created. Several other source and target 503 responses occurred. A five-minute admission hold now follows the stored shared deadline even if a 503 flag clears between coordinator samples. Check `singleLaneReads` and `verifyFault` for single-lane progress, `publicationPause`, `publicationRamp` and fresh progress above `publicationFloor`. Do not retry a terminated package. Six Azure transfer lanes are enabled only for eligible groups of 228 to 249 small mail items. Worker `db9e88a` returned 11 triggers and the SWA CLI confirmed publication of `index-BEYdc-Bj.js` in the test group. Verify the aggregate cause summary in the browser after the next refresh. Keep the two separate feature branches out of the running deployment. The SWA, application sessions and Worker authenticate separately. The user forbids any changes to the source, grants or role activation, including PIM. Restrict deployments to `2026-12-testspmove-rg`.

## Earlier setup record from 2026-12-12

### Original checkpoint

The user is upgrading their environment and requested this document for another session. Work in `/spmove`, branch `feat/copy-entire-library`. The original library implementation commit was **`f6213ce` — Add whole-library previews and safe new-file execution**. The working tree was clean before this documentation change. Do not restart implementation or tenant setup from scratch.

**Update after resuming:** Both library components were published by the operator. The revised Worker was published on 2026-12-12 at 08:54 UTC. See [effective site permissions](prompts/conversations/2026-12-12-owner-check.md). Resume with authenticated library lookup, then review a capped preview. The target library already has three root items. Do not republish based on the historical commands below.

The active OpenSpec change is `copy-entire-library`: **4/13 tasks checked** (1.1, 1.2, 2.1, 2.2). Execution code exists for an approved first release, but broader execution, append, source-immutability, folder-fidelity and live-pilot tasks remain open. Do not mark the change complete or archive it.

## Working agreement and instructions

- Communicate in Dutch. The operator handles authentication and tenant setup. The current task allows the assistant to publish tested changes within `2026-12-testspmove-rg` and operate the rehearsal through the published SWA. Confirm the scope in the current conversation.
- Never modify the source, grant permissions, activate PIM, rotate secrets, repeat tenant setup or push commits. Do not assume any previously approved site grant may be repeated.
- Read the current `~/.agents/AGENTS.md` and applicable instruction sources after the upgrade. Previously this resolved to `/home/vscode/dotfiles/instructions/AGENTS.md`, loading `my-agent-instructions/AGENTS.md`. There was no project `PROJECT_STANDARDS.md` snapshot.
- Use `openspec-apply-change` for continued implementation. Read the current CLI apply context and project artifacts. Commit authorized repository changes locally; never push or merge without instruction. Preserve unrelated work. Do not spawn agents unless explicitly requested or required by applicable instructions.
- Keep tokens, authorization codes, cookies, client secrets, SAS URLs and hashes out of chat, logs, screenshots and repository files. A prior user message contained a temporary authorization code; do not copy, open or replay it. Ask only for sanitized errors or metadata.
- Source files are strictly read-only, even for identities capable of writing. Keep all token acquisition and caching server-side. Preserve SWA route authorization, the protected linked backend, enrolled-operator checks and site ownership checks.

The shared instruction repository's Azure catalog routing was corrected in its own commit `2b3d795` earlier in this conversation. Entra work must route to the existing PreDeploy/PostDeploy standards; do not replace these phases with ad hoc scripts. That external instruction-repository commit is separate from `/spmove`.

## Environment identifiers (non-secret)

| Item | Value |
| --- | --- |
| Instance | `devtestspmove` |
| Source tenant | `c49ed456-5b96-40d7-b0a9-018e2e631e07` |
| Source app client ID | `fd9a70f7-1ecb-4d55-a3da-222b45d9099b` |
| Source application object ID | `0004f664-1803-44ee-8205-3d1376f2523c` |
| Source service principal | `4e60467f-5758-4227-a987-d7939ac21615` |
| Destination tenant | `4d47c882-a02f-47b6-9335-89ea4dd168e8` |
| Destination delegated app client ID | `89043e56-b073-4bda-9271-fe65fa5c485b` |
| Destination application object ID | `9f845bfb-4bb9-435d-8ee4-c8a0ad5c068c` |
| Worker managed identity client ID | `baf970ad-9a6c-4af1-9245-5aee6a52cbc3` |
| Worker managed identity principal ID | `e918fb48-1600-4c78-9b8c-5062c8d9b14c` |
| Azure subscription | `b36d7c89-0bae-4170-8907-ff075eae1dea` |
| Resource group | `2026-12-testspmove-rg` |
| Function App | `func-spmove-bw2sh6xkibqgm` |
| Static Web App | `swa-spmove-bw2sh6xkibqgm` |
| Website | `https://proud-grass-031bde403.3.azurestaticapps.net` |
| Key Vault | `https://kv-spmove-bw2sh6xkibqgm.vault.azure.net/` |
| Source site used in browser | `https://itcebvba.sharepoint.com/sites/devtestspmove` |
| Destination site used in browser | `https://lubon2.sharepoint.com/sites/testmove` |
| Last selected libraries | Source `Documenten`; destination `SPMove-Versieproef` |

Authoritative tracked instance data: [predeploy.json](../../infra/instances/devtestspmove/predeploy.json) and [deployment.json](../../infra/instances/devtestspmove/deployment.json). Paths from this handoff use `../../` to reach the repository root.

## Authentication and setup already established

Keep website identity, delegated setup and unattended execution separate:

1. Built-in SWA login identifies the website operator. `luc@cxndev.be` is enrolled with `migrationoperator`, `authenticated`, `anonymous`; SWA user ID is `419b78aee101424cac03db17a4c369ec`. Both ARM user inventory and browser `/.auth/me` confirmed this. No new invitation was needed.
2. Separate delegated source and destination setup sessions use their respective existing app registrations to verify ownership and manage site grants. They can use different tenant accounts and do not replace the SWA operator session.
3. Unattended execution uses source app-only `client_credentials` and the destination managed identity. The working single-document PoC is commit `f570fb4`. Its source token acquisition remains the basis of the library reader; optional current-only inventory was added later.

The browser has a website session plus an independent source setup session and destination setup session. The source and destination setup accounts can differ from the website account.

Each delegated registration declares Graph `Sites.FullControl.All` and `User.Read`, plus SharePoint `AllSites.FullControl`. Source additionally has Graph application `Sites.Selected`. Destination unattended Graph/SharePoint `Sites.Selected` roles belong to the managed identity. Consent is owned by tenant administrators.

Existing setup entrypoint: `infra/scripts/entra.ps1 -Phase PreDeploy|PostDeploy -Instance devtestspmove -Side Source|Destination`. Both sides' phases have been run. The user's `cnnct-mggraph.ps1` helper connects through `Connect-MgGraph -AccessToken`; its context can be `UserProvidedAccessToken` with no TenantId. Do not require `AuthType=Delegated`. The scripts reuse the context and read `/organization` to establish the tenant when necessary.

Callback repair commit **`f357486`** replaced an external redirect directly to the protected API with an isolated static landing page. Both new **Web** redirect URIs were added and verified by the operator through PostDeploy:

- Source: `https://proud-grass-031bde403.3.azurestaticapps.net/auth/source/callback`
- Destination: `https://proud-grass-031bde403.3.azurestaticapps.net/auth/destination/callback`

The static page receives only code/state via URL fragment, removes it immediately and makes a same-origin POST to `/api/operator/session/{side}/callback`. The API still requires the SWA role, enrolled operator and exact Origin, plus one-time owner/side/tenant/client/expiry/MSAL validations. Access/refresh tokens, credentials and PKCE verifier stay server-side. No frontend MSAL/token cache or token diagnostics were copied from the comparison project `cxnmsp/cxnmsp-panel`.

The earlier direct callback returned platform HTML 401; its precise platform rejection was not conclusively traced. After the repair, both components were published successfully (Worker reported Running on 2026-12-11 at 22:42 UTC), and the browser reached source/destination library selection. Do not return to speculation about a missing SWA invitation or repeat app setup without new evidence.

## Secrets and deployment state

- Named secure inputs: `SPMOVE_SOURCE_CLIENT_SECRET`, `SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET`.
- Function settings: `SOURCE_CLIENT_SECRET`, `DESTINATION_DELEGATED_CLIENT_SECRET`; both use versionless Key Vault references to `source-client-secret` and `destination-delegated-client-secret`.
- Credential generation is an explicit PreDeploy `-CreateClientSecret` action. Ordinary phase calls do not issue credentials. Source issuance preserves earlier credentials and guards duplicates; destination first-credential issuance is guarded too. Never repeat issuance merely because an environment variable is absent after the upgrade.
- Bicep is the sole vault writer through the existing `deploy.ps1 -DeploySecrets` route. The single switch requires all declared inputs through named environment variables or masked prompts; ordinary deployment leaves secrets alone. Do not introduce `az keyvault secret set` or a separate secret-delivery path.
- The operator ran deployment `spmove-20261211-071432` with DeploySecrets. It completed but both exact input-to-store hash readbacks were **unverified**, not mismatched. Subsequent metadata reads confirmed both secrets enabled, and both Function reference statuses were **Resolved**. This proves retrieval, not literal hash equality or all current OAuth operations.
- Public vault access is disabled. Do not change networking/RBAC or activate PIM to verify secret values. Never dump environment values or hashes. The latest library change needs **no new Entra phase, credential or Bicep deployment**.

## Historical implementation and original limitation

The user requested whole-library controls after seeing the old filename field. They explicitly approved: **new-file copying first, skip existing files only on verified equality, preserve other existing files as conflicts**. See [the recorded request/approval](prompts/conversations/2026-12-11-library-ui.md).

Microsoft documents that the Migration API replaces an existing file and its history on resubmission. Safe incremental append is therefore disabled pending a preservation-safe implementation and live proof. Do not silently restore overwrite behavior or claim task 3.4 complete.

Implemented in `f6213ce`:

- Whole-library default, full history/current-only, optional positive document cap, asynchronous preview and explicit confirmation; single-file PoC remains selectable.
- Deterministic paged source tree/selected revision metadata, immutable IDs/paths/ETags/mode/limit, selected counts and bytes, destination version compatibility. Preview makes no SharePoint writes.
- Confirm by private job UUID only; recheck original operator, both owners, grants and destination settings. Parent library lease plus conditional destination reservation; new single-file submissions participate too.
- Deterministic per-document children reuse the existing import, author mapping, staged snapshots and readback. A verified new file is moved from a unique temporary folder into its final relative path using conflict=fail and verified staging ETag, then fully verified again. Lost move acknowledgements reconcile by GUID/evidence.
- Existing copies skip only with a matching private verified baseline and unchanged source/destination markers. Other existing targets remain conflicts. Current-only stages one payload with native destination numbering while retaining the source label privately.
- Best-effort compatible primitive new-folder fields and explicit hidden `_ColorHex` reads; unavailable/incompatible fields warn and sibling work continues. Different existing folder values are preserved. Complex-field conversion and existing-folder recoloring remain incomplete.
- Aggregate owner-only reports, private file details, counts and written MB/GB derived once from durable outcomes, child-aware cleanup. Stale checkpoint ETags and known lease-loss guards prevent old workers from overwriting newer progress. Uncertain acknowledged imports are polled, never resubmitted; an uncertain child stops the parent and retains its reservation.

Important code: `api-ui/library_inventory.py`, `library_job.py`, `folder_metadata.py`, `operator_api.py`, `job_worker.py`, `trial_import.py`, `migration_manifest.py`, `version_comparison.py`; `frontend/src/App.vue` and `library-form.ts`. The publisher copies all `api-ui/*.py`, so the new modules are included automatically.

## Historical validation before the live rehearsal

Latest local result: **80 Python tests, 8 Node tests, TypeScript/Vite production build, OpenSpec validation and whitespace checks passed**. Tenant responses were synthetic. No live library import, move/collision/history-fidelity, folder-color or cleanup acceptance was performed by the agent. New execution code must be piloted before claiming completion. The earlier single-document PoC's successful six-version/audit/restart trial is not proof of the new library move path.

Previous test environment used Python 3.12 at `/tmp/spmove-copy-venv/bin/python`, with `PYTHONPATH` containing `/spmove/api-ui` and `/tmp/spmove-publish-QKA9Es62/.python_packages/lib/site-packages`. These temporary paths may disappear during the upgrade: recreate a Python 3.12 environment from `api-ui/requirements.txt` if needed; do not assume dependencies are missing from the deployed package. Node tests were run using `node --test --test-isolation=none --test-reporter=spec tests/auth-callback.test.mjs tests/library-form.test.mjs` from `frontend`; ordinary subprocess-isolated output was unhelpful in the old agent runtime. Build uses `npm run build`.

PSScriptAnalyzer was unavailable; its reproducible environment follow-up is [environment-todo.md](environment-todo.md). The SWA CLI emulator exited before opening a listener in the old agent runtime, so no emulator/browser result was claimed. Discover current tooling after the upgrade. Local Python 3.14 vs deployed 3.12 warnings occurred during publication; `publish.ps1` explicitly packages dependencies for Python 3.12/manylinux and uses `--no-build`. A successful upload is not a functional acceptance test.

Next acceptance: confirm publication, refresh the browser, choose **Volledige bibliotheek**, inspect a small capped preview in the agreed test libraries, then explicitly confirm that job. Verify new-file path/history/audit fidelity after the move, conflicts without replacement, current-only behavior, unchanged-repeat skips, interruption/reconciliation and cleanup. Do not enable incremental append or broad runs on the strength of mocked tests. Failed/indeterminate reservations require investigation; do not delete locks, reset phases or resubmit uncertain imports to make a retry proceed.

## Historical operator commands (already completed)

Use the existing Azure CLI session in destination tenant/subscription. `publish.ps1` verifies context; do not automatically log in or switch it. The user owns execution. Both commands have since succeeded.

```powershell
./infra/scripts/publish.ps1 `
  -FunctionName func-spmove-bw2sh6xkibqgm `
  -ResourceGroup 2026-12-testspmove-rg `
  -Instance devtestspmove `
  -Component Worker
```

After reviewing successful Worker output, give the next command:

```powershell
./infra/scripts/publish.ps1 `
  -FunctionName func-spmove-bw2sh6xkibqgm `
  -ResourceGroup 2026-12-testspmove-rg `
  -Instance devtestspmove `
  -Component Frontend
```

Then reload the website with Ctrl+F5 and start with a small **preview**, not an unreviewed full migration. Request only sanitized visible results; never request a callback URL, token or secret. No publication is authorized for the assistant by this handoff.

## Source documents

- [Operator process](../../process.md)
- [OpenSpec tasks](../../openspec/changes/copy-entire-library/tasks.md), [design](../../openspec/changes/copy-entire-library/design.md), [specification](../../openspec/changes/copy-entire-library/specs/library-copy/spec.md)
- [Library research/limitations](research/library-copy.md), [site-access and credential research](research/site-access.md)
- [App administrator handoff](../../infra/delegated-app-handoff.md)
- [Earlier live PoC evidence](../2026-12-10-main/research/unattended-trial.md)

This document is a continuation aid, not new authorization or a replacement for the current project instructions/specification.
