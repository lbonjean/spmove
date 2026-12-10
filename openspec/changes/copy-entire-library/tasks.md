# Tasks

## 1. Configure and verify site access

- [ ] 1.1 Add a tenant-bound site-pair registry and operator setup instructions. Seed the existing pair and test repeat registration and wrong-tenant rejection.
- [ ] 1.2 Update site and library selection and verify separate errors for unconfigured sites, unauthorized pairs and missing runtime grants. Confirm entering a URL never writes a grant. Document the administrator, reader, destination worker and submitter roles in process.md.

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
