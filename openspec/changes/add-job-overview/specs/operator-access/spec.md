# Spec Delta

## Purpose

Let multiple people use the migration application through the destination tenant's Entra app roles while preserving each operator's identity, delegated site access and existing jobs.

## ADDED Requirements

### Requirement: Tenant-bound application roles
The service SHALL authorize users through the configured destination tenant and its existing destination app registration. Only the assigned app roles `Operator` and `Administrator` SHALL confer access. Administrators SHALL also have operator capabilities for their own jobs.

#### Scenario: Role assigned in Entra
- **WHEN** a person assigned only Administrator signs in to the configured application
- **THEN** they can submit jobs under their own identity and access the administrator overview without a separate operator invitation

#### Scenario: No recognized role
- **WHEN** an authenticated person has only a legacy invitation, a directory administrator title or an unrecognized app role
- **THEN** the service denies access to jobs and actions without returning job data

#### Scenario: Untrusted authority
- **WHEN** a caller presents an identity from another issuer or supplies its own user ID, tenant or administrator flag
- **THEN** those values cannot authorize access or elevate privileges

#### Scenario: Role removed
- **WHEN** a former administrator signs in again with only Operator assigned
- **THEN** the service exposes only the privileges of an operator and the interface discards the old administrator view

### Requirement: Stable job ownership
The service SHALL identify the submitting user by the destination tenant and the user's immutable Entra object ID. Existing jobs with an established binding SHALL remain accessible to that person after the sign-in transition. Uncertain ownership MUST never be inferred from a name or email address.

#### Scenario: Returning operator
- **WHEN** an existing submitter signs in through the new provider with the same destination identity but a changed website identifier or username
- **THEN** their previous jobs remain in their personal list without rewriting historical records

#### Scenario: Reused address
- **WHEN** a new account has the same email address as a previous submitter but a different object ID
- **THEN** it inherits none of that submitter's jobs, delegated sessions or private selections

### Requirement: Owner-only operations
The service SHALL authorize every job operation on the server. An administrator's additional rights on other users' jobs SHALL be limited to viewing all user-facing job details and file logs, requesting a stop, archiving and unarchiving. This access MUST NOT expose another user's sign-in state, credentials, reusable selection profile or private service payloads. Neither application role SHALL bypass the existing site access checks.

#### Scenario: Administrative limits
- **WHEN** an administrator requests confirmation, continuation, pause, resume, transfer limit changes, raw diagnostic payloads or a saved selection belonging to another operator
- **THEN** the request is rejected without disclosing private data or changing the job

#### Scenario: Administrator starts a migration
- **WHEN** an administrator submits a new job without the required delegated site access
- **THEN** the same site authorization rules apply as for any other operator

#### Scenario: Supervision with both application roles
- **WHEN** an account assigned both roles opens another submitter's file log
- **THEN** the API authorizes the administrator view using its own current identity and the actual parent job
- **AND** no delegated token, raw provider message, callback parameter or permission to act as the submitter is returned

### Requirement: Independent delegated sessions
The system SHALL keep website sign-in, delegated source access and delegated destination access distinct. It SHALL bind delegated sessions to the signed-in operator and the applicable side, tenant and client. Browser responses and logs MUST exclude tokens and client credentials.

#### Scenario: Concurrent operators
- **WHEN** two operators sign in to the same installation and choose different delegated accounts
- **THEN** each uses only their own delegated sessions and neither can complete the other's callback

#### Scenario: Administrator monitors work
- **WHEN** an administrator opens the overview or stops an operator's job
- **THEN** the operation requires no access to the operator's SharePoint sessions or credentials

### Requirement: Secretless destination authentication
Website sign-in and delegated destination access SHALL use the same destination app registration and distinct trusted managed identities without a destination client secret. The system MUST retain the delegated user's permissions and preserve the existing source and unattended copy identities.

#### Scenario: First login and renewal
- **WHEN** the destination has no configured client secret and the two trusts are valid
- **THEN** website sign-in, delegated destination sign-in and renewal of delegated access succeed under their respective identities
- **AND** a delegated site check still evaluates the signed-in user's rights

#### Scenario: Missing trust
- **WHEN** the trust required for either destination sign-in flow is absent or invalid
- **THEN** the affected flow fails safely without using a stored secret, another user's session or unattended site permissions as a fallback

### Requirement: Repeatable administrator setup
Setup SHALL preserve the existing destination application and unrelated registration settings across repeated runs. It SHALL verify both sign-in callbacks, role definitions and identity trusts. Role assignments, consent, privilege activation and removal of existing credentials SHALL remain separate administrator decisions.

#### Scenario: Repeat setup on a configured installation
- **WHEN** an authorized administrator repeats the setup phases with unchanged inputs
- **THEN** the same roles, callbacks and trusts remain configured without duplicates or changes to unrelated settings
- **AND** the setup neither grants users roles nor creates or discloses a destination secret
