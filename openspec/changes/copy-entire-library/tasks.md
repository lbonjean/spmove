# Tasks

## 1. Configure and verify site access

- [ ] 1.1 Replace fixed site pairs with tenant-bound URL selection. Verify delegated sessions on both sides and the configured source client. Test new sites, foreign tenants, missing sessions and wrong-client sign-in.
- [ ] 1.2 Enforce owner checks on both selected sites at library lookup and submission. Test a read-only or edit-only user on either side, including with existing app grants, and verify no grant writes occur if either ownership check fails.
- [ ] 1.3 Add owner-authorized setup and readback of source read and destination fullcontrol grants. Test denied consent, partial success, retry and actual runtime access. Update process.md with operator ownership, delegated consent and execution permissions.

## 2. Inventory and confirm

- [ ] 2.1 Implement paged, read-only inventory with stable IDs and relative paths. Test nested and empty folders, duplicate names, equal-content revisions, pagination and inaccessible items.
- [ ] 2.2 Show inventory totals and version-setting compatibility in the browser. Bind confirmation to the inventory and operator, and reject incomplete inventories and nonempty destinations. Verify preview produces no destination writes.

## 3. Execute and resume

- [ ] 3.1 Claim the destination, create the inventoried folder tree and persist per-file work. Test competing submissions, external collisions and source drift.
- [ ] 3.2 Adapt version staging, author resolution, import and verification to document-scoped records. Test draft histories, unmapped authors and duplicate deliveries on separate same-name files.
- [ ] 3.3 Resume after interrupted staging and lost import acknowledgements. Verify completed documents are skipped, uncertain outcomes are reported and destination version counts stay exact.

## 4. Report, clean up and run the pilot

- [ ] 4.1 Show per-document results, aggregate progress and cleanup status to the job owner. Test snapshot removal, retryable cleanup and seven-day failure retention while preserving private reports.
- [ ] 4.2 Confirm the selected ITCE source library and empty test destination with the operator. Run inventory first, then a confirmed copy and an interrupted repeat in a fresh destination. Record counts, bytes, folder paths, version comparisons, grants and cleanup evidence.
