# Tasks

## 1. Configure and verify site access

- [x] 1.1 Replace fixed site pairs with tenant-bound URL selection. Verify delegated sessions on both sides and the configured source client. Test new sites, foreign tenants, missing sessions and wrong-client sign-in.
- [x] 1.2 Enforce owner checks on both selected sites at library lookup and submission. Test a read-only or edit-only user on either side, including with existing app grants, and verify no grant writes occur if either ownership check fails.
- [ ] 1.3 Add owner-authorized setup and readback of source read and destination fullcontrol grants. Test denied consent, partial success, retry and actual runtime access. Update process.md with operator ownership, delegated consent and execution permissions.

## 2. Inventory and confirm

- [x] 2.1 Implement paged, read-only inventory with stable IDs and relative paths. Test nested and empty folders, duplicate names, equal-content revisions, pagination and inaccessible items.
- [x] 2.2 Show inventory totals and version-setting compatibility in the browser. Add and validate the limit and revision-mode controls. Bind confirmation to the selected inventory and operator, and reject incomplete content enumeration while allowing folder attribute warnings. Test limits below and above the document count, stable order and retry selection. Verify preview produces no destination writes.

## 3. Execute and resume

- [ ] 3.1 Claim the destination, create the inventoried folder tree and persist per-file work. Test populated destinations, competing submissions, external collisions and source drift.
- [ ] 3.2 Adapt version staging, author resolution, import and verification to document-scoped records. Test draft histories, unmapped authors and duplicate deliveries on separate same-name files.
- [ ] 3.3 Resume after interrupted staging and lost import acknowledgements. Verify completed documents are skipped, uncertain outcomes are reported and destination version counts stay exact.

- [ ] 3.4 Verify conditional replacement on live SharePoint, including concurrent edits, interrupted swaps, identity changes and full history readback in the same library.
- [x] 3.4a Implement and test direct current-only page processing and private delta checkpoints.
- [x] 3.4b Implement and test complete staged history replacement for verified unchanged SPMove copies.
- [x] 3.4c Expose the three direct operations in the SWA and retain preview mode.

- [ ] 3.5 Test with a write-capable source identity that all source file operations are reads in both copy modes, including conflict, retry and cleanup paths. Compare source content hashes, paths, metadata, permissions, checkout state and versions before and after the pilot; verify external edits are never reverted.

- [ ] 3.6 Inventory folder attributes and map their values, including color and custom fields. Verify nested and empty folders, selected ancestors, explicit and default colors, source-only recoloring, destination edits, missing fields and unchanged reruns. Inject a failed attribute read, write and verification separately. Verify that other attributes and documents are copied, the job completes with warnings, and retries preserve an accurate log and summary count. Check color in the live target library and confirm summary counts, zero document writes on recoloring, and zero source folder mutations.

## 4. Report, clean up and run the pilot

- [ ] 4.1 Show aggregate counts, selected and written volume in MB/GB, progress and cleanup status to the job owner. Test snapshot removal, retryable cleanup and seven-day failure retention while preserving private reports.
- [ ] 4.2 Confirm the selected ITCE source library and empty test destination with the operator. Run a capped inventory first, then verify both modes, an unchanged rerun, an incremental update and an interrupted repeat against the populated destination. Record counts, bytes, folder paths, version comparisons, grants and cleanup evidence.

## 5. Queue pipeline

- [x] 5.1 Add private queue infrastructure, bounded scheduling, durable stage claims and shared backoff. Test stale delivery, missing messages and failed submissions.
- [x] 5.2 Pipeline downloads, packaging and submission, schedule delayed status checks and verify content before publication. Retain active page checkpoints and history safeguards.
- [x] 5.3 Publish in the test group and observe overlapping packages, progress and errors on the existing SWA job.
- [x] 5.4 Expose independent transfer ceilings in the SWA, test live changes and protect settings against other owners and stale edits.
- [x] 5.5 Measure and tune verified destination publications over full hours during the ITCE rehearsal. Use 50 decimal GB/hour as a benchmark and continue improving beyond it when capacity permits. Prioritize keeping SharePoint imports active. Preserve existing file protections and report limiting factors.
- [x] 5.6 Test and activate optional current-only random destination hashing in the published SWA. Verify sampled and metadata-only counts separately, keep a stopped sample closed and require full checks before relying on a metadata-only baseline.
- [x] 5.7 Replace browser rates with durable hourly and job averages and test the independent import and metadata option, including conflicts, errors and history.
- [x] 5.8 Preserve closed failures for diagnosis, avoid automatic file repair and reserve a submission lane when verification has a backlog.

## 6. Keep copying and report affected files

- [x] 6.1 Test new direct imports with explicit zero-error SharePoint completion, an observed metadata difference and stable file identity. Count advisory creations separately. Reject missing or contradictory evidence, service errors, unsafe paths and attempts to relax replacement checks.
- [x] 6.2 Project new file issues to SpmoveFileLog independently of copying. Test one row per item, transaction replay, late counts, bounded progress, fairness, idle summaries, failed table calls and exclusion of unmarked jobs and previously closed results.
- [x] 6.3 Show a paged, read-only Bestandslogboek tab for the owner and installation administrators. Test authorized and denied reads, pending updates, operator changes and narrow screens with the local browser fixture.
- [x] 6.4 Remove experimental ordering, upload comparisons, extra diagnostic reads, automatic repairs and obsolete entry points. Exercise the remaining deterministic paths, protections and legacy restoration obligations offline.
- [ ] 6.5 After the current workload drains and the upgrade is approved, run a new isolated test job. Verify the Worker's scoped table access, one row per affected file, continued copying when log projection is delayed, separate administrator and owner views, and no rows for earlier jobs.
