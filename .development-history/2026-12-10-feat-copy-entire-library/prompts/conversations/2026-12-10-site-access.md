# Site-access implementation

## User prompt

```text
`openspec-apply-change copy-entire-library`
```

## Delivered changes and decisions

Started the explicitly selected OpenSpec change on the existing `feat/copy-entire-library` branch. Implemented tasks 1.1 and 1.2: tenant-bound site selection, independent delegated source and destination setup sessions using server-side MSAL, configured-source-client checks, retained URLs, and ownership checks before library lookup, grant setup and submission. Ownership uses site-administrator status or the associated Owners group with Full Control, with direct, nested Entra and Microsoft 365 membership/ownership evidence. Existing application grants cannot bypass these checks.

Prepared the local implementation of task 1.3: explicit creation and readback of source read and destination fullcontrol grants, reuse after partial success, runtime library-access probes and sanitized failures. New document jobs persist selected site and tenant/client identities, and the worker uses the selected source site. The original document copy remains available. No whole-library inventory, execution, deployment or pilot was performed.

Added `api-ui/site_access.py` and its authorization tests. Updated `operator_api.py`, `trial_import.py`, their existing tests, direct MSAL dependency declarations, sanitized local settings and the Vue sign-in/grant flow. Updated `process.md` and the change's design and task status.

## Validation and pending work

The Python 3.12 test suite passed 51 tests. TypeScript validation and the Vite production build passed. Git whitespace validation passed. Mocked tests cover session/client/tenant rejection, both owner failures, indirect ownership, grant denial and partial-success retries, runtime source denial and changed worker identity configuration. These checks do not prove live delegated sign-in or effective tenant access.

Task 1.3 remains unchecked pending the operator's destination delegated registration selection, confidential Web callback and secure credential/consent configuration, repeatable deployment inputs and live access verification. Requested only the non-secret destination client ID from the user; no secrets were requested in chat. Tasks 2.1 onward remain pending. The apply skill requires pausing on a blocker; this is not completion of the full library change.
