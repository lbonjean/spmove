# Proposal

## Why

Several operators can already submit migrations, but the current invitation and registration process ties access to individual accounts. Administrators need to inspect jobs and file issues across the installation. Operators need to pause a long copy, resume it safely or stop it, and hide finished work without losing its history.

## What Changes

- **BREAKING** Replace SWA invitation-based access and the manual operator allowlist with the destination tenant's Entra app roles `Operator` and `Administrator`. Reuse the existing destination app registration for browser sign-in and delegated destination access. Preserve job ownership across the switch.
- **BREAKING** Retire the destination client-secret deployment input and runtime dependency after both destination sign-in flows work with separate federated managed identities. Preserve the existing source authentication flow and the Worker's application access.
- Keep **Mijn opdrachten** for both roles. Give administrators **Alle opdrachten** with operator, status, source and destination filters. Let administrators see all user-facing job details, including individual document names and the file log for another owner's library job. Across owners they can stop work and change shared archive visibility.
- Let a submitter pause and resume a queued or running library copy from **Mijn opdrachten**. Stop admitting work during a pause, settle accepted imports and retain the selection, destination reservation and checkpoint.
- Allow operators to stop their own active jobs and administrators to stop any active job in this installation. Stop new work, settle already submitted imports, preserve copied content and report uncertain outcomes explicitly.
- Archive or unarchive finished jobs, idle library previews and completed library reviews with historical warnings within the same ownership boundaries. Archiving hides a job for everyone by default. **Gearchiveerde opdrachten tonen** changes only the current viewer's filter.
- Record who paused, resumed, stopped, archived or unarchived a job and when. Keep delegated sessions and reusable selection profiles private. Never expose raw provider diagnostics, credentials or authorization data in job details or logs.

## Capabilities

### New Capabilities

- `operator-access` covers tenant-bound sign-in, trusted application roles, stable operator identity and secretless destination authentication.
- `job-overview` covers role-scoped job lists and details, file log visibility, filtering, shared archival state and personal archive visibility.
- `job-stop` covers reversible owner pauses, authorized stop requests, safe completion of outstanding work and truthful final status.

### Modified Capabilities

## Impact

The change affects the Vue operator interface, SWA authentication and routing, the linked Python API, Worker scheduling and queue consumers, private job state, Entra setup, Bicep, deployment scripts, tests and operating instructions. It extends the in-progress library-copy workflow and keeps selection profiles private. It requires a coordinated sign-in transition and tests with separate users. No source edits, new SharePoint grants, automatic role assignments or changes to document retention are part of this proposal.
