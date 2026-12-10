# Design

## Context

The trial uses a fixed source site ID and one configured site pair. It persists one document's inventory, author resolutions and import intent per job. A library job needs those records for each document. Keep the existing single-file path available during rollout.

## Goals / Non-Goals

Preserve the visible folder tree and the revisions accessible to the execution identity. Use the existing destination library's schema and security configuration. Replicating custom columns, views and unique ACLs requires a separate scope decision.

## Decisions

1. **Bind free site selection to the two tenants.** Resolve each selected SharePoint URL within the configured tenant using trusted service endpoints. Bind the resulting tenant, site and drive IDs to the job. At “Bibliotheken ophalen”, require a migrationoperator session and delegated sign-in for each side. Verify the source sign-in uses the configured source client (trial client fd9a70f7-1ecb-4d55-a3da-222b45d9099b). A missing or wrong session prompts sign-in for the affected tenant and preserves both input URLs. The built-in SWA session identifies the operator; obtain separate delegated authorization for destination site management.
2. **Verify ownership before granting access.** Establish the signed-in account's site-owner status on each resolved site from authoritative tenant-side evidence. Read or edit access alone is insufficient. Verify both owners before offering library selection or changing either grant, even when both runtime grants already exist. For a missing grant, show the site, principal and role to the operator. Apply the requested grant with the appropriate tenant's consented delegated management scope Sites.FullControl.All. Reuse an existing correct grant and verify each outcome before copying. The source reader needs Graph Sites.Selected plus site read; the destination managed identity needs Graph and SharePoint Sites.Selected plus site fullcontrol. Surface consent, owner-check and grant-write failures separately. Recheck the selection and ownership at submission and use only runtime identities for unattended work.
3. **Keep a durable inventory before confirmation.** Page through drive children and revision lists. Record each item ID, relative path, source change marker, version labels, times, author identifiers and byte sizes. Sum version sizes for the preview. Explain any enumeration gap, including limits on draft visibility. On confirmation, bind the job to this inventory, the authenticated submitter and the selected destination drive. Verify destination emptiness before the first write. Temporary import folders per document would alter the visible tree, so create the inventoried paths beneath the selected library root.
4. **Reuse the proven per-file import.** Give each file its own checkpoints, staging prefix, resolved authors and import intent beneath the job ID. A job lease serializes folder creation and document processing. Bind created targets by ID and handle name collisions without overwriting. Verify source change markers and hashes before dispatch. Compare destination versions after dispatch. On restart, resume incomplete staging or reconcile the target by recorded identity and revision evidence. A still-uncertain import remains available for review.
5. **Track cleanup independently.** Release verified staging per document to control peak storage. Retain the remaining staging of terminal unsuccessful jobs for seven days, using idempotent deletion including snapshots. Keep inventory, comparison and cleanup state private. Track application-owned blobs separately from SharePoint-provisioned migration containers with their own expiry.

## Risks / Trade-offs

- A long inventory may become stale. Recheck document revisions, folder membership and unexpected target content before declaring success. Report drift so the operator can inventory again.
- Library settings or draft visibility can conceal revisions. Check limits and minor-version support, and compare the ITCE pilot against a known source history.
- Two jobs may select the same empty destination. Claim that destination for the active job and use conflict-failing writes to protect against concurrent external edits.

## Migration Plan

Use the existing trial sites as initial form values. Enable tenant-bound site selection and inventory first. Use ITCE for the pilot once the operator verifies ownership on both selected sites, establishes the runtime grants and selects the libraries. Compare counts, relative paths and versions in an empty test destination, then repeat with interruption. To roll back, disable new whole-library submissions and retain the state needed to finish or reconcile accepted imports.
