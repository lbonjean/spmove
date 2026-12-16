# Design

## Context

The current SWA exposes direct current, changes, history, preview and single-file routes. A successful import can be followed by a local VerifiedStagingChanged failure before placement. This prevents a final move without demonstrating that SharePoint rejected the import. The existing job store includes active copies and retained review evidence.

## Goals / Non-Goals

**Goals**

- Separate scope from version choice and present a single confirmation.
- Use authoritative results throughout submission, import and final placement.
- Keep the conditional write that protects a destination even during a race.

**Non-Goals**

- Removing internal delta enumeration, old API readers or checkpoints.
- Retrying prior failures, reclassifying previous results, mirroring deletions, replacing history or changing access.

## Decisions

### Separate scope, versions and execution

Store the new workflow policy with the accepted job and propagate it through queued work. Old records without this policy keep their original interpretation. Keep old status labels separate from the new choices in App.vue. Hide verification mode controls for new copies. Preserve immediate feedback, status polling, monitoring and owner controls.

Use the whole library by default. Keep the existing current or all versions choice. For folder mode, normalize ancestor and descendant selections by stable identity. Resolve the chosen destination once and preserve source-relative paths to avoid collisions between identically named folders. Show the resulting paths before submission. Never infer a broader selection from an incompatible profile.

Issue fresh direct work for either scope. A version choice controls the revisions sent for new files. Do not trigger an incremental query from a previous job, a history upgrade or a replacement.

### Use the service outcome through placement

Keep a durable relationship between the submitted package, its members and their intended destinations. Use the existing asynchronous status flow. A matching terminal success covers its members unless the service reports errors, partial execution or contradictory results. Attribute explicit failures only to the affected operations. Preserve uncertain members for review when attribution is impossible.

When staging is required, use the known item identity and a conditional move with overwrite prohibited. Reuse the latest valid concurrency token if needed for that operation. Do not compare it with an earlier observation as a test of content equivalence. Respect service precondition failures. An occupied target is a conflict. An unconfirmed move remains unresolved. Count bytes and files only once after final success, including after duplicate queue deliveries.

Use metadata already returned by required requests for diagnostics. Omit independent verification reads, revision comparisons and hashes. Keep only the job, file, operation and safe discrepancy details in the existing review log. Do not log tokens or raw responses. Keep hourly and whole-job throughput reporting separate from import activity.

## Risks / Trade-offs

A successful operation gives no independent proof of byte equality, author fidelity or version fidelity. Describe it as service-confirmed in the UI and never use this result to justify overwriting a file later. Retaining full relative paths may add ancestors under the target. Display the mapping before confirmation.

Deploy compatible readers before exposing new submissions. Verify the running copy can continue unchanged. Roll back the new form independently while retaining readers for already accepted jobs.
