# Tasks

## 1. Scope and compatibility

- [x] 1.1 Add a durable workflow policy for new jobs. Test that existing jobs, pending messages and old checkpoints retain their original semantics.
- [x] 1.2 Bind full copies to library roots and folder copies to validated source folders and one destination. Test nested selections, repeated names, empty folders, moved targets and invalid profiles.
- [x] 1.3 Route both version choices through fresh copy processing. Test no baseline consumption, deletion, replacement, permission changes or source writes.

## 2. Completion and reporting

- [x] 2.1 Test acknowledged, completed, partial, missing and contradictory import responses. Keep genuine API errors separate from unconfirmed work.
- [x] 2.2 Remove metadata-only rejection and independent verification work for new jobs. Cover a synthetic 369500-byte JPEG, changed tags, silent metadata drift, warnings and versioned files.
- [x] 2.3 Preserve safe item identification and conditional moves. Test concurrent target creation, failed and ambiguous placement, redelivery and exactly-once success counting.
- [x] 2.4 Reuse the file log for advisory differences. Verify one row per affected file, no extra verification reads, safe diagnostics and continued progress during logging failures.

## 3. Operator experience

- [x] 3.1 Expose only the two copy modes and their applicable folder and version settings. Remove incremental prompts, standalone preview, single-file and verification controls for new jobs.
- [x] 3.2 Use Playwright to test both scopes, profile compatibility, destination creation, path summaries, cancellation, double clicks, immediate feedback and automatic status display.
- [x] 3.3 Test legacy job visibility and controls. Show service confirmation accurately, without claiming independent verification. Update the operator guide.
- [x] 3.4 Verify with isolated test data that the existing job is unaffected, no historical results are rewritten and progress, hourly rates and whole-job totals remain accurate.
