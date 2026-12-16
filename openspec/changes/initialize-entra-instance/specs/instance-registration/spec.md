# Spec Delta

## Purpose

Allow two administrators to prepare a new SPMove installation from separate existing Graph sessions without granting access to a SharePoint site.

## ADDED Requirements

### Requirement: Explicit tenant initialization
PreDeploy SHALL initialize one explicitly selected side at a time. It SHALL verify the existing Graph tenant before directory changes and bind the installation to two distinct tenants and a source site identifier. It MUST NOT authenticate, query or change site permissions, grant consent, assign roles, activate privileges or issue credentials implicitly.

#### Scenario: Initialize a new reader
- **WHEN** an administrator initializes Source with a valid instance, tenant pair and composite source site ID
- **THEN** the script prepares a single-tenant registration and service principal in the verified source tenant, verifies the required permission declarations and saves their non-secret identifiers
- **AND** ordinary setup with no handoff or a mismatched account cannot change directory objects

#### Scenario: Initialize the destination
- **WHEN** the destination administrator initializes Destination from the verified source handoff
- **THEN** the script prepares a distinct application and service principal with the delegated permissions and user role definitions, preserves the source and creates no destination password

### Requirement: Safe recovery of existing identities
Initialization SHALL reuse an explicitly selected or previously bound application by client ID and otherwise use an immutable instance key. It MUST reject conflicting identities and preserve unrelated configuration and the previous verified handoff on failure.

#### Scenario: Interrupted reader setup
- **WHEN** the trial created the source registration before a rejected site-permissions call
- **THEN** initialization finds that registration by the same key and reuses or completes its service principal without duplicating either object

#### Scenario: Mismatch or denied read
- **WHEN** an identity, site or tenant conflicts, a lookup fails with an authorization error or a recorded object is missing
- **THEN** the script stops without creating a replacement or saving an unverified binding

### Requirement: Deployable handoff
Setup SHALL produce instance-specific Bicep parameters without overwriting existing customization. Deployment SHALL require both verified sides and use only the source secret input when expressly requested. PostDeploy SHALL remain bound to the installation and its deployed identities.

#### Scenario: Repeat an installation
- **WHEN** an administrator repeats initialization with the same inputs
- **THEN** registration IDs, role definitions, local customizations and unrelated settings remain intact
- **AND** subsequent ordinary PreDeploy and PostDeploy retain their existing purpose
