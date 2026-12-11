# Site access setup

The operator must own both selected sites through their respective tenant accounts. The SWA `migrationoperator` session identifies the enrolled operator; it does not supply either delegated SharePoint management session. Both ownership checks run again for library lookup, grant setup and submission. Site administrators and members of the site's associated Owners group are accepted; that group must actually hold Full Control. Read or edit access and existing application grants do not establish ownership. If group-based ownership cannot be established, setup fails closed.

The configured source and destination URLs are initial values and tenant hostname boundaries, not a list of permitted site pairs. New sites on those hostnames are resolved with tenant-specific delegated sessions. Direct library URLs still preselect a library. The source tenant, client, site and drive and the destination tenant, runtime client, site and drive are persisted with each submitted document job. Changed worker identity configuration blocks runtime calls for that job.

## Delegated configuration

The source session uses `SOURCE_CLIENT_ID` and the existing server-side `SOURCE_CLIENT_SECRET`. The destination session requires `DESTINATION_DELEGATED_CLIENT_ID` and `DESTINATION_DELEGATED_CLIENT_SECRET`. These are confidential Web registrations, separate from the SWA provider and the unattended destination managed identity. Configure the destination secret through an authorized secure Key Vault mechanism and a versionless Function setting reference. Never put secrets in frontend configuration, URLs, source files or chat.

For `devtestspmove`, the configured source client is `fd9a70f7-1ecb-4d55-a3da-222b45d9099b` in tenant `c49ed456-5b96-40d7-b0a9-018e2e631e07`. The operator confirmed on 2026-12-11 that the existing destination delegated registration is `89043e56-b073-4bda-9271-fe65fa5c485b` in tenant `4d47c882-a02f-47b6-9335-89ea4dd168e8`. The destination worker client `baf970ad-9a6c-4af1-9245-5aee6a52cbc3` remains the separate unattended identity. The [tenant administrator handoff](infra/delegated-app-handoff.md) provides two independent copyable blocks to configure the existing apps; consent is performed by each tenant administrator.

Register these Web redirect URIs on the respective registrations:

- Source: `https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/source/callback`
- Destination: `https://proud-grass-031bde403.3.azurestaticapps.net/api/operator/session/destination/callback`

An authorized administrator must consent Microsoft Graph delegated `Sites.FullControl.All` and `User.Read`, and SharePoint delegated `AllSites.FullControl` on each registration for the respective tenant. `User.Read` resolves only the signed-in user's own transitive group memberships and group ownerships when the site's Owners group contains Entra security or Microsoft 365 group claims. This avoids directory-wide membership scopes and handles indirect site ownership. Sign-in requests the SharePoint resource; server-side MSAL obtains the preconsented Graph resource through the same account's token cache. Missing consent, a different tenant or client, an expired session or an unverified account blocks lookup. MSAL handles state, nonce and authorization-code exchange. A one-time ten-minute flow binds the operator, side, tenant, client and both selected URLs. Sessions last at most one hour. Tokens and caches stay in private backend blob storage and are never returned to the browser. The callback restores both URLs.

These registrations and Function settings have **not** been configured or verified live by this change. The source registration's existing application-only trial does not prove delegated sign-in. The existing destination management SPA callback on localhost is not the Web callback above. Add the selected registration and secret reference to repeatable infrastructure inputs before the next deployment; the current Bicep template does not yet contain those destination settings.

## Grant setup and execution

After both ownership checks, the browser shows the selected sites, runtime application client IDs and missing roles. It writes no grants during preview. Only **Ontbrekende sitegrants toestaan** requests grant creation. Both grant inventories are checked before either write. Matching grants are reused and each new grant is read back. A retry preserves a successful source grant when destination setup failed. Conflicting existing roles require operator review rather than silently broadening or replacing them.

- Source runtime app: Microsoft Graph application `Sites.Selected` consent plus site **read**.
- Destination runtime managed identity: Microsoft Graph and SharePoint application `Sites.Selected` consent plus site **fullcontrol**.
- Delegated grant operator: ownership of both sites, consented Graph `Sites.FullControl.All`, and the required SharePoint administrative role and site membership. Ownership and delegated consent alone do not guarantee that Graph permits a grant write.

No role is activated and no permission is elevated automatically. Errors identify the side, operation and sanitized service code, plus the site and runtime principal for grant failures. Submission additionally probes both unattended library readers, checks destination version settings and effective permissions, and resolves the submitter. Configured grants and successful mocked tests are not proof of actual runtime access.

The copy source client remains GET-only. The delegated setup client permits only the explicitly authorized Graph site-permission POST; it cannot write source files, fields, versions or progress markers. After submission, workers use runtime credentials and the persisted selection rather than delegated sessions.

## Acceptance before continuing task 1.3

The delegated client IDs are confirmed. Have each tenant administrator run their block in the [handoff](infra/delegated-app-handoff.md) and arrange consent, then configure the secure backend credential references and publish the prepared API and frontend through the existing operator workflow. In a real browser, verify the correct tenant and client on both sign-ins, retained URLs, owner rejection on either side, denied consent, source-grant reuse after destination failure, grant readback and effective runtime access. Return only non-secret registration IDs and sanitized outcomes. Task 1.3 stays open until these live checks pass. No library transfer or pilot has been run for this change.

Microsoft guidance consulted on 2026-12-10: [Graph site grant creation](https://learn.microsoft.com/en-us/graph/api/site-post-permissions?view=graph-rest-1.0), [grant readback](https://learn.microsoft.com/en-us/graph/api/site-list-permissions?view=graph-rest-1.0), [selected-site permissions](https://learn.microsoft.com/en-us/sharepoint/dev/sp-add-ins-modernize/understanding-rsc-for-msgraph-and-sharepoint-online), [the user's own transitive memberships](https://learn.microsoft.com/en-us/graph/api/user-list-transitivememberof?view=graph-rest-1.0), [owned objects](https://learn.microsoft.com/en-us/graph/api/user-list-ownedobjects?view=graph-rest-1.0) and [MSAL authorization-code flow](https://learn.microsoft.com/en-us/entra/msal/python/getting-started/acquiring-tokens). An Azure MCP best-practices tool was unavailable; official Microsoft documentation was used.
