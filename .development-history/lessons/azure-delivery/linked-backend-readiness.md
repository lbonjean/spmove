# Wait for linked backend authentication

- Date 2026-12-16
- Status active
- Applies to full Azure deployments and linked Function authentication
- Trigger an ARM template error on a missing `identityProviders` property or a Function returning `RedirectToLoginPage` after linking
- Related paths `infra/main.bicep`, `infra/modules/linked-backend-auth.bicep`, `infra/scripts/deploy.ps1`, `infra/scripts/deployment-handoff.ps1`, `infra/tests/deploy-secrets.Tests.ps1` and `infra/README.md`
- Supersedes none
- Superseded by none

## Finding

A successful write to `staticSites/linkedBackends` preceded the Function's registration. The first ARM read of `authsettingsV2` exposed only `platform`. On a later deployment the registered provider was present and authentication required, but the action for anonymous requests was the default login redirect. The Worker and SWA can use different supported regions.

## Verified solution

Deploy through `deploy.ps1`. Recheck the live SWA link and Function registration before applying the existing authentication module. Verify the same provider and the full policy before accepting a handoff or publishing. For an existing verified installation use `-BackendOnly` to correct a default redirect without creating another link.

## Verification

Pester covers missing and delayed provider data, a stale policy, provider replacement, unexpected links, mismatched identities and a repeat that needs no write. Azure validation accepted the scoped module. What-If reported a change only to `globalValidation.unauthenticatedClientAction` in the affected installation. After deployment, the live policy passed the strict publication check and an anonymous direct request to the Function returned HTTP 401. A second What-If reported `NoChange`.

## Avoid

Keep the provider ID distinct from the Entra application and managed identity IDs. Never repeat role or secret writes to wait for provider registration. A failed authentication check must preserve the prior handoff and block publication.
