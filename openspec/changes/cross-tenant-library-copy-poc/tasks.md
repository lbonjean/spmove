# Tasks

## 1. Provision the two-tenant trial

- [x] 1.1 Implement PreDeploy in infra/scripts/entra.ps1, with explicit tenant contexts, source app and service principal, consent and source-site read grant. Verify wrong-tenant rejection and a repeat run with unchanged IDs and credentials.
- [x] 1.2 Implement Bicep and deploy.ps1 for the SWA, Function, managed identity, storage and Key Vault. Validate tenant-bound handoffs, build Bicep and confirm the worker can reach its private resources.
- [x] 1.3 Implement PostDeploy for the deployed identity and any required redirect URLs. Document operator permissions, named secret inputs, phase order and teardown. Parse and lint scripts and verify effective API-specific destination site grants without tenant-wide runtime permissions.

## 2. Prove import fidelity under the actual permissions

- [x] 2.1 Read the fixture with the source app and secret. Record version labels, instants, author IDs and hashes, including minor and current revisions. Compare the inventory with the known source document.
- [x] 2.2 Implement the conversion table and persist per-version resolutions. Exercise mapped, missing, deleted and transiently unreachable accounts and verify the submitter fallback and report entries.
- [x] 2.3 Build the staged content and manifest package and submit it with the managed identity into a fresh trial path. Record the import ID or the exact denied operation using sanitized diagnostics.
- [x] 2.4 Read the imported versions back and compare count, hashes, labels, UTC instants and resolved users with the inventory. Record any mismatch before building out the job flow.

## 3. Deliver unattended execution

- [x] 3.1 Implement authorized URL and library selection, preflight and job submission from the SWA. Verify rejection of forged submitter IDs, foreign sites, missing grants and an unresolved fallback user.
- [x] 3.2 Implement queue processing, private blob metadata and checkpointed transfers. Interrupt a large transfer and deliver duplicate messages to two workers. Verify resumption and at most one active document per job.
- [x] 3.3 Persist import intent and outcome, reconcile interrupted submissions and expose progress and substitution reports only to authorized users. Test loss of the acknowledgement and check the destination for duplicate revisions.
- [x] 3.4 Apply staged-data cleanup and bounded retention. Verify verified jobs release their blobs and snapshots, failed jobs retain diagnostics for the configured interval and reports contain no credentials.

## 4. Run the operator acceptance trial

- [x] 4.1 With the supplied URLs, run the three-revision, two-author fixture through the normal UI, close the browser and reopen the job after sign-in. Deliver a per-version comparison and confirm the unmapped author resolves to the original submitter.
- [x] 4.2 Repeat on a fresh trial path with a worker interruption. Confirm recovery, exact destination version count and an intact source. Document the effective site grant and any limitation demonstrated by the trial.
