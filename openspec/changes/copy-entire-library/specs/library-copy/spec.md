# Library copy

## Purpose

Copy the document and folder contents of an explicitly selected library across tenants while retaining verifiable revision history.

## ADDED Requirements

### Requirement: Explicit site pairing and grant diagnostics

The system SHALL offer each operator the registered site pairs they are authorized to use. It SHALL validate the selected sites, libraries and execution identities before accepting a copy. Entering a URL SHALL never create or extend a permission grant.

#### Scenario: An operator chooses an unregistered source site

- **WHEN** the operator enters a URL for ITCE and only devtestspmove is registered for that operator
- **THEN** the UI identifies the source site as unconfigured and starts no transfer

#### Scenario: A configured site lacks its grant

- **WHEN** either execution identity lacks the required access to its selected site
- **THEN** the UI identifies the affected site and denied operation, and no copy starts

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
