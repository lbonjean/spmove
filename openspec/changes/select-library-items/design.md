# Design

## Context

See [the proposal](proposal.md) and [the selection contract](specs/library-item-selection/spec.md). The Vue form currently offers direct copies, changes, a capped or unlimited preview and a single path. The operator API verifies the signed-in operator and both sites. The Worker reads the source with its own identity.

The preview scanner in `api-ui/library_inventory.py` starts at the drive root and follows paged children. Its final selection sorts by path and ID before applying the document limit. Direct jobs in `library_sync.py` consume a drive-wide change feed. The same code also feeds lookahead in `pipeline_buffer.extend`. The current checkpoint key covers both tenants, sites and drives. It cannot safely represent partial coverage.

The Microsoft Graph references linked below were consulted on 14 December 2026.

## Goals / Non-Goals

### Goals

- Bound navigation cost by the page shown and selection storage by the number of explicit choices.
- Give preview, direct copy, background work and resumption one interpretation of the selection.
- Preserve the existing job lock, transfer queues, destination checks and whole-library checkpoint format.

### Non-goals

- No changes to source content, permissions, consent, infrastructure or the single-file trial.
- No flattening, source-to-destination moves, mirrored deletion, cross-library profiles or changes to the existing version and overwrite policies.
- No initial scan to count all descendants and no guarantee of a point-in-time snapshot for direct copying.

## Decisions

### 1. Load a page when a folder opens

Add a Dutch scope control and a lazy tree next to the library selection in `frontend/src/App.vue`. Fetch the root page only after the operator chooses selective mode. Use the existing protected operator route with a dedicated, strictly validated action for immediate children. Reuse operator, site and library checks and the source delegated read method. Keep the explicit grant workflow separate. A browser calling Graph directly would need credentials and duplicate authorization logic.

Use the [Graph children endpoint](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0) with a proposed page size of 100 and a narrow metadata projection. Request one page per action. The existing collection helper follows every continuation, so use a single read. Return only item ID, name, supported type, optional child-count hint and an opaque next-page handle. Never send provider continuations, access tokens or content URLs to the browser. Restrict handles to the operator, sign-in context, drive, parent and a short expiry. Validate the Graph origin, drive and children route before following any continuation. Reject redirects, repeated links and foreign parents.

Keep loaded pages in bounded component memory. Collapse preserves choices, even after page eviction. Cancel obsolete requests and check the active context again when responses arrive. Invalidate the tree on account, site or drive changes and detach profiles when the destination changes. Show loading, empty, retry and load-more states independently per folder. Respect throttling delays. Measure a warm first usable page separately from sign-in and cold starts. Two seconds is an initial usability target to test, with no live timing assumed.

### 2. Store explicit rules independently of rendered nodes

Use [PrimeVue Tree](https://primevue.dev/tree/) for navigation and accessible controls. Its built-in checkbox propagation visits loaded nodes. Derive checked and mixed states from a separate rule model so pagination cannot change the intent. Use keyboard-operable three-state controls and expose a clear way to select or clear a mixed branch.

Represent each choice by drive and item ID, kind, include or exclude, and the original validated ancestor IDs and display path. Use the actual root ID for a root rule. [Drive item IDs](https://learn.microsoft.com/en-us/graph/onedrive-addressing-driveitems) identify items across renames. Retain the original location as a second check so a move or replacement requires review. Treat paths as sequences of validated components, preserving spaces and original casing.

Selective mode starts excluded. Walk the item's ancestry from the root, applying the nearest explicit rule. Setting a folder removes older child overrides in that subtree. Drop redundant rules matching the inherited state. An ancestor with any effective exception is mixed. Selecting all loaded children never creates an implicit parent rule. For example, including Projects, excluding Archive inside Projects and re-including Keep.pdf inside Archive stores three rules regardless of the number of documents. An expanded list of selected descendants would omit future additions and require the up-front scan.

### 3. Freeze and validate the scope at the server

Accept explicit selection payloads only on supported actions with strict schemas and bounded sizes. Re-resolve the operator, both libraries, each rule's identity, kind and ancestry on save, reuse, submission and confirmation. Share parent lookups within a validation pass. Reject empty, contradictory, unreachable, remote, cyclic or cross-drive choices. A stale exclusion blocks the job just like a stale inclusion. Recheck runtime access through the existing unattended identities before creating work.

Store a private versioned rule snapshot with its job binding and digest, separate from the existing preview site URLs in `selection.json`. Write the snapshot before making the job dispatchable. Require an explicit selection format marker for these jobs. Every resume or queued stage must verify its binding to the same parent and approved members. Reject missing, corrupt and unsupported snapshots. Existing requests without any selective fields retain the legacy path. Log only safe operation codes, counts and timings. Keep raw rules, names, credentials and continuation links out of queue messages and telemetry.

An editable profile reference alone would change work already queued. Immutable job rules fix that problem. Direct runs resolve current contents as encountered. A preview additionally freezes the reviewed inventory, IDs, revisions, paths and ETags under the existing confirmation checks.

### 4. Filter before planning downloads

Use one rule evaluator with two sources of candidate items. For previews and one-off direct jobs, start at the highest included folder roots and isolated file IDs. Seed their validated prefixes and ancestor chains. Prune excluded branches before enqueueing their children and visit explicit inclusions beneath an exclusion as separate roots. A saved profile establishing or advancing change tracking uses the feed described in decision 5.

Both paths emit required ancestor folders once, with no unrelated metadata updates to existing ancestor shells. Preserve selected empty folders on uncapped copies. Detect duplicate identities, path collisions, moved rules and broken ancestry before admitting affected work. Persist traversal state and deduplicate by source identity across page boundaries and redelivery.

- **Preview** — Feed scoped rows to the existing deterministic selection and batching logic. Apply the document cap after filtering. Capped previews retain only ancestors required by the limited documents. Preserve confirmation, cancellation and revision checks.
- **Direct copy** — Stream bounded groups through a common page provider shared by normal reading, lookahead and refill. Keep its private traversal cursor separate from the Graph change link. Reuse the current staging, import, verification and publication pipeline. Bind every group and package to the validated scope and check identity and location again before publication. Filtering only in the UI or after scheduling downloads would admit excluded documents.
- **Results** — Count only in-scope outcomes and show indeterminate progress until an accurate selected total exists. Keep the destination-wide lock even for disjoint selections. Preserve proven matches and report unrelated or modified destination files as conflicts. A history replacement still requires the existing verified source and destination binding. Preserve closed outcomes for matching identities within the applicable prior run. Keep prior-run lookup isolated between full-library and selected histories.

### 5. Give each saved scope its own change point

Store named profiles privately under the operator and both tenant, site and drive identities. Use an immutable profile ID and revision, a canonical rules digest and a conditional update for concurrent edits. A display-name change preserves the revision. Rule changes create a new revision. Store checkpoints in a separate namespace keyed by the same binding, profile ID, revision and effective current or history policy. Never reuse the pair-only checkpoint for a partial copy. Ad hoc jobs and previews have no checkpoint to promote.

For an uncapped direct profile baseline, use the [initial Graph delta enumeration](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0) at `/drives/{drive-id}/root/delta`. Paging through children alone can miss an unchanged file when a concurrent write shifts page boundaries. A change token alone cannot detect that omission. Explain the cost in the form before starting a baseline. This reads metadata across the drive, filters each page by the selected scope and can start transferring eligible items while enumeration continues.

Capture a private `?token=latest` link immediately before that initial enumeration. Publish the earlier link only after the baseline and its membership index succeed so the first incremental pass also covers edits during the baseline. Coalesce repeated events by ID using the last observation. If a newer observation arrives after publication, keep it eligible for the subsequent pass. Apply the existing idempotent comparisons to overlapping observations. For later incremental runs, withhold checkpoint promotion if the final observations cannot be reconciled.

For changes-only jobs, read the drive-wide feed from the matching link. Resolve current ancestry by ID, filter before planning and remember prior selected membership with parent IDs in private, paged storage. Resolve the last observation for repeated identities and walk affected branches when an ancestor move changes membership without individual child events. Report departures only for known members and preserve their destination copies. Revalidate explicit rules on moves. Uncertain ancestry, stale rules or an expired link require review or a new selective baseline.

Publish the next validated link and its corresponding immutable membership index through one conditional checkpoint update after complete enumeration and successful handling of all admitted work. Retain the prior checkpoint on cancellation, conflict, failed verification, ambiguous import or concurrent modification. Never silently switch to a whole-library baseline.

## Risks / Trade-offs

- Large folders or slow authorization → measure each stage and the first usable page with cold and warm sessions. Keep initial navigation to one children page and avoid per-row requests.
- Changes while browsing or copying → detect stale explicit paths and ambiguous membership, stop affected work and explain the required review. One-off traversal shows the items observed during the scan. Use a tracked profile when coverage under concurrent edits matters.
- A small selection in a busy library → the changes feed can include many unrelated events. Cache validated ancestry per pass and discard unrelated events before content and version requests.
- A stale client or Worker ignoring scope → use an explicit capability check, a compatible rejection path and staged activation. Test mixed-version submissions before enabling the UI.

## Migration Plan

1. Deploy server-side validation and a compatibility guard first. Keep selective submission disabled until every consumer can reject unsupported scopes safely. Existing jobs, pair checkpoints and stored results need no conversion.
2. Enable browsing, rule editing and selective preview. Verify with a controlled fixture covering several pages, exclusions, empty folders, preview limits and inaccessible items.
3. Enable direct selected jobs after testing all queue and resume paths. Enable saved profiles and changes-only jobs after proving isolation from whole-library checkpoints.
4. To roll back, disable new selective submissions and hide the control. Drain or safely pause existing selected jobs on a scope-aware Worker. Retain snapshots and checkpoints. Only restore older consumers once no selected job or queued continuation can reach them.
