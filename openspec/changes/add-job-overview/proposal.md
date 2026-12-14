# Proposal

## Why

Several operators can already submit migrations, but the current invitation and registration process ties access to individual accounts. Administrators need to supervise and stop jobs across the installation, while operators need a clear list of their own work and a way to hide finished jobs without losing their history.

## What Changes

- **BREAKING** Replace SWA invitation-based access and the manual operator allowlist with the destination tenant's Entra app roles `Operator` and `Administrator`. Reuse the existing destination app registration for browser sign-in and delegated destination access. Preserve job ownership across the switch.
- **BREAKING** Retire the destination client-secret deployment input and runtime dependency after both destination sign-in flows work with separate federated managed identities. Preserve the existing source authentication flow and the Worker's application access.
- Keep **Mijn opdrachten** for both roles. Give administrators **Alle opdrachten** with operator, status, source and destination filters. Limit cross-owner actions to viewing job summaries, stopping, archiving and restoring visibility.
- Allow operators to stop their own active jobs and administrators to stop any active job in this installation. Stop new work, settle already submitted imports, preserve copied content and report uncertain outcomes explicitly.
- Archive or unarchive finished jobs within the same ownership boundaries. Archiving hides a job for everyone by default. **Gearchiveerde opdrachten tonen** changes only the current viewer's filter.
- Record who stopped, archived or unarchived a job and when. Keep delegated sessions, private diagnostics and reusable selection profiles isolated by owner.

## Capabilities

### New Capabilities

- `operator-access` covers tenant-bound sign-in, trusted application roles, stable operator identity and secretless destination authentication.
- `job-overview` covers role-scoped job lists, filtering, shared archival state and personal archive visibility.
- `job-stop` covers authorized stop requests, safe completion of outstanding work and truthful final status.

### Modified Capabilities

## Impact

The change affects the Vue operator interface, SWA authentication and routing, the linked Python API, Worker scheduling and queue consumers, private job state, Entra setup, Bicep, deployment scripts, tests and operating instructions. It extends the in-progress library-copy workflow and keeps selection profiles private. It requires a coordinated sign-in transition and tests with separate users. No source edits, new SharePoint grants, automatic role assignments or changes to document retention are part of this proposal.
