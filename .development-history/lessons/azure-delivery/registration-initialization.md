# Recover an interrupted first registration

- Date 2026-12-16
- Status active
- Applies to Entra PreDeploy for a new SPMove instance
- Trigger a missing `predeploy.json` after a trial received HTTP 403 on `/sites/{id}/permissions`
- Related paths `infra/scripts/entra.ps1`, `infra/scripts/initialize-registration.ps1`, `infra/tests/initialize-registration.Tests.ps1` and `infra/first-installation.md`
- Supersedes none
- Superseded by none

## Finding

The trial accessed site permissions after preparing the reader and its service principal but before writing their IDs. Both objects can exist even when the installation directory is absent.

## Verified solution

Use Source PreDeploy with explicit initialization, the original instance, tenant pair and composite site ID. Recover the application by its immutable trial key, verify the principal in the same tenant and save the IDs only after permission declarations pass readback. Supply an explicit client ID for a separately created registration. Handle site permissions independently in SPMove.

## Verification

An offline comparison ran the former script against a simulated HTTP 403 and then the new script against the same directory fixture. Both identifiers were preserved, the new setup made no site calls and a repeat needed no directory write. Regression tests also cover failed identity checks and denied lookups. Live directory changes remain with the tenant administrators.

## Avoid

Do not infer a missing app from a missing file, match a display name, grant extra site access for PreDeploy or treat denied or throttled requests as permission to create replacements.
