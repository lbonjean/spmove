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
