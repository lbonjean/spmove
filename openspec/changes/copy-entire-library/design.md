# Design

## Context

The trial uses a fixed source site ID and one configured site pair. It persists one document's inventory, author resolutions and import intent per job. A library job needs those records for each document. Keep the existing single-file path available during rollout.

## Goals / Non-Goals

Preserve the visible folder tree and the revisions accessible to the execution identity. Use the existing destination library's schema and security configuration. Replicating custom columns, views and unique ACLs requires a separate scope decision.

## Decisions

1. **Bind free site selection to the two tenants.** Resolve each selected SharePoint URL within the configured tenant using trusted service endpoints. Bind the resulting tenant, site and drive IDs to the job. At “Bibliotheken ophalen”, require a migrationoperator session and delegated sign-in for each side. Verify the source sign-in uses the configured source client (trial client fd9a70f7-1ecb-4d55-a3da-222b45d9099b). A missing or wrong session prompts sign-in for the affected tenant and preserves both input URLs. The built-in SWA session identifies the operator; obtain separate delegated authorization for destination site management.
2. **Verify ownership before granting access.** Establish the signed-in account's site-owner status on each resolved site from authoritative tenant-side evidence. Read or edit access alone is insufficient. Verify both owners before offering library selection or changing either grant, even when both runtime grants already exist. For a missing grant, show the site, principal and role to the operator. Apply the requested grant with the appropriate tenant's consented delegated management scope Sites.FullControl.All. Reuse an existing correct grant and verify each outcome before copying. The source reader needs Graph Sites.Selected plus site read; the destination managed identity needs Graph and SharePoint Sites.Selected plus site fullcontrol. Surface consent, owner-check and grant-write failures separately. Recheck the selection and ownership at submission and use only runtime identities for unattended work.
3. **Freeze the selected work.** Use unlimited documents and full history as defaults. Accept a positive whole-number limit. Order by relative path with immutable item ID as tie-breaker, then persist the first N documents before comparison. Skips and conflicts consume a slot. With a limit, create only ancestor folders of selected files; unrestricted runs also reproduce empty folders. Bind confirmation and retries to the same selection, mode and submitter. For current-only, inventory and transfer the current revision, including a visible draft, without downloading historical payloads.
4. **Compare before dispatch.** Resolve the relative destination path and compare versions using stable revision evidence, hashes, timestamps and resolved authors. In history mode require an equivalent prefix; append just its missing suffix. In current-only mode record the stable source document and revision represented on the destination, allowing destination-native numbering. A matching current revision needs no write. A proven later source revision adds only its current snapshot, even after several intermediate source edits. Use verified destination identity and change markers to detect independent edits. Unrelated or ambiguous history is a conflict. An identical hash alone cannot distinguish consecutive equal-content revisions. Recheck source and destination markers before dispatch. Prove with a live pilot that the chosen SharePoint operation preserves existing revision IDs and metadata before enabling incremental writes.
5. **Count outcomes once.** Derive aggregate status from durable per-document outcomes. The preview sums bytes of selected revisions. The completion report sums bytes of successfully written revisions, excluding skips and duplicate attempts. Display decimal MB or GB and retain exact bytes internally. Keep paths and per-version comparisons in private evidence; the operator sees aggregate counts and volume.
6. **Track cleanup independently.** Release verified staging per document to control peak storage. Retain the remaining staging of terminal unsuccessful jobs for seven days, using idempotent deletion including snapshots. Keep inventory, comparison and cleanup state private. Track application-owned blobs separately from SharePoint-provisioned migration containers with their own expiry.

## Risks / Trade-offs

- A long inventory may become stale. Recheck document revisions, folder membership and unexpected target content before declaring success. Report drift so the operator can inventory again.
- Library settings or draft visibility can conceal revisions. Check limits and minor-version support, and compare the ITCE pilot against a known source history.
- Two jobs may select the same destination. Claim that destination for the active job and use conflict-failing writes to protect against concurrent external edits.

## Migration Plan

Use the existing trial sites as initial form values. Enable tenant-bound site selection and inventory first. Use ITCE for the pilot once the operator verifies ownership on both selected sites, establishes the runtime grants and selects the libraries. Start with a capped test in an empty destination, repeat against the same contents, add source revisions and test incremental recovery in both modes. To roll back, disable new whole-library submissions and retain the state needed to finish or reconcile accepted imports.
