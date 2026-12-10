# Design

## Context

The trial uses a fixed source site ID and one configured site pair. It persists one document's inventory, author resolutions and import intent per job. A library job needs those records for each document. Keep the existing single-file path available during rollout.

## Goals / Non-Goals

Preserve the visible folder tree and the revisions accessible to the execution identity. Use the existing destination library's schema and security configuration. Replicating custom columns, views and unique ACLs requires a separate scope decision.

## Decisions

1. **Register site pairs by immutable IDs.** Resolve approved URLs to tenant, site and drive IDs and bind each operator to permitted pairs. Filter library choices by this binding and recheck on submission. Free-form URLs alone cannot authorize runtime access. Show distinct errors for an unregistered site, an unauthorized pair, a missing grant, and incompatible destination version settings.
2. **Separate setup from execution.** In each tenant an authorized administrator uses the consented delegated management scope Sites.FullControl.All and sufficient site-management rights to assign the site grant. The source reader uses Graph Sites.Selected plus read on the selected source site. The destination managed identity uses Graph and SharePoint Sites.Selected plus fullcontrol on the selected destination site. The browser submitter needs the migrationoperator role and the registered pair. Check app access as the actual runtime identity. A successful administrator lookup establishes only the administrator's access.
3. **Keep a durable inventory before confirmation.** Page through drive children and revision lists. Record each item ID, relative path, source change marker, version labels, times, author identifiers and byte sizes. Sum version sizes for the preview. Explain any enumeration gap, including limits on draft visibility. On confirmation, bind the job to this inventory, the authenticated submitter and the selected destination drive. Verify destination emptiness before the first write. Temporary import folders per document would alter the visible tree, so create the inventoried paths beneath the selected library root.
4. **Reuse the proven per-file import.** Give each file its own checkpoints, staging prefix, resolved authors and import intent beneath the job ID. A job lease serializes folder creation and document processing. Bind created targets by ID and handle name collisions without overwriting. Verify source change markers and hashes before dispatch. Compare destination versions after dispatch. On restart, resume incomplete staging or reconcile the target by recorded identity and revision evidence. A still-uncertain import remains available for review.
5. **Track cleanup independently.** Release verified staging per document to control peak storage. Retain the remaining staging of terminal unsuccessful jobs for seven days, using idempotent deletion including snapshots. Keep inventory, comparison and cleanup state private. Track application-owned blobs separately from SharePoint-provisioned migration containers with their own expiry.

## Risks / Trade-offs

- A long inventory may become stale. Recheck document revisions, folder membership and unexpected target content before declaring success. Report drift so the operator can inventory again.
- Library settings or draft visibility can conceal revisions. Check limits and minor-version support, and compare the ITCE pilot against a known source history.
- Two jobs may select the same empty destination. Claim that destination for the active job and use conflict-failing writes to protect against concurrent external edits.

## Migration Plan

Seed the site-pair registry from the existing trial configuration. Enable inventory first. Use ITCE for the pilot once an administrator registers the pair, confirms grants and identifies the libraries. Compare counts, relative paths and versions in an empty test destination, then repeat with interruption. To roll back, disable new whole-library submissions and retain the state needed to finish or reconcile accepted imports.
