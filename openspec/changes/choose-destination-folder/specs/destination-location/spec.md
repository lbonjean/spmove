# Destination location

## Purpose

Let an authorized operator prepare a destination on the chosen SharePoint site and reliably copy into a specific folder.

## ADDED Requirements

### Requirement: Explicit destination creation

An operator SHALL be able to request a document library on the verified destination site or a child folder in a verified destination library. Creation MUST require a separate explicit action, the current operator and delegated destination authorization and existing ownership checks. It MUST NOT write to the source, grant permissions, create intermediate paths, start a copy, replace existing content or silently change the requested name.

#### Scenario: New library

- **WHEN** the operator creates a document library and the service can verify its drive on that site
- **THEN** the form selects that library at its root and retains the source library selection

#### Scenario: Create a child

- **WHEN** the operator requests a valid child name under an existing destination folder
- **THEN** create one folder and select that folder by its verified identity

#### Scenario: Conflict or inconclusive result

- **WHEN** a name conflicts, a write result is ambiguous or a new drive has yet to appear
- **THEN** offer a safe refresh, avoid blind retries and require a verified destination before copying

#### Scenario: Invalid request

- **WHEN** a request supplies a path as a name, an unrelated drive, a remote item, a non-folder parent or lacks the required access
- **THEN** refuse it without any write and without exposing authentication material

### Requirement: Bounded destination navigation

The operator SHALL be able to traverse verified folders one page at a time, navigate back to an ancestor and see the selected library and path. Opening the form, browsing and preparing an inventory MUST leave SharePoint content unchanged. New choices MUST invalidate incompatible and pending results.

#### Scenario: Browse a large folder

- **WHEN** the operator opens a folder with multiple pages of children
- **THEN** present folder choices and a way to continue even if a page contains only files
- **AND** keep provider continuation links private and bound to the operator, site, drive and parent

#### Scenario: Change library or account

- **WHEN** the selected library, site or signed-in operator changes during navigation
- **THEN** drop the previous folder and never apply a late response to the new context

### Requirement: Destination-bound copy

SPMove SHALL bind a chosen non-root folder to the correct library, verified identity and location across acceptance, confirmation, execution and resumption. A library copy SHALL preserve source-relative paths under this folder. Single-file output SHALL remain within the chosen location. Whole-library reservation, version checks, conditional publication and source protection MUST still apply.

#### Scenario: Nested copy

- **WHEN** the operator copies a source path under a selected destination folder
- **THEN** the resulting path is relative to that folder, existing files retain their safeguards and the job displays its intended destination

#### Scenario: Changed or unverified destination

- **WHEN** the submitted destination is missing, replaced, moved or cannot be verified
- **THEN** block further publication to that location and never fall back to the library root

#### Scenario: No folder selected

- **WHEN** an existing job or a new root submission has no folder binding
- **THEN** retain the original behavior and checkpoint identity

### Requirement: Isolated synchronization state

Selection profiles, synchronization checkpoints, history exclusions and proof for reusing a prior copy SHALL respect the selected destination location. Multiple folders in the same library MUST still share one library reservation.

#### Scenario: Change target between runs

- **WHEN** a previous copy went to folder A and the next submission selects folder B or the root
- **THEN** do not use the first copy's progress or replacement proof to omit or modify files at the new location
- **AND** require an independent baseline for changes at the new location
