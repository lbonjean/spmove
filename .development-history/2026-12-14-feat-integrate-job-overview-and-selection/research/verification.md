# Release checks for job controls and selection

The integration branch combines the local `feat/add-job-overview` and `feat/select-library-items` changes. Use [the deployment runbook](../../../infra/README.md#upgrade-an-existing-browser-installation) for the transition.

## Test installation cutover on 15 December 2026

All times are UTC. The tests below used the authorized test installation. No source change, permission assignment, PIM activation, historical file log import or job action was part of this cutover.

| Check | Evidence |
| --- | --- |
| Preparation | The site identity and table-scoped Worker role on `SpmoveFileLog` were already in place. The former migration finished before cutover. All six work queues were empty. No active import or lease was observed. |
| Scope | A full [What-If preview](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-what-if) would also have changed vault network access. The application-only deployments targeted the two settings collections and linked backend authentication. What-If reported the SWA settings as unsupported. Direct readback checked the live values. |
| Worker and website | The 19:00 preparation preserved the destination reference for old code. The policy conversion retained the operator defaults. The new Worker registered 12 functions, including five transfer stages and the file-log timer. The 19:04 configuration removed the legacy destination setting. Production HTML, JavaScript, CSS and both relay assets matched the published build at 19:06. Neither the old credential nor the vault entry was deleted. |
| Login | The initial SWA callback failed. The destination administrator repeated PostDeploy with the [hybrid sign-in](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow#request-an-id-token-as-well-or-hybrid-flow) ID-token correction. At 19:14 the real site returned both roles to one user. Both job views returned six records including the previous copy. The two delegated sign-ins succeeded and library discovery returned 200 at 19:15. |
| Controls and selection | The policy enabled profiles. Library discovery, counts, profiles and browsing returned 200. ARM string conversion had produced a capitalized boolean, which the Worker correctly treated as disabled. After the 19:20 deployment, exact lowercase readback succeeded. At 19:22 both views returned eligible archive actions on repeated requests. The completed migration remained in review because four results were unconfirmed and two slots withheld. No historical file log appeared for it. |
| Access boundary | The linked identity, source Key Vault resolution and absence of the legacy destination setting were verified. Direct anonymous calls to the Function jobs route and roles endpoint returned 401. Anonymous SWA administration returned 401 and the public role callback returned 404. Azure MCP Best Practices was unavailable. The [SWA identity guide](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom) and [linked backend guide](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own) were consulted on 15 December. |

## Destination selection on 15 December 2026

The [destination location change](../../../openspec/changes/choose-destination-folder/tasks.md) uses the existing delegated destination login. The [Graph library operation](https://learn.microsoft.com/en-us/graph/api/list-create?view=graph-rest-1.0) is restricted to the document library template. The [folder operation](https://learn.microsoft.com/en-us/graph/api/driveitem-post-children?view=graph-rest-1.0) takes a verified parent and a single name. No new Entra settings or permissions were required.

| Check | Result |
| --- | --- |
| Local acceptance | 1,094 Python and 54 frontend tests passed. Type checking and the production build passed. Both [browser tests](../../../frontend/tests/browser/) ran with synthetic data. A two-version file resumed under a nested folder and caused one conditional move. A test exposed a missing package-level location check. The Worker now rejects mismatches before dispatch or publication, including when a package resumes. |
| Packaging | Core Tools warned about the local Python version. A separate isolated Python 3.12.16 import of the publish layout matched all 24 pinned package versions and registered 15 functions. |
| Publication | The compatible Worker was published before the SWA. All 11 tested files, including the lazy-loaded components and authentication callbacks, matched the production build byte for byte. Anonymous POSTs to the three destination functions returned 401 through the SWA and on the direct Function host. |
| Approved test objects | Through the published SWA in Playwright, a verified operator created one document library and one child folder. Each operation returned 201. The SharePoint URL omitted the hyphen and retained two adjacent spaces. After a reload, library discovery returned one additional library. The root contained one selectable folder. Its ID matched the creation response and opening the child returned no subfolders or continuation. The operator chose the folder again. |
| Final readback | After the Worker update in `26e5011`, all 15 functions were present and both job views returned six records. In the published form, the saved library and folder IDs still matched and both folder listings succeeded. All six work queues were empty and no job had an active lease. |
| Boundaries | No source writes, new grants, role activation, copy submissions, job controls, historic log migration or live file transfers were part of this test. The browser only lists folders. An empty folder listing alone does not count documents. Existing reservations, version history and review decisions remain untouched. |

## Local verification

| Check | Result |
| --- | --- |
| Python | 1,067 tests passed. Repeated with a clean copy of the publish payload, Linux x86-64 binary dependencies and isolated Python 3.12.16. All locked dependency versions matched. The Functions loader registered 12 unique functions including all five queue stages, the role callback and the independent log timer. The complete publication script also ran in an isolated offline copy with real build tools and simulated Azure operations. The built issuer, relay hashes and credential isolation passed. |
| Frontend | 51 tests passed. Vue type checking and the production Vite build passed. |
| Browser | The [Playwright exercise](../../../frontend/tests/browser/job-overview.cjs) used two isolated contexts, the built frontend, real Python routes and in-memory storage. It checked the owner and administrator, late log delivery, pause, resume, stop, settlement, archive, restoration, restricted profiles, account change and loss of access. It also checked the 375-pixel layout. External calls were blocked. |
| Infrastructure | 99 Pester tests passed on the transition branch. They include setup-input isolation during publication and restoration of the calling environment on failure. Bicep lint, build and parameter compilation passed. The separate post-federation change passed 95 Pester tests and Bicep checks. |
| OpenSpec | All four change packages passed strict validation. Validation covers artifact structure. The remaining live checks are listed below. |

The [parent index tests](../../../api-ui/tests/test_job_overview.py) use 121 parent jobs plus either one or 500,000 synthetic child records. Each first page in the personal and administrative views used two index pages, three blob reads and one policy read. Neither view traversed the child records. For healthy and legacy jobs, the [file log timer test](../../../api-ui/tests/test_file_log.py) read two index pages with no separate parent, progress or Table calls. It also covers partition rotation, a lost batch acknowledgement and a package result arriving after the parent summary.

### Local storage and concurrency checks

The packaged Python 3.12 Worker and the actual Azure Blob and Table clients ran against [Azurite](https://learn.microsoft.com/en-us/azure/storage/common/storage-install-azurite) 3.35.0 using synthetic jobs, loopback endpoints and in-memory storage. The test used the Blob service API version `2024-11-04`. The Azure installation, tenant roles and current copy were untouched.

- The first table transaction committed and then the test discarded its response. The next timer run replayed 100 rows and wrote the remaining 21. A further idle run made no new transaction. Both authorized users saw 121 unique rows across pages of 50, 50 and 21. Earlier jobs had no rows. The original parent and copy checkpoint retained their ETags.
- The owner paused twice with the same request key. The Worker settled the pause and retained its destination claim. The API rejected a stale resume. A fresh resume succeeded. An administrator stopped the job, the Worker released its claim and archive and restore left it stopped.
- Six pairs of concurrent pause and stop requests used the same starting revision and reached the conditional write together. Each pair produced one accepted decision and one stale request. Where the pause won, a new stop at the current revision settled normally. Each accepted action had one audit record.
- A second operator could not read the file log or pause the job. A fresh simulated role assignment removed administrative access from an existing session. Removing the remaining role then blocked the personal view. These checks cover application authorization and storage semantics. Additional identities, live data-plane permissions and SharePoint settlement require separate acceptance.

### Local overhead measurement

One in-memory run used 120 parents and 500,000 synthetic child records. A 25-job administrator page took a median 4.77 ms and a 95th percentile of 5.90 ms over 100 refreshes. The copy comparison used 384 blocks of 256 KiB (96 MiB total), the real encryption and transport checksum code, an in-memory sink and one concurrent administrator page refresh per measured pass. After warm-up, twelve runs per condition alternated in baseline, refresh, refresh, baseline order.

| Workload | Median time | Payload rate |
| --- | --- | --- |
| Local staging | 0.3216 s | 313.05 MB/s |
| Local staging with an administrator refresh | 0.3212 s | 313.39 MB/s |

The 0.11% difference is within measurement noise. This excludes SharePoint, storage network requests, Function scheduling and throttling. It cannot predict live GB per hour.

## Decisions for the next copy

- The owner can pause and resume. A pause drains accepted imports and retains the claim and checkpoint. The administrator sees installation-wide job details and file logs, with stop and archive controls. Delegated sessions and private credentials remain isolated.
- New library jobs carry a file log marker. A confirmed [SharePoint import result](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-job-progress-api-reference) can make a metadata discrepancy advisory for a new file under import trust. The checks still protect an existing destination, ambiguous or partial results and changed identities. No automatic repair follows an advisory.
- One Table partition per job and one row key per stable source item make projection repeatable. A failed projection leaves import processing alone. Existing jobs and previously closed failures have no historical backfill.

## Settled reviews in the shared archive

Task 5.5 distinguishes an active submission from a reservation kept after SharePoint issued a matching `JobEnd`. A terminal review can be hidden when all its retained packages have distinct, matched end events and no recovery work. Both the index refresh and the archive action check the evidence. An absent, inconsistent or ambiguous receipt leaves the review visible. Restoring a previously archived review remains possible if the receipt expires.

The local two-viewer Playwright test reads the counters once, archives from the owner's small-screen view and restores from the administrator's view. The warning survives. The Worker tests check that the claim, pending references, package, parent and outcome stay intact. They also cover missing submissions, stale revisions, cross-owner access, malformed responses, duplicate end events and previously indexed reviews. These tests use synthetic jobs. They do not change a live job.

The 16 December test release passed 1,126 Worker tests, 55 frontend tests, both browser scenarios and strict validation of all six active changes. The test Worker reported 15 functions and the published SWA assets matched the build. Both protected overview routes rejected unauthenticated reads. The existing session showed the archive action. One read through the Worker returned eight distinct files, 36 creations, zero errors and one warning. A local comparison with the saved package reproduced the former rejection and accepted those totals with the new rule. Both reviews remained visible, and the original reservation, job revision and placement counters stayed unchanged. No live archive, restore, retry or placement was performed.

## Release of a reviewed destination

The follow-up change `release-reviewed-destination` adds a separate owner decision after archive. The test Worker reported 15 functions. All 1,132 Python and 56 frontend tests passed. Two local Playwright scenarios checked the owner and administrator views, cancellation, confirmation, release visibility, restoration and an explicit folder retry with the entered name preserved. The published JavaScript and stylesheet matched the tested build, including the folder picker. Both anonymous overview requests were denied.

The owner separately approved one test release. To preserve the active browser selection, the signed-in Azure user's object ID and tenant were matched to the original submitter and the tested job control operation ran locally against the test installation. The permanent decision and conditional release were verified against the audit, original assignment records and refreshed overview. No other reservation, historical outcome, SharePoint file or permission was changed. The button was exercised only with local test jobs.

## Remaining acceptance

1. Keep the approved [handoff](../../../infra/delegated-app-handoff.md) for future deployments. The [function-based roles callback](https://learn.microsoft.com/en-us/azure/static-web-apps/assign-roles-microsoft-graph) is documented as preview. Verify silent destination renewal without the old secret and check access from a fresh session after an authorized role change.
2. Complete task 6.2 with two actual operators, an administrator and an unassigned account. Check account changes and fresh sign-in after removal, direct backend denial and both delegated sign-ins. Have the administrator perform any identity changes. Record only outcomes and times. Never capture authentication payloads.
3. Task 6.3 is prepared separately in `feat/retire-destination-secret` with the deployment changes introduced in `8e612b7` and the matching application code in `52e7657`. The two release lines share the subsequent publication safeguards. Review the source-only deployment changes against the accepted release after task 6.2 passes. No credential deletion is part of that change.
4. For task 6.4, compare the same authorized live workload with and without a concurrent administrator viewer. Record the one-hour and whole-job rates, counts, throttling and settlement. Test stop, archive and restoration only on the dedicated test job. Do not reuse the completed migration for that acceptance check.
