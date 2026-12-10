# Design

## Context

The repository has no application implementation. The trial uses two existing SharePoint Online tenants. The operator supplies site or library URLs and identifies a disposable document with known revisions. The destination team describes the Function identity as a site owner. Its effective permission for each API must be measured.

## Goals / Non-Goals

Prove revision fidelity and recovery with a single selected document before committing to a production library migration. Throughput tuning, permission migration, continuous synchronization and overwriting existing documents are outside this trial.

## Decisions

1. **Keep the browser out of the data path.** A destination-authenticated SWA submits work and displays persisted status. The API derives the submitter from trusted identity claims, checks their authorization for the configured pair and resolves URLs only within those tenants and sites. Direct library URLs preselect the library. Source reads use Graph client credentials from the Function. This removes a second interactive login and allows work after sign-out.
2. **Provision each identity in its own tenant.** A readable PowerShell 7 operator script at `infra/scripts/entra.ps1` runs PreDeploy and PostDeploy against explicit tenant IDs using existing Graph contexts. PreDeploy creates or reuses the required app and service principal and configures consent with an authorized operator. A deliberate credential setup supplies the source secret securely to Key Vault. Routine runs neither issue nor rotate it. Bicep through `infra/scripts/deploy.ps1` provisions SWA, Function, managed identity, private staging, queue, job storage, Key Vault and scoped Azure roles. Track only non-secret handoffs under `infra/instances/<instance>/`. PostDeploy uses the deployed principal ID to verify or establish the API-specific Selected permission and explicit site role. Check the SharePoint resource for import and Graph separately where used. Azure RBAC and site ownership alone do not prove the import call will succeed.
3. **Stage resumable document work.** Queue messages carry job and work identifiers. Durable job state owns the active document, expected revisions and progress. Conditional state updates and a renewable claim serialize work across Function instances. Store revision bytes as private blobs with metadata identifying job, source tenant/site/library/item/revision and destination library/path. Stream in bounded chunks and checkpoint transfers. Capture source revision IDs and verify the source has stayed consistent when reading the current revision. On a changed source, report the discrepancy.
4. **Build a SharePoint migration package.** Package every available major and minor revision with its own bytes, label, source timestamp and resolved user reference. Include the required snapshots and separate content and manifest containers. Submit the package under the destination managed identity and monitor the returned import ID. Repeated ordinary uploads would generate new revision metadata. Compare the destination history and content hashes with the source inventory at completion. [Package format](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package) · [Manifest and user references](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-manifest)
5. **Resolve authors before import.** Key the conversion table by source tenant and stable source user identifier. Resolve mapped accounts on the destination site and record the resolved user for each revision. Capture the submitter's verified destination tenant and object ID at submission and resolve their SharePoint identity before accepting the job. A confirmed missing identity uses that submitter. Transient lookup errors use bounded retries. Persist the resolution for replay and report each substitution.
6. **Recover across the import boundary.** Record the destination path and submission intent before dispatch. A retry with a saved import ID polls that job. If the service accepted the request but its ID was lost, reconcile the destination and available import evidence. Leave an indeterminate import available for operator review when its outcome cannot be proven. Blind resubmission could create duplicate revisions.

## Risks / Trade-offs

- A tenant may reject the import operation under the actual site grant. Run the live import early and record the failing API, role and sanitized error. An increase in tenant-wide privilege falls outside the agreed boundary.
- Draft visibility, version limits or account resolution can hide a revision or change its author. Preflight both libraries and compare the expected fixture against source and destination by UTC instant, user identity, label and byte hash.
- A name collision could affect existing content. Use a fresh destination path and fail on an unrelated existing item.
- Staging contains historical document content. Delete temporary packages after verified completion and use bounded retention for failure diagnostics. Keep credentials, SAS URLs and tokens out of queue messages, reports and logs.

## Migration Plan

Deploy an isolated trial instance with the operator scripts. Validate the identities, run the three-revision fixture, interrupt and resume a job, and retain the verification report. For teardown, remove trial-owned Azure resources and grants and coordinate removal of the test copy with the operator. Preserve pre-existing registrations, site grants and content.
