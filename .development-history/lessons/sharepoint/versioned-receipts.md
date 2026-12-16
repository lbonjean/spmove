# Count distinct imported files

- Date 2026-12-16
- Status active
- Applies to the asynchronous whole-library and folder copy workflows
- Trigger a versioned package with a matching `JobEnd`, zero errors and more creations than documents
- Related paths `api-ui/document_import.py`, `api-ui/import_receipt.py`, `api-ui/review_imports.py`, `api-ui/review_release.py`, `api-ui/job_control.py`, `api-ui/tests/test_service_copy.py`, `api-ui/tests/test_review_archive.py` and `api-ui/tests/test_review_release.py`

## Finding

The Worker compared the number of creations in a [migration receipt](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-job-progress-api-reference) with the number of distinct documents in a package. A live receipt confirmed that one document can account for several creations. The resulting review held a reservation after SharePoint had ended the import.

## Verified solution

Use `FilesCreatedIrrespectiveOfVersions` for the distinct document count when present. Allow a larger creation total only for history with a matching document count. Keep ambiguous partial results for review and count a success only after placement.

A review may retain a destination reservation after processing has stopped. Check all retained package identities and matching end events before allowing archive. Preserve the review and reservation. Refresh the archive policy version when eligibility changes so that unchanged historical reviews pick up the fix without querying SharePoint on each refresh.

If the submitter explicitly releases a held destination later, check the exact package assignments against the full parent properties. The container listing omitted an empty selection limit on a folder copy. The full properties matched the immutable saved selection. Keep the original reservation ETag with the decision so a retry cannot delete a later reservation.

## Verification

Queue tests cover a warning, a versioned success, duplicate delivery, conflicting counts and rejection of invalid counter data. The private checkpoint retains bounded totals from the existing poll. A read-only check of an older receipt confirmed the distinct document and version counts against the saved package. Local browser tests cover archiving and restoring an ended review. A live overview refresh made the action available without modifying the original job. A separate owner-authorized release removed the matching reservation. Tests cover a concurrent claim, retry after interruption and restoration of visibility after release.

## Avoid

A terminal event by itself does not prove success. Do not recover missing evidence by replaying the submission or recording raw migration logs.
