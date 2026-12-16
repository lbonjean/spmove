# Count distinct imported files

- Date 2026-12-16
- Status active
- Applies to the asynchronous whole-library and folder copy workflows
- Trigger a versioned package with a matching `JobEnd`, zero errors and more creations than documents
- Related paths `api-ui/document_import.py`, `api-ui/import_receipt.py` and `api-ui/tests/test_service_copy.py`

## Finding

A simulated [migration receipt](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-job-progress-api-reference) with distinct document and revision totals triggered a false review when the Worker compared only `FilesCreated` with the package size.

## Verified solution

Use `FilesCreatedIrrespectiveOfVersions` for the distinct document count when present. Allow a larger creation total only for history with a matching document count. Keep ambiguous partial results for review and count a success only after placement.

## Verification

Queue tests cover a warning, a versioned success, duplicate delivery, conflicting counts and rejection of invalid counter data. The private checkpoint retains bounded totals from the existing poll.

## Avoid

A terminal event by itself does not prove success. Do not recover missing evidence by replaying the submission or recording raw migration logs.
