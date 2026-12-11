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
