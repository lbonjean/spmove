# Proposal

## Why

A destination tenant needs to receive SharePoint documents from another tenant while keeping its application permissions limited to selected sites. A small live trial will establish whether users can recover each revision with its original timestamp and the correct destination author under that constraint.

## What Changes

- Let a destination user select the two libraries and submit a copy that continues after sign-out.
- Stage one document and its revisions at a time in private Blob Storage. Track import progress and verify the resulting SharePoint version history.
- Translate source authors using a conversion table. Use the job submitter as the destination author when a mapping is missing or unresolved.
- Provide repeatable Entra and Azure setup for the trial. Exercise the process first with one document containing three distinct revisions and two authors.

## Capabilities

### New Capabilities

- `library-copy` covers submission, authorization, sequential transfer, recovery and verification of document version history across tenants.

### Modified Capabilities

## Impact

New frontend, Function backend, Azure resources and operator scripts. The trial reads the source through Microsoft Graph and tests SharePoint Migration API import into an existing destination library. The operator supplies the site or library URLs and a test document.
