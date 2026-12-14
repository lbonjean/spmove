# Tasks

## 1. Browse the source library on demand

- [x] 1.1 Add a protected children action in `api-ui/operator_api.py` using the existing delegated source and site checks. Extend `test_operator.py` and `test_site_access.py` to prove that unauthorized or cross-drive reads fail and browsing makes no source writes, permission grants or destination changes.
- [x] 1.2 Implement one metadata page per action with opaque, expiring continuation handles. Test a multi-page folder, foreign and replayed handles, invalid origins, redirects, throttling and the absence of tokens and download URLs in responses and logs.
- [x] 1.3 Add the Dutch scope switch and expandable source tree to the library form. Verify that the default whole-library and single-file flows make zero tree requests and that expanding a folder retrieves only its first page.
- [x] 1.4 Add per-folder loading, empty, retry and load-more states with bounded caching. Test collapse, eviction, account and library switches and late responses so stale items never reappear.
- [x] 1.5 Document browsing in `process.md` and record the measurement procedure for warm and cold first-page latency. Verify the request counts with a fixture spanning several pages and report latency separately from sign-in.

## 2. Capture and validate checkbox choices

- [x] 2.1 Implement explicit include and exclude rules in the frontend with a shared set of input and expected-output fixtures. Extend `frontend/tests/library-form.test.mjs` to cover root selection, nested exceptions, re-inclusion, clearing a branch and checking all visible rows.
- [x] 2.2 Bind the tree to the rule model and disable preview and start for an empty selective scope. Verify mixed state, keyboard control, accessible labels, retained exceptions after re-expansion and zero child requests when ticking a collapsed folder.
- [x] 2.3 Validate and normalize the same fixtures on the server. Add tests for empty and contradictory rules, foreign drives, remote items, cycles, duplicate identities, replaced exclusions, moved ancestors and names with repeated spaces.
- [x] 2.4 Store a versioned immutable job snapshot before dispatch and enforce its binding across submission, confirmation and resume. Test missing or corrupt snapshots, unsupported formats, stale client requests and a legacy whole-library request.
- [x] 2.5 Add the checkbox example and review guidance to `process.md`. Verify that the documented Projects/Archive/Keep.pdf example yields the same effective choices in the frontend and server fixtures.

## 3. Apply the selection to preview and direct copy

- [x] 3.1 Extend the source traversal in `api-ui/library_inventory.py` to start at selected roots and isolated files, prune exclusions and restore necessary ancestors. Test nested re-inclusions, empty folders, overlapping rules, repeated pages, path collisions and restart without scanning unrelated branches.
- [x] 3.2 Connect selected rows to preview, cancellation and confirmation. Extend `test_library_copy.py` and `test_library_batches.py` to verify filtering before the document limit, ordered paths, capped ancestor handling, frozen revisions and changed-item rejection.
- [x] 3.3 Add the scoped page provider to direct current and history jobs, including lookahead and refill. Verify in `test_library_sync.py` and pipeline tests that the first eligible group can start before enumeration ends and excluded files never trigger version reads, transfers or imports.
- [x] 3.4 Bind queued work and publication to the parent scope and isolate prior-run lookups. Test replay, interrupted runs, scope drift, destination contention, protected files and closed outcomes in the pipeline and history exclusion suites.
- [x] 3.5 Show selective scope and selected-only progress in the operator interface. Test that unknown totals stay indeterminate, unrelated files do not affect results and full-library counts still work.
- [x] 3.6 Document selective preview, direct copy and rollback in `process.md`. Rehearse mixed-version rejection and safe suspension with fixture jobs and confirm that no old consumer can interpret selected work as a whole-library copy.

## 4. Reuse selections and copy subsequent changes

- [x] 4.1 Add private named profile storage and authorized save, list, reopen and revise actions. Test operator and library-pair isolation, concurrent edits, access loss, display-name changes and stable running snapshots.
- [x] 4.2 Add profile controls and baseline eligibility to the form. Verify that reopening restores unloaded exceptions and that changed rules or a different version policy require a matching successful baseline.
- [x] 4.3 Explain the initial drive-wide metadata read in the form, capture a starting change point, then stream a full initial delta enumeration through the scope filter and persist selected membership with parent IDs. Test shifting page boundaries, a mid-copy edit, a newly included child and a file under an excluded branch.
- [x] 4.4 Filter the drive change feed by current ancestry and prior membership. Test repeated events, moving a folder with unreported descendants into or out of scope, source deletions, invalidated explicit rules and expired links without deleting target content.
- [x] 4.5 Promote the profile checkpoint and membership reference conditionally after successful completion. Verify that previews, ad hoc jobs, cancellations, failures, conflicts, ambiguous imports and concurrent updates cannot overwrite an existing checkpoint or advance another scope.
- [x] 4.6 Document profile reuse and recovery in `process.md`. Run the documented flow against controlled fixtures with two profiles and a whole-library baseline, verifying independent progress, preserved destination files and no source mutations.
