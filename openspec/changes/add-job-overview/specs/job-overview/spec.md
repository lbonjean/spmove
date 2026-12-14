# Spec Delta

## Purpose

Give operators a personal job list and administrators an installation-wide overview with shared archiving and individual control over whether archived jobs appear.

## ADDED Requirements

### Requirement: Personal and administrative views
The service SHALL offer **Mijn opdrachten** to both roles and **Alle opdrachten** to administrators. The personal view SHALL contain only the current submitter's jobs. The administrative view SHALL cover all user-submitted jobs in the current installation, including historical and single-document jobs. Internal document and package work MUST remain subordinate to its parent.

#### Scenario: Operator attempts to widen visibility
- **WHEN** an operator requests another user's jobs or the administrator view, including through a direct request or a saved filter
- **THEN** the service denies the wider request without disclosing rows, counts or filter options belonging to other users

#### Scenario: Administrator changes views
- **WHEN** an administrator switches from the personal to the all-jobs view with archived jobs included
- **THEN** each eligible job from all submitters appears once, including jobs from former users
- **AND** internal package and document work is excluded from the list

### Requirement: Useful and bounded job summaries
The administrator overview SHALL identify the job, submitter, source and destination, state, last update and available progress, transfer and outcome counts. It SHALL support filtering by submitter, status, source and destination. Cross-owner summaries MUST exclude file-level details, private logs, session data and controls reserved for the submitter.

#### Scenario: Find an active transfer
- **WHEN** an administrator combines a submitter, status and library filters
- **THEN** only matching authorized jobs appear and the filters remain applied during automatic refresh

#### Scenario: Review a failed job
- **WHEN** an administrator inspects a different operator's failed copy
- **THEN** the summary shows safe failure information and available totals without naming individual files or exposing private diagnostics

#### Scenario: Access changes during refresh
- **WHEN** a user signs out, switches accounts or loses access to the administrator view
- **THEN** previous privileged rows and filter choices are cleared and a late response cannot restore them

### Requirement: Shared archive state
Operators SHALL be able to archive and unarchive their own settled jobs. Administrators SHALL be able to do the same for any settled job in the installation. The archive state SHALL be shared by all viewers. Pending work, unconfirmed previews, jobs being stopped and uncertain imports MUST remain visible for follow-up.

#### Scenario: Archive a completed job
- **WHEN** the owner archives a completed job
- **THEN** the job disappears from both default views on refresh and remains retrievable with archived jobs included

#### Scenario: Administrator restores another user's job
- **WHEN** an administrator chooses **Uit archief halen** on a different operator's archived job
- **THEN** the job reappears in that operator's default list and the administrator's all-jobs view without starting any work

#### Scenario: Archive a settled unsuccessful job
- **WHEN** an authorized user archives a stopped or failed job with no outstanding work or uncertain results
- **THEN** its final status remains available when viewing the archive

#### Scenario: Invalid archive request
- **WHEN** an operator targets a different owner's job or an authorized user tries to archive a job still requiring reconciliation
- **THEN** the service rejects the change and leaves the job visible under its previous access rules

### Requirement: Personal archive filter
Both views SHALL offer **Gearchiveerde opdrachten tonen**. The checkbox SHALL initially be clear for a new viewer. Enabling it SHALL add authorized archived jobs to the current results with a visible archive indicator. The preference SHALL be remembered separately for each viewer and SHALL never change a job's archive state.

#### Scenario: Different viewers share a browser
- **WHEN** one operator enables the checkbox and another account subsequently signs in
- **THEN** the second account sees only its own preference and authorized results
- **AND** returning to the first operator restores that operator's preference

#### Scenario: Toggle while filtering
- **WHEN** an administrator enables and then clears the checkbox with status and submitter filters applied
- **THEN** matching archived jobs appear alongside matching current jobs and then disappear again
- **AND** nobody else's results or filter preferences change

### Requirement: Archive integrity and accountability
Archiving and unarchiving SHALL affect visibility alone. Each effective change SHALL record the actor, job, action and time. Retries MUST be idempotent and stale requests MUST NOT overwrite a newer decision. Archiving MUST preserve job ownership, outcomes, content, synchronization history and existing retention policies.

#### Scenario: A request is repeated
- **WHEN** the same archive request is retried after a lost response
- **THEN** the job remains archived with one effective archive event and unchanged copy results

#### Scenario: Stale archive action
- **WHEN** another viewer has already restored the job and an older archive request arrives
- **THEN** the newer state is preserved and the caller can refresh the current view

#### Scenario: Later synchronization
- **WHEN** a previous successful migration has been archived and a subsequent change-only job starts
- **THEN** the prior checkpoint and verified destination evidence remain usable under their existing rules
