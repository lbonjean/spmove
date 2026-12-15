# Session handoff — SPMove

## Resume the ITCE rehearsal

Check the published SWA and the current conversation before taking any action. Work in `/spmove` on `feat/copy-entire-library` with the active OpenSpec change `copy-entire-library`. Consult [the latest measurements](research/library-copy.md) and [the acceptance checklist](../../openspec/changes/copy-entire-library/tasks.md). The earlier setup record below predates the queue implementation and the live run.

- Use the persistent Belgian Playwright profile with the published SWA. Select the matching existing account if available. The user completes authentication and MFA. Do not copy tokens, cookies, callback URLs, credentials or sensitive file data into output or version control.
- The source site is `https://itcebvba.sharepoint.com/sites/ITCE`. Match the library by the exact URL segment `Gedeelde%20%20documenten` with **two spaces**. The destination site is `https://lubon2.sharepoint.com/sites/testmove`.
- At 05:44 UTC on 2026-12-15 the current-only rehearsal `42c37022-dac2-40ff-b427-4b0463d6fa31` to **ITCE - Gedeelde documenten** showed 443,297 creations, 832.326 GB, zero updates, 4 skipped, 18 conflicts and 2,116 failures. The 109 reconciled immutable reports account for 441,657 creations and 832,153,342,059 bytes, including 415,828 metadata-only outcomes. Check new closures from zero-based report 109 onwards. Check [the published SWA](https://proud-grass-031bde403.3.azurestaticapps.net) again before taking action.
- The UI returned five libraries on each side and passed both access checks. **ITCE - Gedeeld - Eindtest** is a distinct, existing library. It was selected without submission. The operator permits switching only once reliability has been demonstrated. Source interruptions and live history validation remain open. Do not assume the target is empty. Do not run competing copies.
- The approved plan starts with the current versions and follows with complete applicable histories in the same library. Only an unchanged, verified SPMove baseline may qualify for conditional replacement. Preserve external changes and prior failures. Investigate aggregate failure patterns and prevent recurrence on new work. Never relaunch failed documents. Do not infer completion of a history pass from a current-only run.
- At 12:24 UTC the SWA owner continued only remaining work. An unacknowledged OneNote index was excluded as DispatchUnconfirmed. Keep the two reserved import slots for six unresolved files. Never retry a stopped service ID or an uncertain dispatch. A prior staging folder occupied a planned list item number. Keep the list-number hold and all paired reservation checks.
- Three notebooks have been shared with the user for testing. Thirteen of 14 components had a confirmed destination baseline. The first 60 sections with a 330-second pre-move wait passed. Later size mismatches remain closed. The first three measured discrepancies were 76,822 to 80,530, 16,451 to 12,844 and 3,156,388 to 2,453,502 bytes. In each case JobEnd and the source agreed, but the staging observation differed before the first move. Five more sections at 04:24–04:25 UTC on 2026-12-15 had just one visible revision each, with the same discrepancy on version 1.0. Compare only fresh numeric observations with the normal staging check. Never revisit closed items. Never infer readability or waive a check from JobEnd alone. See the [measurements](research/library-copy.md).
- The former preview completed version inventory for only 54,272 of the original 549,467 documents. Of those, 456 had multiple versions. The current pass keeps one selected revision per document. A later history pass still needs fresh source version listings. Baselines and closed-file exclusions protect work that must stay untouched.
- Use the published controls to adjust rates. Keep the current two downloads and ten uploads unless new evidence justifies a change. Four simultaneous downloads had repeated source disconnections on large videos. Honor the operator's metadata assurance choice. No independent target content downloads. Compare whole-job and hourly rates and the union of completed SharePoint intervals. The temporary single import reservation ended at 22:40:02 UTC. Always-ready capacity is back to zero.
- Use `lubaz.ps1` for user-managed Azure sign-in when required. Never print tokens or run an interactive sign-in on the user's behalf. Use the instance's explicit `-SubscriptionId` with `publish.ps1`. Restrict compatible rolling deployments to `2026-12-testspmove-rg`. No source changes, grants or role activation, including PIM. The SWA, application sessions and Worker authenticate separately.
- Published Worker `b5fa0b1` returned 11 running triggers at 05:22:30 UTC on 2026-12-15. Frontend `index-BEYdc-Bj.js` and its aggregate cause summary were verified in Playwright. The subsequent two uploads failed with HTTP 502 and the deployed files were rechecked. Leave the live rehearsal running without updates. The private file log table and its single Worker assignment exist separately. No operator data was migrated. Check new packages for `mailcheck.refreshed`, `mailcheck.shared`, `sourcecheck.matched`, `inventoryProbesAvoided`, `mailReviews`, `snapshotReadsSaved`, `xmlserial`, `xmlparallel`, `evidenceoverlap`, `serviceReport.sectionBytes`, `serviceReport.firstSectionBytes` and whether the temporary mail buffer was consumed after quota advice. Do not treat aggregate causes as per-file evidence.
- Continue the combined production review locally, including owner-only file log access and pause controls. Local `feat/select-library-items` at `6ddb8f9` restricts whole-folder observations. Local `feat/add-job-overview` at `b4f8a7b` still requires authorized multi-user checks before replacing any identity settings or retiring the destination secret. The combined local test branch `feat/integrate-job-overview-and-selection` at `17aab0f` passed 1,081 backend and 48 frontend tests, the production build, four strict changes and a two-context browser rehearsal. No live cutover, job stop, role or tenant change was made for these branches.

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
