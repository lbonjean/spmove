# Simplify library copies

## Why

Operators need two clear ways to copy content. The current workflow also offers incremental runs and can report a failed copy solely because a second metadata observation differs after a successful import.

## What Changes

- **BREAKING** Replace new-job choices in the SWA with **1-op-1-kopie** and **Deelkopie**. Remove incremental, standalone preview, single-file and history-replacement entry points. Keep version selection independent of scope.
- Copy the entire library or one or more recursive source folders into one chosen destination folder. Preserve existing files, relative paths and empty folders.
- Accept successful service results through final placement. Stop inferring failures from metadata alone. Keep real errors and unresolved operations visible. Record observed discrepancies once per file for review without blocking unrelated work.
- Preserve active work, prior outcomes, saved data and access boundaries.

## Capabilities

### New Capabilities

- `copy-workflow` governs new SWA submissions and their completion rules.

### Modified Capabilities

None published. For new submissions this change supersedes conflicting choices and verification requirements in the pending library-copy, library-item-selection and destination-location changes. Existing jobs retain their original contract.

## Impact

A future implementation affects the Vue submission form, profile handling, operator API, Worker publication and job reporting. No changes to tenant permissions, credentials, site grants, source content or existing jobs are required.
