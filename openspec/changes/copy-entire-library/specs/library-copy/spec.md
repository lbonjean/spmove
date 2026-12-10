# Library copy

## Purpose

Copy the document and folder contents of an explicitly selected library across tenants while retaining verifiable revision history.

## ADDED Requirements

### Requirement: Tenant-bound site choice and ownership

At “Bibliotheken ophalen” the system SHALL accept source and destination sites chosen within their respective configured tenants without prior pair registration. It SHALL verify delegated sign-in on each side, the configured source client, and site ownership by the operator's respective accounts before offering libraries or allowing any grant write.

#### Scenario: An operator chooses a new pair

- **WHEN** a migration operator signs in through the configured source app in cxnhub.be and a delegated destination session in cxndev.be, and owns both selected sites
- **THEN** the pair is eligible for setup even on its first use

#### Scenario: The source session is missing or belongs to the wrong tenant or client

- **WHEN** the operator requests libraries with an invalid source session
- **THEN** the UI requests the correct source sign-in, retains both URLs and makes no grant changes

#### Scenario: Ownership cannot be established on one side

- **WHEN** either site is outside the configured tenant or the operator has only read or edit access on either site, even with existing runtime grants
- **THEN** lookup identifies the affected side, returns no library choices and starts no grant or copy operation

### Requirement: Owner-authorized runtime grants

The system SHALL allow a verified owner on both sides to establish missing site grants using the respective tenant's delegated management session. It SHALL grant the source reader read on the chosen source site and the destination managed identity fullcontrol on the chosen destination site, reuse matching grants and verify runtime access before accepting a copy.

#### Scenario: Delegated grant setup is denied

- **WHEN** an owner requests a missing grant and consent or effective management permissions are insufficient
- **THEN** the UI reports the affected site, principal and failed operation and starts no transfer

#### Scenario: Grant setup resumes after partial success

- **WHEN** the source grant was established but destination setup failed
- **THEN** retry reuses the verified source grant and checks the destination grant before allowing the copy

### Requirement: Read-only whole-library inventory

The system SHALL inventory the selected source recursively, including empty folders. Before submission it SHALL show the site and library pair, folder count, document count, version count and total bytes across versions, counting the current version once per document. It SHALL flag incomplete enumeration or inaccessible items and require a complete inventory and explicit operator confirmation to start the copy.

#### Scenario: Inspect a library without copying it

- **WHEN** the operator inventories a library containing nested folders, empty folders and two revisions with identical bytes
- **THEN** both revisions count toward the version and byte totals, all user folders are included, and the destination remains untouched

### Requirement: Reproduce and verify the inventoried contents

The system SHALL copy the confirmed inventory into an initially empty destination library, preserve relative paths and empty folders, and verify every document's revision count, labels, bytes, hashes, UTC modification times and resolved authors. It SHALL identify conflicts, changes since inventory and verification failures by path. Success SHALL require all inventoried contents to be accounted for.

#### Scenario: A library contains duplicate filenames in separate folders

- **WHEN** both files are copied, including their available major and minor revisions
- **THEN** both destination paths and their respective histories verify, using the original submitter for unmapped authors

#### Scenario: Destination contents or source revisions change

- **WHEN** the initial destination is nonempty, an unrelated target appears during execution, or the source inventory becomes stale
- **THEN** the job reports the affected library or path and protects existing target content from overwrite

### Requirement: Recoverable library job

The system SHALL expose progress to the authorized job owner after sign-in, resume from persisted per-document progress and reconcile an uncertain import before proceeding.

#### Scenario: Worker restarts after a document import

- **WHEN** the worker restarts with a previously verified document and a second document whose import acknowledgement was lost
- **THEN** it skips the verified document, checks the second document against its recorded intent and avoids duplicate imports or revisions

### Requirement: Bounded library staging

After successful verification the system SHALL remove temporary document bytes, manifests and snapshots asynchronously. For a terminal failed, mismatched or indeterminate job it SHALL make remaining staging eligible for cleanup seven days after the terminal outcome. Private status and comparison reports SHALL remain available after cleanup.

#### Scenario: Operator reviews cleanup

- **WHEN** a terminal job is reopened
- **THEN** the operator can distinguish the copy outcome from pending or completed cleanup and inspect the per-document results
