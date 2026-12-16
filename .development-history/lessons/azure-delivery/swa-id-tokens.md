# Check Web ID-token issuance for the website

- Date 2026-12-15
- Status active
- Applies to the SWA custom destination provider
- Trigger an authentication callback fails after selecting the right account despite verified redirect URIs and both trusts
- Related paths `infra/scripts/delegated-application.ps1`, `infra/tests/delegated-handoff.Tests.ps1` and `infra/delegated-app-handoff.md`
- Supersedes none
- Superseded by none

## Finding

The provider requested both a code and an ID token. Federated credentials alone did not enable the hybrid response.

## Verified solution

Destination PostDeploy checks Web ID-token issuance, enables it when missing and verifies that the independent access-token switch remained unchanged. Use the existing tenant administrator handoff.

## Verification

Registration tests cover disabled and inconsistent values. The test website returned a successful callback and the API recognized the assigned roles after the administrator repeated PostDeploy.

## Avoid

Do not change the source app, turn on implicit access tokens to fix this symptom or record callback URLs, bodies or tokens.
