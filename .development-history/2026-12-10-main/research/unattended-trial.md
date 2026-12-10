# Unattended trial

The linked Function uses Azure Static Web Apps' built-in Entra sign-in. Azure Resource Manager confirmed the enabled Static Web Apps provider with the expected hostname and authentication required on the Function. The deployed frontend returned HTTP 200. Unauthenticated requests to the SWA proxy and direct Function endpoint both returned 401. The operator accepted the account-bound migrationoperator invitation. The app allowlist binds the SWA user ID to the previously verified cxndev tenant, Entra object ID and UPN. Browser requests cannot supply a submitter ID.

An independent job control record simulated losing the acknowledgement of import b669ebcd-5d3c-4430-a311-7e7eae41ab84. It provided the worker with no import ID. A real queue delivery recovered by reading the persisted intent, checking the destination file GUID and comparing the five versions against their original hashes, UTC times, labels and resolved users. The result was verified with zero differences, without submitting another import. This tests a missing acknowledgement on an existing copy, not a process interruption during a new upload.

The same worker confirmed EnableMinorVersions=false and ForceCheckout=false on the destination Documenten library. The source operator's screenshot showed Create major versions. A new isolated destination library SPMove-Versieproef was created with major and minor versions enabled. Its list ID is 75baac06-afde-48ac-9247-1a34b2ace31d. Existing library settings were preserved.

Local tests interrupted an 8 MiB + 4 byte transfer after its first 4 MiB block. The retry requested the remaining range and committed the expected bytes.

The queue worker removed this verified job's private content and manifest blobs including snapshots, then marked its control record cleaned=yes. Independent retention tests checked that active jobs were excluded, fresh failures remained staged and failures reached the cleanup threshold after seven days. The reports remain private.

## Browser submission and draft version

Luc submitted meerdere wijzigers.md from the SWA as job 5f7cd56d-42c2-4b8d-9a83-793ddbb6ae0e. SharePoint import 63dc25ed-03b4-4389-98e7-0a3cfc15b48d finished. The worker read back six versions on SPMove-Versieproef with zero differences in version count, labels, size, content hashes, instants and resolved authors. Graph independently returned the values below. The visible minor version on this specific file was 5.1.

| Version | Original UTC on 2026-12-10 | Size in bytes | Author resolution |
| --- | --- | ---: | --- |
| 1.0 | 22:14:02 | 304 | Mapped to Luc |
| 2.0 | 22:14:20 | 325 | Mapped to Luc |
| 3.0 | 22:14:53 | 345 | Mapped to Luc |
| 4.0 | 22:16:05 | 359 | Original submitter, Luc |
| 5.0 | 22:19:58 | 359 | Original submitter, Luc |
| 5.1 | 22:38:37 | 365 | Original submitter, Luc |

The operator saw both a successful submission and an access error. The job was verified independently. The frontend now clears a recovered polling error and keeps a status-fetch error beside the jobs list. The SWA enforces the invitation role. The API separately checks the enrolled SWA identity, tenant binding and job owner.

The lease regression test delivered the same work to two concurrent handlers and again after dispatch. Only one handler submitted, and the later delivery polled the existing import. The live private queue, lease, readback and staging cleanup were also exercised.

The operator reopened the SWA and confirmed with a screenshot that job 5f7cd56d displayed six verified revisions, zero differences and the expected mapped and fallback labels. The six-revision fixture covers the requested major/minor and two-author scenarios.

Fresh-path restart trial 94f261c8-fb33-4fda-bfef-478f3eb0f02c used the Azure CLI operator as original submitter. The controlled Function App restart occurred after import b31e9854-24af-4de4-9e4b-ae44c372d942 was accepted. The resumed worker verified exactly six revisions with zero differences. Independent Graph readback confirmed 1.0, 2.0 and 3.0 belonged to mapped Luc, and 4.0, 5.0 and 5.1 to this second trial's submitter, a different account. The source app performed only reads, and the per-job repeated source inventory check found no change during staging. This proves single-document import fidelity and recovery under the site-specific fullcontrol grant on testmove. Whole-library migration and production-scale throughput were outside the trial.
