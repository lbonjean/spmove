# Preserve literal setting values across ARM and the Worker

- Date 2026-12-15
- Status active
- Applies to boolean switches consumed as exact environment strings
- Trigger the deployment succeeds and the API suppresses actions for otherwise eligible records
- Related paths `infra/main.bicep`, `infra/application.bicep`, `infra/scripts/deployment-handoff.ps1` and `api-ui/job_control.py`
- Supersedes none
- Superseded by none

## Finding

ARM converted a boolean into a capitalized string. A case-insensitive readback passed even though the Worker enabled actions only for the exact lowercase value.

## Verified solution

Emit explicit lowercase strings for both branches in both templates. Query the CLI for an exact comparison and the allowed setting names. Keep the prior handoff if comparison fails.

## Verification

Compiled template and Pester checks cover the switch. Live API responses returned archive eligibility for applicable rows in both views after host refresh.

## Avoid

Avoid broad truthiness, implicit conversion, printing application settings and declaring a feature live before testing an eligible row.
