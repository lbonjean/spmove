# Effective site permissions

## User prompts, verbatim

```text
destination: owner-check (HTTP403)
```

```text
kan je niet gewoon een test doen waaruit blijkt dat ik genoeg trechten heb?
```

```text
ok, doe maar. ik ben aangemeld met lubaz.ps1 daar kan je normaal aan. kan je eens bekijken of je daar zelfstandig zoveel mogelijk mee kan testen, zonder dat je mij nodig hebt, met als doel de deployment van de code te doen. in de resourcegroep van de deployment en op de test target site mag je alles doen wat daarvoor nodig is. je mag geen extra rechten of pim rollen activeren zonder mijn toestemming.
```

## Verification

The browser returned access denied for the Owners role bindings and an effective web mask of High 2147483647 and Low 4294705151. The only omitted bit is [AddAndCustomizePages](https://learn.microsoft.com/en-us/openspecs/sharepoint_protocols/ms-wssfo/e301f73a-002c-40a0-a24d-25a43784e840). Group ownership was independently confirmed via Graph. The Worker now verifies the delegated user's effective permissions after membership, retaining the existing site administrator path and separate runtime grant checks.

81 Python tests and strict change validation passed. Worker publication on 2026-12-12 at 08:54 UTC succeeded with a running host and six functions. Local Python was 3.14 and the package targeted 3.12. Website GET returned 200. Anonymous job requests through SWA and the direct backend both returned 401.

Azure CLI Graph access confirmed the test library and three root items. CLI SharePoint REST returned 401 and Graph site permissions returned 403. These results concern the CLI identity and client context. The app's delegated owner check, grant inventory and preview still require a browser test. No grants, roles, secrets or documents were modified.
