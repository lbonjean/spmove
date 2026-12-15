# Spec Delta

## Purpose

Let the owner pause and resume a library copy. Let authorized users stop migration work while protecting existing files and accounting for imports already sent to SharePoint.

## ADDED Requirements

### Requirement: Reversible owner pause

The service SHALL offer **Pauzeren** to the submitter of an open queued or running library copy in **Mijn opdrachten**. An accepted pause SHALL persist the actor, time and revision, block new work and show **Wordt gepauzeerd** while earlier admissions settle. The service MUST retain the destination claim, original selection, saved progress, package identities and last successful checkpoint. It SHALL offer **Hervatten** only to the same owner after safe settlement.

#### Scenario: An accepted import is still running
- **WHEN** the owner pauses while SharePoint is processing a submitted package and an old message is delivered again
- **THEN** the Worker follows the original import to a safe outcome and admits no new download or import
- **AND** it shows **Gepauzeerd** only after all outstanding work has settled

#### Scenario: Resume after restart
- **WHEN** the submitter resumes a safely paused copy with its original destination reservation intact
- **THEN** the same job continues from the saved progress, without repeating a completed publication or resetting the selection
- **AND** a repeated request cannot resume the job twice

#### Scenario: The caller or job is ineligible
- **WHEN** a different user, including an administrator, attempts to pause or resume the owner's job
- **THEN** the action is refused and the control record stays unchanged
- **AND** inventory, previews, single documents and terminal jobs never offer copy pause or resume controls

#### Scenario: The outcome remains uncertain
- **WHEN** an earlier submission cannot be reconciled or the destination reservation cannot be proven
- **THEN** the job cannot resume and retains available evidence for review

#### Scenario: Stop while paused
- **WHEN** the owner or an administrator confirms a permanent stop during or after a pause
- **THEN** the stop supersedes the pause and a delayed resume cannot restart the job

### Requirement: Authorized stop requests
The service SHALL allow an operator to stop their own open jobs and an administrator to stop any open job in the installation. This covers queued jobs, inventory, pending previews, single-document transfers and library copies in all revision modes, including copies that are pausing or paused. The interface SHALL ask for confirmation identifying the job and owner and explaining the effect on work already submitted.

#### Scenario: Operator stops an inventory
- **WHEN** an operator confirms cancellation of their own inventory
- **THEN** the inventory stops without starting a copy and the cancelled result remains available

#### Scenario: Administrator stops another operator's copy
- **WHEN** an administrator confirms a stop for another operator's running copy
- **THEN** both viewers see the stop request and the original submitter remains the owner

#### Scenario: Operator attempts to stop someone else's work
- **WHEN** an operator supplies a different owner's job identifier directly
- **THEN** the service rejects the request without revealing the job's existence or changing its state

#### Scenario: Stop declined
- **WHEN** the user dismisses the confirmation
- **THEN** the job continues unchanged

### Requirement: Durable stop decision
An accepted stop SHALL persist across sign-out, restarts and repeated delivery. It SHALL record the requesting identity and time once. A stop and a competing completion or confirmation MUST have an unambiguous order. A previous final result MUST never be overwritten by a late request.

#### Scenario: Repeated stop after restart
- **WHEN** the owner and an administrator both request a stop and the service restarts after acceptance
- **THEN** the first accepted decision remains authoritative with one stop event and the original actor

#### Scenario: Stop competes with preview confirmation
- **WHEN** a stop is accepted before the preview can be confirmed
- **THEN** confirmation cannot launch a copy and the closed preview can be archived

#### Scenario: Completion wins
- **WHEN** an authorized stop reaches a job that has already completed
- **THEN** the service reports the existing result without changing it to stopped

### Requirement: Halt new work
After accepting a stop the system SHALL admit no new inventory, downloads, packaging, imports or independent destination writes for that job. Work already underway SHALL reach a safe boundary. Outstanding actions MUST be limited to settling earlier admissions, protecting content and recording outcomes. Other jobs MUST continue normally.

#### Scenario: Queued work arrives after acceptance
- **WHEN** a worker receives an old download, package or import request after a stop has been accepted
- **THEN** the stale request cannot start new transfer work, including after redelivery

#### Scenario: Prepared package
- **WHEN** a package is ready but has no prior authorization to submit at the time of the stop
- **THEN** it is never submitted and its documents are reported as unprocessed

#### Scenario: Unrelated transfer
- **WHEN** a different job is using the same processing queues
- **THEN** stopping the selected job leaves the other job and its queued work intact

### Requirement: Settle outstanding imports
The service SHALL show **Wordt gestopt** while outstanding work is being resolved. It SHALL track already submitted imports through their required verification and safe finalization without submitting them again. If the result cannot be established, it SHALL show **Handmatige controle nodig** and protect the destination against competing writes.

#### Scenario: SharePoint has accepted a package
- **WHEN** a stop is requested while an earlier import is still running
- **THEN** the service tracks that import until its outcome is known and reports any completed files
- **AND** the destination remains reserved while an outstanding import can still affect it

#### Scenario: Submission response is lost
- **WHEN** the service cannot tell whether an in-flight import reached SharePoint
- **THEN** the service reports the uncertainty, retains the relevant evidence and reservation, and permits neither blind resubmission nor archiving

### Requirement: Safe partial result
A stopped copy SHALL show **Gestopt** only after all outstanding work is settled. It SHALL preserve previously copied files, existing destination protections, source immutability and the last successful synchronization checkpoint. Results SHALL distinguish confirmed outcomes from unprocessed work without inventing a total. A stopped job MUST NOT resume automatically.

#### Scenario: Partially copied library
- **WHEN** the job stops after some documents have been published and other documents remain unprocessed
- **THEN** the final summary preserves confirmed counts and identifies unfinished work without counting it as a failure or a successful skip
- **AND** the destination reservation is released only when safe and the previous synchronization point is unchanged

#### Scenario: Discovery was incomplete
- **WHEN** the service stops before it knows the number of remaining documents
- **THEN** the summary reports known outcomes and states that remaining work is unknown

#### Scenario: Late retry
- **WHEN** delayed work or a previous continuation request reaches a stopped job
- **THEN** no copy restarts and archived or visible results remain unchanged
