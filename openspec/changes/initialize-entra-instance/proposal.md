# Proposal

## Why

The retired trial tried to grant SharePoint access before recording the new reader. An administrator could create the registration and still lose the local handoff on a forbidden site-permissions request. The replacement setup requires a handoff before either tenant can start.

## What Changes

- Add explicit first-time initialization to each tenant's Entra PreDeploy step. Recover an interrupted trial by its immutable application key and support an existing client ID selected by the administrator.
- Record verified identifiers and create the instance's initial Bicep parameters without importing test settings. Keep the existing deployment and PostDeploy order.
- Keep consent, site access, assignments, explicit source password issuance and deployment under separate operator control.

## Capabilities

### New Capabilities
- `instance-registration` covers the two-tenant first installation, recovery and handoff.

### Modified Capabilities
None.

## Impact

This affects the Entra operator scripts, the deployment checks, their PowerShell tests and the installation guide. Existing registered installations retain their two-phase commands. The Worker, website and document transfer protocol remain unchanged.
