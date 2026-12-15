# Release checks for job controls and selection

The integration branch combines the local `feat/add-job-overview` and `feat/select-library-items` changes. Use [the deployment runbook](../../../infra/README.md#upgrade-an-existing-browser-installation) for the transition. The test installation is still serving the earlier application and its ongoing copy. No new release, policy migration or historical log import has been performed there.

## Test installation preparation

| Area | Verified before cutover | Remaining check |
| --- | --- | --- |
| Destination app | The administrator ran both Entra phases. Both callbacks and the two distinct identity subjects were verified. The administrator reports an account with both application roles. | Verify real sign-ins, role claims and renewal with the legacy destination reference unavailable. |
| SWA identity | Only the dedicated website identity was created and attached. The resource inspection showed no changes to other site fields, the hostname or the linked backend. | The preparation handoff keeps the legacy reference flag. It cannot authorize frontend publication. Review the application-only deployment and backend protection in the change window. |
| File log | The approved Worker assignment uses [table-scoped Storage Table Data Contributor](https://learn.microsoft.com/en-us/azure/storage/tables/assign-azure-role-data-access) on `SpmoveFileLog`. No user or website role was added. | Confirm data-plane operation with the Worker during a newly authorized test. No production table row was inserted for a test. |
| Active migration | The published dashboard remained available. No pause, stop, change of limits, profile update or resubmission was sent to the active job. | Use a separate controlled copy after the current migration and the approved cutover. |

The [Azure What-If preview](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-what-if) of the complete infrastructure included a change from enabled to disabled public vault access. The scoped application preview excludes that resource. Before applying it, compare the effective vault network settings, Function storage and configuration, linked backend authentication, website settings, provider and deployment policy. Confirm that the platform retains the existing host and traffic settings. Check the [static site schema](https://learn.microsoft.com/en-us/azure/templates/microsoft.web/2024-04-01/staticsites) when evaluating provider-managed fields. Avoid using the broad RBAC or secret deployment switches for this upgrade.

The two scoped previews with and without the legacy reference targeted only the Worker settings, linked authentication and the website settings. Azure reported the website settings as unsupported by What-If. Read-only inspection found zero existing website settings and twelve known Function settings. The seven built-in providers besides the linked website had empty registrations. The live preflight succeeded against both actual host identities and the existing link. This does not prove that the new configuration has taken effect.

## Local verification

| Check | Result |
| --- | --- |
| Python | 1,067 tests passed. Repeated with a clean copy of the publish payload, Linux x86-64 binary dependencies and isolated Python 3.12.16. All locked dependency versions matched. The Functions loader registered 12 unique functions including all five queue stages, the role callback and the independent log timer. The complete publication script also ran in an isolated offline copy with real build tools and simulated Azure operations. The built issuer, relay hashes and credential isolation passed. |
| Frontend | 51 tests passed. Vue type checking and the production Vite build passed. |
| Browser | The [Playwright exercise](../../../frontend/tests/browser/job-overview.cjs) used two isolated contexts, the built frontend, real Python routes and in-memory storage. It checked the owner and administrator, late log delivery, pause, resume, stop, settlement, archive, restoration, restricted profiles, account change and loss of access. It also checked the 375-pixel layout. External calls were blocked. |
| Infrastructure | 96 Pester tests passed on the transition branch. They include setup-input isolation during publication and restoration of the calling environment on failure. Bicep lint, build and parameter compilation passed. The separate post-federation change passed 92 Pester tests and Bicep checks. |
| OpenSpec | All four change packages passed strict validation. Validation covers artifact structure. The live checks below remain open. |

The [parent index tests](../../../api-ui/tests/test_job_overview.py) use 121 parent jobs plus either one or 500,000 synthetic child records. Each first page in the personal and administrative views used two index pages, three blob reads and one policy read. Neither view traversed the child records. For healthy and legacy jobs, the [file log timer test](../../../api-ui/tests/test_file_log.py) read two index pages with no separate parent, progress or Table calls. It also covers partition rotation, a lost batch acknowledgement and a package result arriving after the parent summary.

### Local storage and concurrency checks

The packaged Python 3.12 Worker and the actual Azure Blob and Table clients ran against [Azurite](https://learn.microsoft.com/en-us/azure/storage/common/storage-install-azurite) 3.35.0 using synthetic jobs, loopback endpoints and in-memory storage. The test used the Blob service API version `2024-11-04`. The Azure installation, tenant roles and current copy were untouched.

- The first table transaction committed and then the test discarded its response. The next timer run replayed 100 rows and wrote the remaining 21. A further idle run made no new transaction. Both authorized users saw 121 unique rows across pages of 50, 50 and 21. Earlier jobs had no rows. The original parent and copy checkpoint retained their ETags.
- The owner paused twice with the same request key. The Worker settled the pause and retained its destination claim. The API rejected a stale resume. A fresh resume succeeded. An administrator stopped the job, the Worker released its claim and archive and restore left it stopped.
- Six pairs of concurrent pause and stop requests used the same starting revision and reached the conditional write together. Each pair produced one accepted decision and one stale request. Where the pause won, a new stop at the current revision settled normally. Each accepted action had one audit record.
- A second operator could not read the file log or pause the job. A fresh simulated role assignment removed administrative access from an existing session. Removing the remaining role then blocked the personal view. These checks cover application authorization and storage semantics. Live identity federation, Azure data-plane permissions and SharePoint settlement still need the acceptance steps below.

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

## Remaining acceptance

1. Follow [the handoff](../../../infra/delegated-app-handoff.md) during an approved window. Validate both [managed identity bindings](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom?tabs=aad%2Cfunction) and the [function-based roles callback](https://learn.microsoft.com/en-us/azure/static-web-apps/assign-roles-microsoft-graph). The latter is documented as preview.
2. Complete task 6.2 with two actual operators, an administrator and an unassigned account. Check account changes and fresh sign-in after removal, direct backend denial and both delegated sign-ins. Have the administrator perform any identity changes. Record only outcomes and times. Never capture authentication payloads.
3. Task 6.3 is prepared separately in `feat/retire-destination-secret` with the deployment changes introduced in `8e612b7` and the matching application code in `52e7657`. The two release lines share the subsequent publication safeguards. Review the source-only deployment changes against the accepted release after task 6.2 passes. No credential deletion is part of that change.
4. For task 6.4, compare the same authorized live workload with and without a concurrent administrator viewer. Record the one-hour and whole-job rates, counts, throttling and settlement. Test stop, archive and restoration only on the dedicated test job. Do not reuse the running migration for that acceptance check.
