# Proposal

## Why

The current trial can verify one document and its revisions between two configured sites. An operator choosing another site, such as ITCE, needs to know whether that site is enabled and readable before committing to a whole-library copy.

## What Changes

- Allow administrators to register additional site pairs and assign the source and destination applications their site-specific grants. Show operators which pairs they may use.
- Offer a read-only inventory of a selected source library with folder, document and revision counts and total bytes across versions.
- After operator confirmation, recreate the folder tree in an empty destination library and copy each document with its available versions, timestamps and resolved authors.
- Resume interrupted jobs, report discrepancies by path and revision, and expose staging cleanup status.

## Capabilities

### New Capabilities

- `library-copy` adds requirements for inventory and whole-library execution to the capability introduced by the completed single-document trial. The trial's specification currently lives in its change directory.

### Modified Capabilities

## Impact

The operator UI, authorization policy, tenant setup scripts, job state, staging cleanup and worker scheduling will change. The existing document import and verification flow supplies the per-file operation. Custom column definitions, views and item-level permissions are separate migration decisions.
