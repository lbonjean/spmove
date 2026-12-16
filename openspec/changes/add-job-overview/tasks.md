# Tasks

## 1. Prepare the existing destination app and managed identities

- [x] 1.1 Extend the destination PreDeploy path in `infra/scripts/entra.ps1` and `delegated-application.ps1` to reconcile the two user app roles on the existing registration. Cover stable IDs, conflicts, reruns, wrong tenant, preserved permissions and no role assignment or secret creation in Pester.
- [x] 1.2 Add the dedicated SWA user-assigned managed identity and instance-specific sign-in settings to `infra/main.bicep`. Build the template and verify the SWA receives only its own identity, the existing Function identity remains attached and neither receives extra data access.
- [x] 1.3 Extend the non-sensitive handoffs in `deploy.ps1` with both identities' client and principal IDs. Test valid output, mismatched subscriptions, swapped identities and missing fields without exposing credentials.
- [x] 1.4 Extend destination PostDeploy to merge both Web callbacks and federated trusts. Test exact issuer, subject, audience and registration readback, repeat execution, preserved unrelated entries and no source-side changes in `delegated-handoff.Tests.ps1`.
- [x] 1.5 Update `infra/README.md` and `infra/delegated-app-handoff.md` with separate PreDeploy, deployment, PostDeploy and administrator assignment instructions. Verify the commands against the parameter sets and fixture handoffs.

## 2. Establish trusted sign-in and preserve delegated access

- [x] 2.1 Implement the platform-only role assignment function and private identity bindings. Test valid operator, administrator, combined, absent, obsolete and foreign roles, mismatched IDs, denied rebinding and redaction of callback data.
- [x] 2.2 Publish the instance-bound SWA issuer, managed identity settings reference, role function and ordered route rules. Extend `publish.Tests.ps1` to inspect the effective configuration, both static callback protections and rejection of an unresolved or wrong tenant.
- [x] 2.3 Replace the manual operator lookup in `operator_api.py` with the verified principal and binding. Add tests for two operators, one administrator, a roleless user, an invitation-only user, a stale privilege, a forged identity and an invalid write origin.
- [x] 2.4 Separate trusted installation defaults from invitation enrollment in `register-operator.ps1` or its replacement. Test fresh installation and upgrade with preserved origin, source and destination boundaries and author mapping, without requiring manual user registration.
- [x] 2.5 Use the Function identity's on-demand client assertion for destination redemption and renewal in `site_access.py`. Extend `test_site_access.py` to exercise both token requests, failed trust, expired state, cross-account callback denial and unchanged source credentials with a simulated transport.
- [x] 2.6 Enforce owner-only confirmation, continuation, pause, resume, transfer settings, private service data and delegated operations. Test direct cross-owner requests under both roles and confirm that administrators still undergo site checks for their own submissions.
- [x] 2.7 Document login, account switching and assignment removal in `process.md`. Verify with fixtures that the same tenant and object ID recover prior jobs after a username change and a reused email cannot inherit them.

## 3. Add durable job controls and the multiuser overview

- [x] 3.1 Add a versioned per-parent control record and conditional decision writer with actor, timestamp, action and idempotency key. Test conflicting revisions, lost responses and audit replay with no duplicate effective events.
- [x] 3.2 Implement repeatable initialization and repair for historical parent jobs. Verify known legacy ownership, missing tenant provenance, former users, child exclusion and a second run with no changes to results, sessions or checkpoints.
- [x] 3.3 Maintain paged parent summaries from job creation, coalesced progress updates and dispatcher reconciliation. Verify index recovery after interruption and bounded list reads as document and child counts grow.
- [x] 3.4 Keep the personal list and add the restricted all-jobs API with filters and scoped continuations. Test access before counts and pagination, private field removal, no cross-user filter leakage and a denied continuation from another view.
- [x] 3.5 Add **Mijn opdrachten** and **Alle opdrachten**, submitter, status, source and destination filters and permitted actions in Vue. Verify active-first ordering, refresh of only the visible view, late-response rejection and clearing on identity changes with frontend tests.
- [x] 3.6 Update `process.md` with the permission matrix and visible summary fields. Compare the examples with the personal and administrative response fixtures.
- [x] 3.7 Show all user-facing job details and the bounded **Bestandslogboek** tab to the submitter and installation administrators. Verify document paths, version labels, role changes, viewer isolation, the final log refresh and the absence of delegated secrets and private profile data.

## 4. Pause, resume and stop jobs safely across Worker stages

- [x] 4.1 Add authorized stop and preview-close actions, preserving owner inventory cancellation. Extend `test_inventory_cancel.py` and `test_operator.py` with administrator access, another owner's denied request, duplicate requests and confirmation or completion races.
- [x] 4.2 Gate dispatch, inventory, direct enumeration, lookahead and refill on the current parent decision. Verify with Worker and pipeline tests that a stop survives restarts, affects only the selected job and prevents fresh discovery or transfers.
- [x] 4.3 Bind package admission and single-document submission to the durable stop decision. Test a prepared but unsent package, a stop during dispatch, stale queue delivery and a lost submission response without a duplicate SharePoint import.
- [x] 4.4 Continue status polling, required verification and safe completion only for outstanding work. Simulate accepted, failed and ambiguous imports and assert correct destination protection, preserved evidence and reservation handling.
- [x] 4.5 Persist the final partial outcome and suppress automatic recovery or later confirmation of stopped work. Verify unchanged checkpoints, known and unknown remaining counts, no double publication and conditional release of only the original destination claim.
- [x] 4.6 Add the Dutch confirmation, **Wordt gestopt**, **Gestopt** and review states to the interface and `process.md`. Verify dismissal sends no action, repeated clicks are safe and two viewers see the same decision.
- [x] 4.7 Add durable owner pause and resume decisions. Verify rejected cross-owner operations, delayed messages, outstanding imports, restart, original claims and checkpoints, competing stop requests and the Dutch controls in the browser.

## 5. Archive and restore settled jobs

- [x] 5.1 Add authorized archive and unarchive operations with explicit desired state and expected revision. Test owner and administrator actions, foreign-owner denial, repeated requests, stale decisions and refusal during active or unresolved work.
- [x] 5.2 Apply shared archive visibility before paging and counting in both views. Verify jobs without an archive flag start visible and that toggling visibility leaves outcomes, cleanup, rate history, future comparisons and delta checkpoints unchanged.
- [x] 5.3 Add **Archiveren**, **Uit archief halen**, an archive indicator and **Gearchiveerde opdrachten tonen**. Test the default unchecked state, independent preferences on a shared browser, retained filters and synchronized visibility after another user changes a job.
- [x] 5.4 Document the difference between filtering, restoring visibility and restarting a job in `process.md`. Walk through the examples with two users and verify that no archive action submits work or deletes content.

- [x] 5.5 Support reversible archival of idle previews and completed library reviews. Verify legacy projections, confirmation exclusion, retained claims and active job denial.

## 6. Verify cutover and retire the destination secret dependency

- [x] 6.1 Rehearse the upgrade and rollback against existing job fixtures with old and new consumers. Prove that accepted stops, archive decisions, owner bindings and outstanding imports survive and that incompatible consumers cannot restart work.
- [ ] 6.2 In an authorized test deployment, verify real SWA sign-in with two operators, an administrator and a roleless user. Check account switching, fresh sign-in after removal, blocked direct backend and role-callback access, both delegated flows and destination renewal with the destination secret unavailable. Record only sanitized evidence.
- [ ] 6.3 After the federated flows pass, remove destination secret creation, prompts, parameter inputs, vault deployment, verification and runtime references. Extend `deploy-secrets.Tests.ps1` and setup tests to verify source-only `-DeploySecrets`, no fallback or credential deletion, and update the deployment runbook to match.
- [ ] 6.4 Exercise an authorized live copy through pause, resume, stop, settlement, file log review, archive and restoration with concurrent viewers. Record refresh cost and copy throughput against the same live workload without the administrative view.
- [x] 6.5 Run the frontend build and tests, Python suites, infrastructure tests, strict OpenSpec validation and isolated browser exercise. Record the [local workload comparison and outstanding live checks](../../../.development-history/2026-12-14-feat-integrate-job-overview-and-selection/research/verification.md) separately from real tenant acceptance.
