# Proposal

## Why

The current trial can verify one document and its revisions between two configured sites. An operator choosing another site, such as ITCE, needs to know whether their account owns each selected site and the runtime identities can access it before committing to a whole-library copy.

## What Changes
- Pipeline direct transfers through private queues for download, package preparation, submission, delayed status and verification. Preserve the active cursor and the independent history decision.

- Let a migration operator choose any source site in cxnhub.be and destination site in cxndev.be. At library lookup, verify delegated sign-in and site ownership on both sides. Let the verified owner establish missing site grants for the source app and destination managed identity.
- Treat every source folder, document and revision as read-only throughout the job, including recovery and cleanup, regardless of granted privileges.
- Offer all documents or a maximum document count for a trial run, with full history or current version only.
- Offer direct current copy, follow-up Graph delta and complete history refresh in the same library alongside the optional preview. Preview the selected document count and size. Preserve paths and verify the selected revisions after confirmation.
- Preserve and verify folder attributes, including folder color and custom metadata values, for every folder in the confirmed selection. Log a warning for each attribute that cannot be reproduced and continue copying the remaining attributes and contents.
- Compare existing destination files. Skip proven matches and conditionally replace only unchanged SPMove copies with verified imports. Preserve divergent files for review.
- Report aggregate document counts and data volume in MB or GB. Retain private per-file evidence for verification and recovery.

## Capabilities

### New Capabilities

- `library-copy` adds requirements for inventory and whole-library execution to the capability introduced by the completed single-document trial. The trial's specification currently lives in its change directory.

### Modified Capabilities

## Impact

The operator UI, authorization policy, tenant setup scripts, job state, staging cleanup and worker scheduling will change. The existing document import and verification flow supplies the per-file operation. Custom column definitions, views and item-level permissions are separate migration decisions.
