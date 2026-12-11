# Existing app registrations: tenant administrator handoff

Use PowerShell 7 from the repository root and an existing Microsoft.Graph.Authentication session in the selected tenant. Run the scripts in that same PowerShell process as cnnct-mggraph. The script reuses the supplied token, reads the tenant from Graph when Get-MgContext has no TenantId, and lets Graph enforce effective management permissions. It never signs in or activates roles.

The existing entrypoint is `infra/scripts/entra.ps1`, with exactly two phases and an explicit `-Side` for the confirmed existing delegated registrations. Tenant and client IDs come from `infra/instances/devtestspmove/predeploy.json`:

- Source: tenant `c49ed456-5b96-40d7-b0a9-018e2e631e07`, app `fd9a70f7-1ecb-4d55-a3da-222b45d9099b`.
- Destination: tenant `4d47c882-a02f-47b6-9335-89ea4dd168e8`, delegated app `89043e56-b073-4bda-9271-fe65fa5c485b`.

## PreDeploy

PreDeploy reuses the selected app, adds required permission declarations while preserving existing ones, verifies them by readback and records the verified application object ID in the non-secret instance handoff. The source also requires its existing Graph application Sites.Selected declaration. Both delegated apps require Graph Sites.FullControl.All and User.Read plus SharePoint AllSites.FullControl.

In the existing source Graph session:

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source | Format-List
```

In the existing destination Graph session:

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination | Format-List
```

Each tenant administrator then handles consent in Entra ID > App registrations > the selected client ID > API permissions > Grant admin consent. PreDeploy does not grant consent, create credentials, change callbacks or write site grants. Return the final summary and the consent confirmation for each side.

## PostDeploy

PostDeploy requires that side's completed PreDeploy declarations and recorded application object ID. It consumes the instance and tenant-checked Bicep deployment.json output to configure the final Web callback, preserving existing Web redirect URIs, and verifies readback. The trial instance already has deployed SWA output, so its existing hostname can be used without provisioning another deployment.

In the source Graph session, after source PreDeploy:

```powershell
./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Source | Format-List
```

In the destination Graph session, after destination PreDeploy:

```powershell
./infra/scripts/entra.ps1 -Phase PostDeploy -Instance devtestspmove -Side Destination | Format-List
```

The current deployment yields these callbacks:

- Source: `https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/source/callback`.
- Destination: `https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/destination/callback`.

The original trial setup without -Side remains available for its existing site-grant provisioning. Use -Side for this app-registration handoff so those site-grant operations are not invoked.

## Return and next owner

Return each phase's Format-List summary and a separate confirmation of admin consent. ConfigurationVerified confirms the phase's declarations or callback, not consent or effective runtime access. HasUnexpiredClientSecret reports credential metadata only; an existing secret value cannot be retrieved from the registration.

The SPMove deployment owner then incorporates the verified destination delegated client ID and its secure credential reference into repeatable deployment inputs. The existing source credential can be reused. Credential values use the established secure Key Vault handoff channel. Backend publication and real-browser login, ownership and runtime-access verification follow. Task 1.3 remains open until those live checks pass. No tenant changes were executed in preparing these scripts.

References checked on 2026-12-11: [update an application](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0), [required API access](https://learn.microsoft.com/en-us/graph/api/resources/requiredresourceaccess?view=graph-rest-1.0), [Web redirect URI configuration](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url), [supplied-token Graph connections](https://learn.microsoft.com/en-us/powershell/module/microsoft.graph.authentication/connect-mggraph?view=graph-powershell-1.0) and [organization tenant-ID readback](https://learn.microsoft.com/en-us/graph/api/organization-list?view=graph-rest-1.0). Azure MCP best-practices tools were unavailable; official Microsoft guidance was used.
