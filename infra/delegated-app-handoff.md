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

- Source: `https://proud-grass-031bde403.3.azurestaticapps.net/auth/source/callback`.
- Destination: `https://proud-grass-031bde403.3.azurestaticapps.net/auth/destination/callback`.

These are Web redirect URIs for static code-relay pages, not SPA registrations. Run PostDeploy again for each side after this callback change; it adds the new URI and preserves existing ones. Publish both Frontend and Worker before retrying sign-in from the app. No new credentials, consent or Bicep secret deployment are required solely for this callback change. The page receives only a short-lived authorization code in a URL fragment, removes it from the address bar and sends it to the protected API using the existing SWA session. Tokens and the client credential remain server-side.

The original trial setup without -Side remains available for its existing site-grant provisioning. Use -Side for this app-registration handoff so those site-grant operations are not invoked.

## Return and next owner

Return each phase's Format-List summary and a separate confirmation of admin consent. ConfigurationVerified confirms the phase's declarations or callback, not consent or effective runtime access. HasUnexpiredClientSecret reports credential metadata only; an existing secret value cannot be retrieved from the registration.

The original source and destination PreDeploy and PostDeploy summaries were returned by the operator on 2026-12-11. Those summaries verified the earlier direct API callbacks; the static callback URIs above still require PostDeploy acceptance. Source consent was shown in the operator's screenshot. Destination consent still needs separate confirmation. The verified destination application object ID is 9f845bfb-4bb9-435d-8ee4-c8a0ad5c068c. The operator later created a destination credential and deployed both secrets; both Function Key Vault references resolved. Literal input integrity remains unverified. These observations do not establish delegated token redemption or site access.

For that first destination credential only, run the following in the current destination Graph PowerShell session:

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Destination -CreateClientSecret | Format-List
```

The explicit switch creates one 90-day password and places its one-time value in SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET in that same process. Only the input variable name and non-secret credential key ID are returned. Existing credentials or an existing input cause refusal rather than a replacement. Keep the session open until credential delivery.

If the source credential's existing value is unavailable and the operator explicitly wants a new source credential, Source PreDeploy also accepts the switch:

```powershell
./infra/scripts/entra.ps1 -Phase PreDeploy -Instance devtestspmove -Side Source -CreateClientSecret | Format-List
```

Run this in the existing source Graph session. It adds one 90-day source credential while preserving earlier credentials, and holds the new value in SPMOVE_SOURCE_CLIENT_SECRET in the same process. The deterministic source setup credential name prevents a repeat issuance even after the input variable is lost. An already populated matching input also stops creation. Existing source and destination vault values remain untouched until the explicit Bicep deployment. In this operator session the user requested source issuance before further destination-flow decisions; no destination-flow redesign is performed by this command.

The deployment owner uses the existing Bicep deploySecrets route:

```powershell
./infra/scripts/deploy.ps1 -Instance devtestspmove -ResourceGroup 2026-12-testspmove-rg -NoGhContext -DeploySecrets
```

This command requires an existing Azure CLI context in destination tenant 4d47c882-a02f-47b6-9335-89ea4dd168e8, subscription b36d7c89-0bae-4170-8907-ff075eae1dea. It creates or updates both declared Key Vault secrets. Supply the source credential through SPMOVE_SOURCE_CLIENT_SECRET or its masked prompt; the destination input is taken from the same-session environment variable. An explicitly issued source credential above supplies the source input directly. The deployment script never generates replacement inputs. If the source value is unavailable, obtain it through the authorized secure handoff or explicitly issue the requested source credential before deployment.

Bicep supplies versionless Function secret references and the destination client ID from the tracked handoff. Missing inputs fail before deployment. Readback mismatch or unavailable readback produces a red operator-review warning and does not change the deployment outcome. After confirmed delivery, clear the session input:

```powershell
$env:SPMOVE_DESTINATION_DELEGATED_CLIENT_SECRET = $null
$env:SPMOVE_SOURCE_CLIENT_SECRET = $null
```

Backend publication and real-browser login, ownership and runtime-access verification follow. Task 1.3 remains open until those live checks pass. No credentials were issued and no secret deployment was executed by the agent while preparing these commands.

References checked on 2026-12-11: [update an application](https://learn.microsoft.com/en-us/graph/api/application-update?view=graph-rest-1.0), [required API access](https://learn.microsoft.com/en-us/graph/api/resources/requiredresourceaccess?view=graph-rest-1.0), [Web redirect URI configuration](https://learn.microsoft.com/en-us/entra/identity-platform/reply-url), [supplied-token Graph connections](https://learn.microsoft.com/en-us/powershell/module/microsoft.graph.authentication/connect-mggraph?view=graph-powershell-1.0), [organization tenant-ID readback](https://learn.microsoft.com/en-us/graph/api/organization-list?view=graph-rest-1.0), [explicit credential issuance](https://learn.microsoft.com/en-us/graph/api/application-addpassword?view=graph-rest-1.0), [secure Bicep parameters](https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/parameters) and [versionless Function Key Vault references](https://learn.microsoft.com/en-us/azure/app-service/app-service-key-vault-references). Azure MCP best-practices tools were unavailable; official Microsoft guidance was used.
