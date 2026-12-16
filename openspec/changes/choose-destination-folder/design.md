# Destination location design

## Context

The form lists drives and the backend validates both sites. Source selection already has an opaque, paged browser. The destination coordinator currently resolves paths from the drive root, claims the whole library and stores checkpoints by drive pair. Private staging folders are separate from final publication.

## Goals / Non-Goals

Keep root jobs readable and make all paths relative to a verified destination anchor. Retain the single-writer rule and existing version settings. Exclude permission changes, source mutations, renames, deletions, automatic provisioning and historical state conversion.

## Decisions

1. Use distinct same-origin operator commands and the existing destination delegated session. Limit mutation to a document library on the resolved site or one folder beneath a validated drive item. A generic write proxy would let client input choose the resource. Check the operator, both configured tenants, site ownership and membership before a write. Follow the [list creation](https://learn.microsoft.com/en-us/graph/api/list-create?view=graph-rest-1.0) and [folder creation](https://learn.microsoft.com/en-us/graph/api/driveitem-post-children?view=graph-rest-1.0) contracts. Verify the created object by service identity, with conflict handling and no automatic retry after uncertain results.
2. Offer a root default, breadcrumbs, paged children and explicit creation actions. Scope private continuation tokens by operation, operator, destination and parent. Invalidate stale navigation on context change. A free-text relative path would admit typos and ambiguous identity.
3. Accept a non-root identity with the displayed path. Independently resolve it on the server and store the verified ID and encoded relative path. Revalidate it at work boundaries. Use the ID as the base for destination item lookups and parent mappings. Keep source paths relative for inventory and selected rules. Reuse verified folder state within a bounded work unit to avoid an extra Graph call per document. Retain isolated imports and conditional final publication.
4. Bind non-root selections, previous-run evidence and change cursors to the folder. Preserve the existing root key format by omitting the new fields at root. A shared library lock prevents nested destinations from bypassing the existing reservation. Job summaries display the path under the existing access rules.

## Risks / Trade-offs

- A changed target or a stale browser response could misdirect the copy. Recheck the stable ID and path, discard stale replies and fail closed.
- The library may appear in the drive list after a delay. Keep the form usable, offer a read-only refresh and avoid duplicate writes.
- Staging is private to the job. Continue existing cleanup and collision handling. Reject invalid names, paths, shortcuts and cross-library references.
- Current delegated authorization may be insufficient for a particular site. Report that error without requesting consent or attempting an alternate privileged identity.

## Migration Plan

Deploy compatible Worker code before exposing the new UI. Verify existing jobs and both views, and test navigation without writes. Exercise creation only in a dedicated authorized destination. During rollback hide the new controls first and keep a compatible Worker until folder-bound jobs have settled. Never let an older consumer interpret a non-root job as a root job.
