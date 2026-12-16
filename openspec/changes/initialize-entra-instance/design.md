# Design

## Context

Each administrator runs PowerShell in a different Graph session. Bicep needs both application IDs before it can return the hosts and identities for PostDeploy. The old trial selected a reader by a deterministic Graph key, then called site permissions before saving anything.

## Goals / Non-Goals

Allow a new installation to reach the existing deployment and callback checks. Preserve the existing registration and site access boundaries. This change does not perform live installation or grant access.

## Decisions

- Require `-Initialize` on a deliberate first PreDeploy for each side. Source starts with the instance, two tenant IDs and the composite Graph site ID. The site ID is installation data. The Entra operator never has to request site permissions. The destination administrator consumes the verified source record.
- Resolve an existing record by its client ID. Allow an administrator to supply `-ClientId` for an existing app when initializing a side. Without a binding, reuse the immutable `uniqueName` based on instance, opposite tenant and source web ID. Keep the trial reader key. A definite 404 permits a keyed upsert. Never switch to a display-name match or silently recreate a missing bound app or principal.
- Verify the selected application's tenant-local service principal and declared permissions without assigning roles. Reuse the delegated setup for roles, callbacks and identity trusts. Save only verified public identifiers. A retry can recover a directory object created before local persistence.
- Create the initial Bicep parameter file only when missing. Keep environment-based bindings and private storage defaults. Keep the source password opt-in separate from grants. The explicit legacy upgrade option can retain a previous reference without provisioning a destination password.

## Risks / Trade-offs

The site ID must come from a trusted source record. Its syntax is checked offline. Actual site ownership and access are verified separately in SPMove. A partial Graph write can take time to appear. A later invocation uses the same keys and stops on conflicting evidence. Administrators exchange the current instance record in order.
