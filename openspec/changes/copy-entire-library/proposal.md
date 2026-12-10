# Proposal

## Why

The current trial can verify one document and its revisions between two configured sites. An operator choosing another site, such as ITCE, needs to know whether their account owns each selected site and the runtime identities can access it before committing to a whole-library copy.

## What Changes

- Let a migration operator choose any source site in cxnhub.be and destination site in cxndev.be. At library lookup, verify delegated sign-in and site ownership on both sides. Let the verified owner establish missing site grants for the source app and destination managed identity.
- Offer a read-only inventory of a selected source library with folder, document and revision counts and total bytes across versions.
- After operator confirmation, recreate the folder tree in an empty destination library and copy each document with its available versions, timestamps and resolved authors.
- Resume interrupted jobs, report discrepancies by path and revision, and expose staging cleanup status.

## Capabilities

### New Capabilities

- `library-copy` adds requirements for inventory and whole-library execution to the capability introduced by the completed single-document trial. The trial's specification currently lives in its change directory.

### Modified Capabilities

## Impact

The operator UI, authorization policy, tenant setup scripts, job state, staging cleanup and worker scheduling will change. The existing document import and verification flow supplies the per-file operation. Custom column definitions, views and item-level permissions are separate migration decisions.
