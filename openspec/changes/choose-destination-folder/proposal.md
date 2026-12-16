# Destination libraries and folders

## Why

Operators now have to prepare a document library outside SPMove and can only copy to its root. They need a safe way to prepare a destination on the chosen site and keep several copies in separate folders.

## What Changes

- Allow an authorized operator to create a document library on the verified destination site.
- Browse existing destination folders, create a child on explicit request and show the selected path. Keep the library root as the default.
- Apply the chosen location consistently to a single file, an inventory and confirmed copy, direct current and history copies, saved selections and subsequent changes.
- Retain the current protection of existing documents, whole-library reservation, identity checks and independent source access. A missing or changed destination blocks the operation.

## Capabilities

### New Capabilities

- `destination-location` covers delegated destination preparation, choosing and verifying a folder and isolating copy state by location.

### Modified Capabilities

None. The active library copy, job overview and selection proposals have no published baseline. Their existing safeguards still apply.

## Impact

The Vue form, linked operator API, destination Graph client, Worker paths, profile and checkpoint identity, summaries, tests and operator instructions change. This requires no source writes, new grants, credentials or background copies.
