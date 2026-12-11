# Administrator handoff for existing apps

## User prompt

```text
deze apps bestaan, het is de bedoeling dat je 2x een kopieerbaar block maakt voor de beheerders van de tenant om die apps goed te zetten.
fd9a70f7-1ecb-4d55-a3da-222b45d9099b is de app in de source tenant.&#x20;
89043e56-b073-4bda-9271-fe65fa5c485b in de dest tenant.
Consent regelt de beheerder.
```

## Delivered result

Prepared two independent, self-contained PowerShell blocks in `infra/delegated-app-handoff.md` for the confirmed existing source and destination applications. They require an existing delegated administrator context in the correct tenant, merge requested permissions and Web callbacks into current configuration, preserve existing permission declarations and Web redirect URIs, and verify the resulting declarations. The blocks resolve permission IDs from the API service principals and return only configuration and credential-availability metadata. Tenant administrators perform consent separately; the blocks do not issue consent, site grants, credentials or Azure resource changes.

Recorded the confirmed destination delegated client ID in `process.md` and the OpenSpec design; linked the handoff from the infrastructure README. Backend credential configuration, deployment inputs and live task 1.3 acceptance remain pending administrator results. The full change remains at 2/13 completed tasks.

## Validation

PowerShell parsing passed for both blocks. Temporary mocked Graph checks verified additive updates, preservation of existing application permissions and authentication settings, a repeat run without another PATCH, rejection of the wrong tenant before Graph calls, failure before a write when a requested scope cannot be resolved, and correct reporting of credential availability. Git whitespace validation passed. No live tenant requests were executed. Official Microsoft application update, requiredResourceAccess and redirect URI guidance was consulted on 2026-12-11; no Azure MCP best-practices tool was available.

## Follow-up user prompts

```text
waarom zeg je me dan niet dat ik de setupscripts moet draaien?
```

```text
in mijn instructions zou moeten staan dat er een pre en post deploy fase is in de entra. kan je dat terugvinden?
```

```text
nu gaan we verder met het instellen van de apps. laat me de scripts draaien, geef me telkens de command lines.
```

The earlier source-session failure report showed the supplied-token cnnct-mggraph login rejected by the newly introduced AuthType=Delegated check. That failure payload is summarized here; this is not a verbatim copy of that earlier message.

## Correction and operator-driven continuation

Replaced the long inline configuration blocks with calls to the existing `infra/scripts/entra.ps1` entrypoint and its two phases. Added an explicit Source/Destination side so either tenant can run each phase independently. PreDeploy configures permission declarations and persists verified object IDs; PostDeploy consumes the existing Bicep hostname to add and verify the corresponding Web callback. Existing trial site-grant mode remains available without Side. The known destination delegated client ID is now in the tracked instance handoff.

The setup uses the existing Get-MgContext tenant/readback pattern and supports UserProvidedAccessToken. The internal helper is called only by the existing entrypoint, preserving phase ordering and avoiding a third setup phase or another operator entrypoint. Consent and credential delivery remain operator-owned. The first user command is source PreDeploy in the current PowerShell session, with subsequent commands given after reviewing its output.

PowerShell syntax checks passed and all 21 Pester checks passed, covering the supplied-token regression, foreign-tenant rejection, app-only contexts, phase separation, callback readback and repeat behavior, plus the original trial tests. Initial test failures came from fixture scope when moving from inline blocks to a script and an incomplete expected callback URL; both test issues were corrected. PSScriptAnalyzer was unavailable and is recorded in environment-todo.md. No live tenant changes were executed by the agent. Task 1.3 remains open for operator execution and live acceptance.

## Secret deployment steering

```text
dit zou ook ergens in de instructions moeten beschreven zijn.
```

```text
iets met bicep deploysecrets
```

The operator returned verified source and destination phase summaries and a source-consent screenshot. The destination callback was set successfully; the destination still had no unexpired client credential. Recorded those non-secret results and the verified destination application object ID in project documentation and the instance handoff.

Followed the existing shared Bicep secret-deployment instructions: added the destination secure parameter, vault secret, destination client setting and versionless Function reference to the existing main.bicep/deploy.ps1 route. The single DeploySecrets switch now validates both declared inputs, passes literal values through environment-backed secure parameters, restores process environment changes and checks authorized readback using in-memory hashes. With the switch off, it requests no secret input and performs no secret writes/readback. No Key Vault CLI write path, RBAC elevation or credential rotation was introduced.

Added an explicit CreateClientSecret option to Destination PreDeploy for the first credential only. It refuses existing credentials or an existing input, keeps the one-time value in the named current-process input and returns only safe metadata. Ordinary phase calls never create credentials. The subsequent Bicep deployment requires the existing source value too; if unavailable, it must come from an authorized secure handoff rather than automatic replacement. The agent did not issue credentials or deploy secrets. The next operator command deliberately creates the first destination credential in the existing destination Graph session.

Validation: Bicep template and parameter compilation passed using empty secret inputs; both compiled secret resources are guarded by deploySecrets. Native PowerShell syntax checks passed. Pester passed 33 checks; the destination-only issuance case is marked not applicable for the source test instance. Tests verify literal special-character and Unicode input transfer, secret-free ordinary deployments, missing-input rejection, environment restoration, both readback warnings, explicit first-credential issuance and refusal to repeat or issue in PostDeploy. The first issuance mock needed its typed URI converted to a string; production behavior was unaffected. PSScriptAnalyzer remains unavailable. No live secret delivery or delegated runtime acceptance has been claimed.

## Explicit source credential request

```text
ok, maar zorg eerst dat het entra.ps1 op de source een secret aanmaakt.
```

Extended the existing CreateClientSecret switch to Source PreDeploy. The explicit source request adds a 90-day credential without revoking earlier credentials and retains the one-time value only in SPMOVE_SOURCE_CLIENT_SECRET in the operator's PowerShell process. Source and destination input variables are selected by side. A populated matching input blocks issuance, and a deterministic managed source credential name blocks duplicate issuance after a lost process value. Destination first-credential safeguards are retained. The next operator actions are source Graph sign-in in the same PowerShell process and Source PreDeploy with CreateClientSecret. The agent did not issue credentials, deploy secrets or change the destination sign-in architecture.

Validation: native PowerShell parsing and all 36 Pester checks passed. Both side-specific issuance cases now run, including preservation of earlier source credentials, correct environment-variable selection, no secret value in the returned summary, no issuance with an existing input, no deletion, duplicate prevention across a lost session value and rejection in PostDeploy. Git whitespace validation passed. PSScriptAnalyzer remains unavailable as previously recorded.

## Reported deployment and unavailable verification

User-reported output excerpt, verbatim:

```text
Deployment spmove-20261211-071432 completed.
WARNING source-client-secret unverified. Operator review required.
WARNING destination-delegated-client-secret unverified. Operator review required.
```

The operator reported a completed secret deployment, with both value readbacks unverified. No mismatches or failed deployment were reported. Inspection confirmed that the script discarded CLI stderr, hiding the diagnostic reason. Changed readback to capture the CLI response privately and report only a recognized service-code allowlist or a generic failure category. Raw diagnostics, secret values and hashes are never printed. This does not retry deployment, change access or assume whether networking or authorization caused the live failure.

Validation: eight focused deployment checks passed, including literal value handling, both warnings, recognized error-code reporting and suppression of unknown/raw diagnostic content. Native PowerShell syntax and git whitespace checks passed. A synthetic native-process stderr/exit-code check also confirmed the redirection path. No live vault read was performed by the agent. The next operator command is a metadata-only read of the source secret to establish the actual failure reason. PSScriptAnalyzer remains unavailable as previously recorded.

## Independent source sign-in callback repair

User prompts, verbatim:

```text
check eens goed in de poc, want het heeft gewerkt.
```

```text
is in een van de vorige commits
```

```text
los je dat op dat het hier ook werkt? en keep it safe, let op met access tokens. kijk eens hier, daar zit ook zoiets in, een aparte authenticatie naar een backend [https://github.com/cxnmsp/cxnmsp-panel](https://github.com/cxnmsp/cxnmsp-panel)
```

Earlier browser evidence contained an authorization code. That credential is omitted here; no live authorization response, cookie or token was used by the agent or copied into the repository. The operator confirmed their enrolled destination website identity and migrationoperator role through both ARM and the browser. The prior working PoC commit f570fb4 obtained source tokens with client_credentials; that source reader is unchanged. The new eec6fa9 delegated setup flow added separate ownership/grant verification required by this change and returned directly to a protected API route, where the operator saw a platform HTML 401. The exact platform rejection was not traced live.

Read cxnmsp/cxnmsp-panel at commit 1d3220a350a652799daf0fc4da7a3e626875bf68 through the GitHub connector, particularly its CallbackView, router, API service, static routes and token-acquisition ADR. Its independent frontend callback supplies the relevant landing-page pattern. Its frontend token cache and credential diagnostics were not copied. Repaired this project's callback transport using isolated static /auth/source/callback and /auth/destination/callback pages and code-only fragment response mode. The page scrubs the address before any request and relays only code/state (or error/state) through a same-origin authenticated POST. SWA API role rules, linked-backend protection, enrolled operator/Origin checks and one-time owner/tenant/client/expiry/MSAL validations remain in place. Tokens, credentials and PKCE verifier stay server-side; the page has no browser storage or provider/token diagnostics. New callback URIs are added by the established Entra PostDeploy phase, preserving existing Web redirect URIs. The source app-only reader and destination managed identity are unchanged.

Updated process.md, the administrator handoff and design with the callback migration and separate acceptance requirements. No tenant, consent, credential, infrastructure or publication operation was performed by the agent. Task 1.3 remains open for publication and fresh browser acceptance on both sides. The next operator step is source PostDeploy in the matching existing Graph context, followed by destination PostDeploy and publication of both components.

Validation: 57 Python tests, six Node callback tests (run without subprocess isolation), all 37 Pester tests, TypeScript validation and the Vite production build passed. The first real-library test fixture lacked HTTP response headers and was corrected before the final Python run. MSAL emits its general form_post recommendation; the documented code-only fragment transport is deliberate. Build output contains the static page, relay script and route configuration. A local SWA CLI emulator attempt exited before opening a listener, so emulator route acceptance is unverified; no permissions were changed to troubleshoot that environment. Real Entra/SWA browser acceptance still requires operator publication. Whitespace validation passed and all existing history directories have their indexes.
