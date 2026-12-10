# Library copy

## Purpose

Copy documents between SharePoint tenants so destination users can retrieve their revisions and see when and by whom each was created.

## ADDED Requirements

### Requirement: Authorized submission
The system SHALL accept a source and destination library from an authorized destination-tenant user, validate the selected sites, library settings, execution identities and fallback user, and return a durable job ID upon acceptance.

#### Scenario: Operator supplies site URLs
- **WHEN** an authorized submitter provides the two configured site URLs
- **THEN** the system offers the accessible libraries and validates the selected pair before accepting the trial document

#### Scenario: Site grant missing
- **WHEN** the execution identity lacks its required destination site grant
- **THEN** submission identifies the affected site and operation and starts no transfer

### Requirement: Unattended sequential transfer
The system SHALL process at most one document at a time per job, stage its revisions in temporary private storage, and make progress and results available to the authorized submitter after sign-in.

#### Scenario: Browser closed
- **WHEN** the submitter signs out after submission
- **THEN** the job continues and its status can be retrieved on return

#### Scenario: Interrupted import
- **WHEN** a worker restarts after dispatching an import
- **THEN** it reconciles the import before proceeding, avoids duplicate revisions and reports an uncertain outcome if reconciliation is inconclusive

### Requirement: Destination version fidelity
The system SHALL declare success only after verifying that the destination history contains exactly the expected revisions with matching bytes, labels, original version timestamps and resolved destination authors.

#### Scenario: Trial with major and minor revisions
- **WHEN** revisions 1.0, 1.1 and 2.0 have distinct contents and timestamps
- **THEN** each revision can be retrieved from the destination with its expected contents, label, author and timestamp

#### Scenario: Metadata mismatch
- **WHEN** an import finishes but any revision differs
- **THEN** the report identifies the affected revision and field and the job does not report success

### Requirement: Per-version author conversion
The system SHALL assign the mapped destination user to each revision. An absent mapping or a confirmed missing target account SHALL substitute the destination user who submitted the job and record the original identity, document and revision in the report.

#### Scenario: Two authors, one mapping
- **WHEN** a trial document has revisions from a mapped author and an unmapped author
- **THEN** the mapped revisions show the mapped user and the others show the original submitter, including after a worker restart

#### Scenario: Lookup interrupted
- **WHEN** a transient service error prevents resolving a mapping
- **THEN** the worker retries or reports the error without treating the lookup as a confirmed missing user

### Requirement: Repeatable tenant-scoped setup
The trial SHALL provide operator scripts for app registration, resource deployment and site grants that reuse existing configuration, protect secrets and keep the destination application permission limited to selected sites.

#### Scenario: Repeat installation
- **WHEN** an authorized operator reruns setup for the same instance and tenants
- **THEN** existing registrations and grants are reused and the source secret remains valid

#### Scenario: Unexpected tenant
- **WHEN** the active Graph context differs from the tenant selected for the setup step
- **THEN** the script stops before modifying the directory
