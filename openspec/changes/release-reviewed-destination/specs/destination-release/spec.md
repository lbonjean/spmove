# Spec Delta

## Purpose

Let the submitting operator reuse a destination library after an archived import review has reached a safe boundary.

## ADDED Requirements

### Requirement: Explicit release of an ended review
The system SHALL offer **Reservering vrijgeven** to the submitter in **Mijn opdrachten** for an eligible archived library review. It MUST require confirmation identifying the job, destination and irreversible effect. Archiving alone MUST preserve the reservation.

#### Scenario: Confirmed release
- **WHEN** the owner confirms the release of a reserved archived review whose retained imports have all ended and have no outstanding placement
- **THEN** the destination becomes available for folder creation or a new copy, subject to normal checks
- **AND** the archived job retains its warning, files, evidence and counts with a visible release indicator

#### Scenario: Cancelled release
- **WHEN** the owner dismisses the confirmation
- **THEN** no release is requested

#### Scenario: Reservation blocks a folder
- **WHEN** a folder creation is blocked by a reservation
- **THEN** the interface explains where to find an eligible archived review without disclosing other users' job details

### Requirement: Permanent closure and exclusive access
The service SHALL check the current owner, installation, revision, complete assignment evidence and original reservation before release. It MUST preserve an active, unacknowledged, mismatched or otherwise unsafe reservation. The decision SHALL be durable, auditable and idempotent and MUST NOT start work.

#### Scenario: Another viewer
- **WHEN** a different operator or administrator attempts to release someone else's job
- **THEN** the service rejects the request without altering the reservation

#### Scenario: Inconsistent or active work
- **WHEN** a saved import lacks a matching end event, assignments changed, a placement may be outstanding or the job still has recovery work
- **THEN** the reservation stays in place even if an earlier overview offered the action

#### Scenario: Release replay or stale request
- **WHEN** a prior release is retried or a stale view requests release after another job has reserved the library
- **THEN** the newer reservation remains intact and no duplicate decision is recorded

#### Scenario: Restored review
- **WHEN** a released job is shown again or an old queue message arrives
- **THEN** it cannot resume, reacquire the destination or publish staged files
