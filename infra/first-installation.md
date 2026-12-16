# First SPMove installation

Use this guide for a new instance or an interrupted trial. For a deployed installation use the [upgrade procedure](README.md#upgrade-an-existing-browser-installation). Run PowerShell 7 from the repository root. Exchange reviewed, non-secret files under `infra/instances/<instance>/` through version control. Never commit credentials, session material or raw Graph responses.

Each Entra administrator uses an existing Microsoft.Graph.Authentication session in their own tenant. A token supplied by the approved sign-in command works in the same PowerShell process. If the context lacks a tenant ID, Graph must return the expected organization ID. Microsoft lists delegated `Application.ReadWrite.All` for [application upsert](https://learn.microsoft.com/en-us/graph/api/application-upsert?view=graph-rest-1.0) and [service principal creation](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-serviceprincipals?view=graph-rest-1.0). The account must also be authorized to manage these objects. For a portal-managed registration, use [read-only Graph verification](#portal-managed-destination) with existing read access. The script never signs in, activates roles, grants consent or assigns access.

## 1. Source administrator prepares the reader

Agree on one instance name and the two tenant IDs. Use the approved Graph site ID, including both GUIDs. An old `GET /sites/{id}/permissions` error already contains it between `/sites/` and `/permissions`. A site administrator can also supply the `id` from [Get site](https://learn.microsoft.com/en-us/graph/api/site-get?view=graph-rest-1.0). Initialization checks its format offline.

When resuming a trial, keep the same instance, destination tenant and source web ID. The script uses the trial's immutable application key. A definite missing key allows creation. **To select a specific existing registration instead**, add `-ClientId` with that application's client ID on the first initialization of the relevant side. A missing explicit or saved client ID stops setup.

```powershell
$instance = Read-Host 'Instance name'
$sourceTenant = Read-Host 'Source tenant GUID'
$destinationTenant = Read-Host 'Destination tenant GUID'
$siteId = Read-Host 'Source Graph site ID (hostname,site-collection-GUID,web-GUID)'
./infra/scripts/entra.ps1 -Phase PreDeploy -Side Source -Initialize -Instance $instance `
    -SourceTenantId $sourceTenant -DestinationTenantId $destinationTenant -SourceSiteId $siteId |
    Format-List
```

Check `ConfigurationVerified`, tenant, client, application object and service principal IDs. The source declares Graph delegated `User.Read` and `Sites.FullControl.All`, SharePoint delegated `AllSites.FullControl` and Graph application `Sites.Selected`. Share the verified summary, `predeploy.json` and `main.bicepparam` with the destination administrator. The record binds the instance and tenant pair to the source site, client, application object and principal. The parameter file reads deployment inputs from the environment, defaults to private storage and preserves existing customizations.

## 2. Destination administrator prepares the website and delegated app

Check the source record in the same checkout or obtain the reviewed files first. The destination uses a separate single-tenant registration. Supply `-ClientId` here if using a designated existing app.

```powershell
$instance = Read-Host 'Instance name from the source handoff'
./infra/scripts/entra.ps1 -Phase PreDeploy -Side Destination -Initialize -Instance $instance | Format-List
```

Return the verified summary and updated `predeploy.json` to the deployment owner. Check the distinct destination client, application object and principal IDs, the three delegated permissions and both user roles `Operator` and `Administrator`. The two administrators handle their respective consent decisions separately. The destination administrator assigns approved users through Entra. No destination password is required.

### Portal-managed destination

If you created the single-tenant app in Entra, use this **alternative to step 2**. The registration owner can configure the app in the portal. The PowerShell session needs access to [read the app](https://learn.microsoft.com/en-us/graph/api/application-get?view=graph-rest-1.0) and [read service principals](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-get?view=graph-rest-1.0). The delegated permission listed for both reads is `Application.Read.All`.

- Under **API permissions**, declare Microsoft Graph `User.Read` and `Sites.FullControl.All` and SharePoint `AllSites.FullControl`. All three are delegated.
- Under **App roles**, create two enabled roles for **Users/Groups**. Use the exact values `Operator` and `Administrator`. Existing compatible role IDs are preserved. User assignments and admin consent are separate.

```powershell
$instance = Read-Host 'Instance name from the source handoff'
$clientId = Read-Host 'Destination application (client) ID'
./infra/scripts/entra.ps1 -Phase PreDeploy -Side Destination -Initialize -GraphReadOnly `
    -Instance $instance -ClientId $clientId | Format-List
```

`-GraphReadOnly` permits only Graph GET requests. It cannot issue a secret. If settings are missing, complete the listed entries in the portal and repeat the same command. A successful PreDeploy saves the verified IDs locally and creates a missing parameter file. Expect `ConfigurationVerified = True` and `ApplicationUpdated = False`. Keep using `-GraphReadOnly` for the corresponding PostDeploy in step 4 to list and verify the callbacks, Web ID-token setting and federated credentials.

## 3. Azure owner deploys to the destination

Review the two records from PreDeploy, the target subscription, resource group, Bicep plan and [Worker access requirements](README.md#identity-handoff-and-permissions). Use the existing destination Azure CLI session. Provision any approved Azure RBAC separately or add `-DeployRbac` only with explicit authorization for those assignments.

The Worker needs the source password in its vault. For approved first delivery, follow [managed secrets](README.md#managed-secrets-during-the-transition) and use `-DeploySecrets` with the secure process input or masked prompt. A source administrator who is authorized to issue a new credential can use `./infra/scripts/entra.ps1 -Phase PreDeploy -Side Source -Instance $instance -CreateClientSecret` in the source Graph session. Deliver it securely, then clear the process input. Never exchange it through the instance files. Omit the switch when no secret delivery is authorized.

```powershell
$instance = Read-Host 'Reviewed instance name'
$subscription = Read-Host 'Destination subscription GUID'
$group = Read-Host 'Approved destination resource group'
./infra/scripts/deploy.ps1 -Instance $instance -ResourceGroup $group -SubscriptionId $subscription -NoGhContext
```

Wait for the script's completion message. Azure can finish linking the site before the Function exposes its provider. The script waits for registration and verifies the Function's authentication policy before writing `deployment.json`. If this step fails, follow [backend verification and recovery](README.md#verify-or-repair-backend-authentication) before publishing. Check which work succeeded before repeating any secret or role deployment.

Review any verification warnings and [the deployment record](README.md#identity-handoff-and-permissions). Provide `deployment.json` to both administrators. Send the generated `worker-permissions.md` only to the destination administrator for separate review. Deployment keeps job actions disabled by default.

## 4. Each administrator verifies the deployed callbacks

In the source tenant, verify the reader ID and the deployed `/auth/source/callback` URL.

```powershell
$instance = Read-Host 'Deployed instance name'
./infra/scripts/entra.ps1 -Phase PostDeploy -Side Source -Instance $instance | Format-List
```

In the destination tenant, verify the delegated and website callbacks, Web ID-token issuance and both federated subjects against the SWA and Worker principal IDs in `deployment.json`.

```powershell
$instance = Read-Host 'Deployed instance name'
./infra/scripts/entra.ps1 -Phase PostDeploy -Side Destination -Instance $instance | Format-List
```

Return each summary with `ConfigurationVerified = True` to the deployment owner. For later routine Entra checks, omit `-Initialize`. If a read fails or Graph is still propagating an object, verify the identity and repeat the same phase. Preserve the existing handoff and original client selection.

## 5. Azure owner prepares the site defaults and publishes

Use the approved HTTPS site URLs here, including the correct site paths. This sets the private installation policy and grants no site access.

```powershell
$instance = Read-Host 'Deployed instance name'
$source = Read-Host 'Approved source SharePoint site URL'
$destination = Read-Host 'Approved destination SharePoint site URL'
./infra/scripts/register-operator.ps1 -Instance $instance -SourceSiteUrl $source -DestinationSiteUrl $destination
```

Expect `ConfigurationVerified = True`. Follow [publication and acceptance](README.md#publish-compatible-consumers-first) with this instance's deployment record. Publish the Worker first and the frontend second. A fresh installation already uses federation. Verify website roles and the independent source and destination sessions. Each SharePoint grant requires separate approval and an explicit operation in SPMove. Enable selection and job actions only after acceptance.

## A previous trial stopped with HTTP 403

[Listing site permissions](https://learn.microsoft.com/en-us/graph/api/site-list-permissions?view=graph-rest-1.0) is a separate SharePoint operation requiring Graph `Sites.FullControl.All`. An error there can occur after the application and its service principal have been created. Resume at step 1 with the original values. Entra initialization does not use this API. If a directory request fails, check the selected tenant and effective rights for that operation with the administrator. Never delete or recreate a registration to resolve a denied lookup.
