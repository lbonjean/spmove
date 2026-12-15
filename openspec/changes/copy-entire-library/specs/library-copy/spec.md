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

### Requirement: Source document immutability

The system SHALL treat source files as read-only during setup, inventory, copying, comparison, retries, recovery and cleanup, regardless of the effective permissions of any user or application. This covers contents, names, locations, metadata, permissions, checkout state and version history.

#### Scenario: An identity can write to the source

- **WHEN** a copy runs or resumes with an identity that has source write access
- **THEN** it issues no source file mutations, including writes of progress markers, check-ins, publishing, moves or deletions

#### Scenario: A source revision changes during transfer

- **WHEN** another user edits a source file after inventory
- **THEN** the job records the discrepancy and preserves that user's edit and all source revisions

### Requirement: Read-only selection and preview

The system SHALL offer unlimited documents or a positive document limit and full history or current version only. It SHALL preserve a deterministic selection across preview, confirmation and recovery. The preview SHALL identify the selected libraries, document count and volume of selected revisions. Incomplete enumeration SHALL block the optional preview-based confirmation. An unreadable folder attribute alone SHALL allow confirmation with a warning.

#### Scenario: A trial is limited to ten documents

- **WHEN** a library contains more than ten documents and the operator sets the limit to ten
- **THEN** the same ten documents across the folder tree are compared and processed, including any skipped files, and preview makes no destination writes

### Requirement: Selected revision fidelity

The system SHALL preserve relative paths and verify selected source content, UTC timestamps and resolved authors. Full-history copies SHALL preserve available revision labels and history. Current-only copies SHALL transfer only the current source revision and preserve existing destination history. Unlimited copies SHALL also preserve empty folders. The explicit import trust requirement defines the limited exception for observed metadata differences on new files.

#### Scenario: Only the current draft is selected

- **WHEN** the current version is 5.1 and five older revisions exist
- **THEN** the job counts and copies only the 5.1 payload for a new file and verifies that the single destination revision represents that source revision

### Requirement: Folder attribute fidelity

For each selected folder, the system SHALL inventory its source attributes read-only, reproduce all transferable metadata values including folder color, and verify them by destination readback. This applies to both revision modes. An attribute that cannot be read, represented, written or verified SHALL generate a private job-log warning. The job SHALL continue with the remaining attributes and contents.

#### Scenario: Nested, empty and selected ancestor folders

- **WHEN** a whole-library job includes an empty colored folder and a nested folder with custom metadata
- **THEN** both folders are reproduced with their values, including an explicit color or the default color state
- **AND** a capped run applies the same checks to the ancestors of its selected documents

#### Scenario: A folder color changes between copies

- **WHEN** only the source color changed since the last verified copy and the destination folder still matches the previous snapshot
- **THEN** the job updates and verifies only the folder change, and writes no document revision

#### Scenario: A folder differs at the destination

- **WHEN** a destination attribute differs and no verified baseline establishes a source-only change
- **THEN** the job preserves the destination value and counts a folder conflict; matching values require no write

#### Scenario: An attribute cannot be represented

- **WHEN** the destination lacks a compatible field or the service cannot set or verify the source color
- **THEN** the job logs the folder path, attribute, failed operation and reason, processes the remaining attributes, folders and documents, and finishes as completed with warnings if all other work succeeds
- **AND** the UI shows an aggregate warning count while the details remain in the job log

### Requirement: Direct current copy

The operator SHALL be able to start an unlimited current-only copy after confirming both libraries, without waiting for a full inventory or revision preview. The worker SHALL process and checkpoint a bounded page before reading the next, preserve empty folders and relative paths, and verify each published document. Preview and single-document submission through the SWA SHALL remain available.

#### Scenario: First page

- **WHEN** the operator starts the direct copy and the source has multiple pages
- **THEN** the first page can publish verified current files before later pages are enumerated and earlier revision payloads are never requested

### Requirement: Incremental synchronization

The service SHALL persist a private Graph delta link bound to both tenants, sites and libraries only after a successful pass. A changes-only pass SHALL use this link, resolve changes against current source identities and protect unverified destination files. It SHALL retain the previous link on incomplete enumeration, conflict, failed verification or ambiguous import. It SHALL report deletions without mirroring them. Missing or expired links SHALL require a fresh full pass.

#### Scenario: Edits between passes

- **WHEN** a source file changes after the previous checkpoint and another file is added
- **THEN** the next changes-only pass copies the new file and refreshes the proven unchanged SPMove copy without a full source inventory

### Requirement: Replace verified copies in the same library

An explicit history pass SHALL revisit the entire source, including files unchanged since the current-only copy. It SHALL import the complete then-current source history for applicable documents into the same selected destination library. A later delta SHALL preserve established history mode. The service SHALL skip proven matches and SHALL only replace an unchanged, verified SPMove copy bound to that source item and path.

#### Scenario: Upgrade unchanged content

- **WHEN** only the latest revision was copied and the source still has three versions
- **THEN** a history pass imports all three versions at that same path and an unchanged repeat performs no document writes

### Requirement: Conditional publication

The worker SHALL verify a separate staged import before moving any proven old copy aside. It SHALL preserve the old contents through final readback, use conditional writes and record recovery evidence. A failed or uncertain swap SHALL preserve the previous contents and block checkpoint promotion.

#### Scenario: Concurrent destination edit

- **WHEN** the destination identity or change marker differs from the verified baseline
- **THEN** preserve that document and report a conflict without promoting the checkpoint

### Requirement: Aggregate reporting

The operator report SHALL show counts of selected, created, updated, skipped, conflicted and failed documents and the volume written in MB or GB. The aggregate report SHALL count service-confirmed discrepancies separately from hashed and metadata-only matches. Individual files SHALL appear in a separate review tab. Transferred volume SHALL count each successfully written revision once.

#### Scenario: All selected documents already match

- **WHEN** a repeated job compares ten documents and finds no new revisions
- **THEN** the summary shows ten skipped documents and zero bytes written

#### Scenario: An earlier package error and more recent document issues

- **WHEN** the owner views a direct job with a saved package failure and a later group containing a failure or conflict
- **THEN** show the recognized causes from the last reported group separately from the package failure and cumulative totals
- **AND** omit unknown codes, paths, file identities and provider messages without additional calls to private reports

### Requirement: Recoverable library job

The system SHALL expose progress to the authorized job owner after sign-in, resume from persisted per-document progress and reconcile an uncertain import before proceeding.

#### Scenario: Worker restarts after a document import

- **WHEN** the worker restarts with a previously verified document and a second document whose import acknowledgement was lost
- **THEN** it skips the verified document, checks the second document against its recorded intent and avoids duplicate imports or revisions

### Requirement: Bounded library staging

After successful verification the system SHALL remove temporary document bytes, manifests and snapshots asynchronously. For a terminal failed, mismatched or indeterminate job it SHALL make remaining staging eligible for cleanup seven days after the terminal outcome. Private status and comparison reports SHALL remain available after cleanup.

#### Scenario: Operator reviews cleanup

- **WHEN** a terminal job is reopened
- **THEN** the operator can distinguish the copy outcome from pending or completed cleanup and inspect the aggregate copy results

### Requirement: Version choice at confirmation

A full-history preview SHALL offer both full history and current-only at confirmation, with separate byte and revision totals. The choice SHALL preserve the inventoried document IDs and paths and remain fixed through retries. A current-only preview SHALL NOT authorize historical revisions.

#### Scenario: Narrow a completed preview

- **WHEN** the operator selects current-only at confirmation of a full-history preview
- **THEN** the worker transfers only the latest inventoried revision of each selected file, verifies its content and reports the current-only totals without repeating the source scan

### Requirement: Bounded asynchronous direct copy

The service SHALL pipeline eligible direct copies through download, packaging, import, delayed status and verification queues. It SHALL preserve the source read-only rule, existing target protections, version selection, private checkpoints and the publication checks of the selected assurance mode. Messages SHALL contain only opaque identifiers. Concurrent packages SHALL have disjoint members, isolated staging, bounded concurrency and shared throttling.

#### Scenario: An accepted import continues asynchronously
- **WHEN** SharePoint returns a migration job ID
- **THEN** persist it and release the worker, poll once per due message, preserve the continuation token, and schedule verification only after successful completion

#### Scenario: Interrupted or duplicated delivery
- **WHEN** a message is lost, delivered twice or interrupted after dispatch intent
- **THEN** recover from durable state, never replay an uncertain submission, and merge each result once without advancing past pending work

#### Scenario: An import backlog builds
- **WHEN** all import slots are occupied and eligible work remains
- **THEN** continue bounded download and package preparation, retain prepared work durably, and admit further imports only as capacity becomes available
- **AND** show the approximate download queue depth separately from file counts, waiting packages and active import slots
- **AND** probe additional imports under load after confirmed admissions or verified work, increase verification only after successful publications and reduce admission under shared pressure

### Requirement: Operator transfer ceilings

The SWA SHALL let the submitting operator choose independent limits for concurrent download packages and upload/import packages on a direct copy at submission and during execution. The worker SHALL observe changes on its next coordination cycle without a deployment. Shared throttling and verification safeguards SHALL take precedence.

#### Scenario: An operator lowers an active limit
- **WHEN** the owner saves a smaller limit than the current number of active packages
- **THEN** let active work finish and admit no new packages in that stage until capacity is available
- **AND** reject edits from other users, stale revisions and invalid limits without changing the saved settings

### Requirement: Explicit current-only spot checks

The job owner MAY opt into random SHA-256 spot checks for new current-only files following a successful SharePoint import. When neither trust nor sampling is selected, the Worker SHALL perform full verification. For each import package the worker SHALL draw one member at random per started group of 100 before verification, persist the draw and run full checks on these members first. Partial, unacknowledged, historical and replacement imports SHALL require full checks.

#### Scenario: A package contains OneNote components
- **WHEN** a current-only package contains OneNote sections, indices or temporary components
- **THEN** require full verification of every such component and draw the random sample from the remaining documents
- **AND** preserve an existing draw on retries, even when it selected a notebook component

#### Scenario: An independent sample fails
- **WHEN** a selected member fails verification
- **THEN** disable further sampling and require full checks of the rest of the affected package

#### Scenario: An eligible new document is outside the sample
- **WHEN** the sample passes and the worker verifies the identity, size, revision count, author and timestamp of an unselected document
- **THEN** allow conditional publication and verify stable identity, content marker and audit metadata at the final path
- **AND** report metadata-only publications separately from hashed publications and require full original hash verification before a later skip or replacement

#### Scenario: A move advances the content tag outside the sample
- **WHEN** a new unsampled metadata-only file retains its verified staging ETag before an acknowledged move and the final content tag advances
- **THEN** accept a matching valid Graph quickXorHash across staging and both stable final reads as the content marker only with unchanged identity, size and audited revision
- **AND** keep the metadata-only designation and full verification requirement for later replacement or skip

#### Scenario: Content continuity cannot be established
- **WHEN** the content marker is missing or changes during publication, or the move acknowledgement was lost
- **THEN** require full destination readback before recording success

#### Scenario: A failed sample remains closed
- **WHEN** a later delivery sees the durable sampling failure marker
- **THEN** it keeps sampling disabled for the job and never reopens a closed result to restore sampling

### Requirement: Keep imports moving and diagnose closed failures

The worker SHALL prioritize continuous SharePoint imports within the owner ceilings, provider backoff and bounded working set. The rehearsal uses 50 decimal GB per hour as a benchmark. The worker SHALL allow higher sustained throughput when capacity permits. The system SHALL retain failed outcomes for cause analysis and SHALL NOT schedule repair imports for closed failures.

#### Scenario: Ready packages with a verification backlog
- **WHEN** a current-copy job has a prepared package, no active import, spare working capacity and no quota pause
- **THEN** allow one import even if the usual verification backlog is full
- **AND** keep verification bounded and count uncertain submissions against the ceiling

#### Scenario: An acknowledged import has already filled its reserved list range
- **WHEN** one acknowledged mail package remains before its first poll, the live list number has reached the end of its protected range and a second eligible mail package fills the last slot
- **THEN** the coordinator may prepare one further ready mail package's ordinary staging folder before handing off the second package
- **AND** keep the third package prepared until a slot opens and all normal admission checks pass
- **AND** never use a list number as evidence of completion or create a folder through a held range

#### Scenario: A file fails
- **WHEN** a file has a terminal failure or conflict
- **THEN** preserve that outcome and the evidence, continue eligible siblings and diagnose the cause without reopening the file
- **AND** allow in-flight transport retries and reconciliation of uncertain submissions without repeating an import

#### Scenario: A shared pause begins during local preparation of the import request
- **WHEN** local backoff, credential acquisition or request preparation prevents a migration submission
- **THEN** leave the package in preparation with no dispatch intent and no request sent
- **AND** after local checks succeed, persist the dispatch intent and recheck lease ownership before transport
- **AND** preserve ambiguity after that checkpoint until the service provides a valid acknowledgement

#### Scenario: The operator excludes an isolated, unacknowledged notebook index
- **WHEN** a stopped current-only metadata pass has exactly one uncertain dispatch for a new single-revision OneNote index, no acknowledgement and exhausted confirmation attempts
- **THEN** allow only the submitting operator's remaining-work action under the original destination reservation, lease and conditional write
- **AND** require exact assignment and identity, an untouched member and unchanged evidence, with no prior file, version upgrade, service event or publication
- **AND** preserve the sealed dispatch, charge one additional import slot, record a failed item without a baseline and never request its status, publish it or submit it again
- **AND** keep confirmed sibling imports on their original path, including a verified OneNote section with a recorded lock refusal and unchanged staging proof
- **AND** reject altered evidence, missing peer acknowledgements, overlapping assignments and repeat requests

#### Scenario: An isolated new OneNote section needs time to become available
- **WHEN** a single new current section in metadata mode has an unambiguous successful terminal import
- **THEN** defer the first publication check for up to 330 seconds from the original terminal observation, without occupying a verification slot or sleeping in the worker
- **AND** preserve ordinary source, target and staging checks, including explicit checkout and malware indications before the first move
- **AND** keep subsequent lock waits bounded, preserve closed failures and exempt indexes, replacements and historical imports from this initial wait

#### Scenario: A sibling's quota pause interrupts a group of small mail downloads
- **WHEN** a metadata-only current copy has fully received at least eight buffered messages before a local shared pause
- **THEN** allow one immutable temporary private buffer per assignment of at most 32 MiB, with no change to the shared deadline
- **AND** bind use to the same job, assignment, sources, destination, member order, source ETags, sizes and conditional blob ETag
- **AND** retain no tokens or signed locations, put no content in queue or control records and repeat version observations and the final source check before staging
- **AND** reject invalid buffer evidence, preserve normal reads for remaining files and remove temporary data through ordinary package cleanup

#### Scenario: A soft source advisory would split a dense mail observation
- **WHEN** a current metadata-only download has three matching controls, at least eight complete messages in one large mail parent and at least 64 outstanding messages that would lose their grouped checks
- **THEN** allow the same single conditional private buffer for the received messages before committing any of their inventories and keep the original quota deadline
- **AND** keep any separately staged ordinary sibling outside that buffer, never include a failed or incomplete read, and fall back to ordinary progress on a failed private write
- **AND** on resumption repeat the live initial observation, three independent version reads, post-download and pre-dispatch checks without reusing the first delivery's observations
- **AND** never create a second buffer, repeat a completed publication or turn the advisory into a failed file

#### Scenario: A source metadata refusal follows the last buffered mail download
- **WHEN** a complete current-only mail assignment in metadata mode receives HTTP 503 on the grouped post-download source check before staging any member
- **THEN** persist the unchanged shared delay first and permit the same bounded private buffer only if all assigned messages were fully received
- **AND** keep no partial or mixed buffer, refuse this optimization on content errors, HTTP 429 or exhausted attempts, and preserve the original pause if storage is unavailable
- **AND** repeat the live revision and source checks before staging, with conditional reads, identity checks and cleanup as for a sibling pause

#### Scenario: Checking a destination folder with more than eight pages
- **WHEN** an unrestricted current copy in metadata mode has at least 128 eligible mail candidates from the same large source folder
- **THEN** allow the coordinator to inspect one corresponding destination folder beyond eight pages, bounded by 31 pages, the estimated source folder size and at least eight candidates per page
- **AND** use only a complete unambiguous listing under the expected destination drive and folder in this selection attempt
- **AND** preserve direct checks for existing names and incomplete evidence, pause on quota pressure and repeat all live publication and conflict checks
- **AND** record aggregate timings and counters only, with no persisted names, listing, credentials or continuation links in planning statistics

#### Scenario: Neighboring packages read the same dense mail folder
- **WHEN** a new, unbounded current copy in metadata mode selects a dense group of small mail files in a folder recently observed by this same job
- **THEN** allow the first listing to be shared for at most five minutes through one bounded private record of identity and version fingerprints
- **AND** bind each match to the operator, job, both endpoints, exact source folder, item, name, size and ETag, using only complete unambiguous listings of published 1.0 files
- **AND** require independent version reads for the first, middle and last matching members and a fresh complete post-download observation before any projected revision may enter the inventory
- **AND** use ordinary live checks for insufficient, expired or inconsistent evidence, preserve the pre-dispatch and publication checks and keep every quota gate
- **AND** retain no names, author details, tokens, signed locations or file contents in the shared record and remove it with the job's temporary storage

#### Scenario: The coordinator misses a short shared pause
- **WHEN** a queued current worker has cleared its transient refusal and the shared deadline elapsed less than five minutes ago
- **THEN** keep new import and verification admissions at one each until the full recovery interval expires, including when a second worker has already resumed
- **AND** allow in-flight assignments to finish, preserve any longer cooldown and count new successful publications at the reduced limit

#### Scenario: Single-lane publication recovers in a large group of mail
- **WHEN** a single verifier has made 24 consecutive new creations in this delivery in an intact metadata-only current mail group of 228 to 249 files across distinct tenants
- **THEN** allow the next eligible message's live source check and first target path lookup to overlap within one lane only after rechecking source capacity
- **AND** join both reads, repeat a slow absence observation, respect quota warnings and preserve source identity, conflicts, conditional writes, checkpoints and final checks
- **AND** leave previous files, resumed moves and the last member on the ordinary path and keep one move at a time
- **AND** never count old successes toward the threshold or copy response details into diagnostic counters

#### Scenario: An internal tilde prevents a Graph path lookup
- **WHEN** a direct copy stages a filename containing an internal tilde
- **THEN** preserve its original leaf in the manifest and in the final folder, separating duplicate leaves across packages
- **AND** allow a bounded listing of the staging folder only with its exact drive, parent, leaf, item identity and manifest GUID
- **AND** after an acknowledged conditional move, verify the expected parent path independently and check the file by ID, including name, drive, parent, GUID, size, ETag, content tag and version metadata
- **AND** do not accept an altered timestamp, authorize replacement by name alone or reopen a prior failure

#### Scenario: An in-flight current download loses its source connection again
- **WHEN** a metadata-only current download larger than one staging block is interrupted before completion
- **THEN** allow one delayed download delivery for that member before closing it, within the original continuation budget
- **AND** release the worker while waiting, retain staged siblings and exclude any prior terminal failures from the new reads
- **AND** bind the uncommitted block prefix to the same assignment, size, source identity and ETag, validating the source before and after the remaining read
- **AND** require exact ranges and reject changed source, invalid block evidence, HTTP errors or invalid response framing as grounds for this continuation

#### Scenario: A completed filtered package lacks a saved publication result
- **WHEN** a current-only job stopped with an incomplete package and the submitting operator requests continuation
- **THEN** require the original destination reservation, matching assignments and one completed, acknowledged, verified metadata import with deferred members
- **AND** bind the continuation to the exact private package record, retain its original evidence and count unconfirmed files as failures without replaying them
- **AND** allow only the remaining work to continue, rejecting ambiguous submissions, changed records and competing requests

#### Scenario: A staged file cannot be found after confirmed completion
- **WHEN** a current-only metadata import has a unique acknowledgement and a clean JobEnd but a staging item lookup returns 404 before publication
- **THEN** keep that item unpublished as a failure while checking eligible siblings normally
- **AND** keep publication, upgrade and ambiguous dispatch safeguards in force

#### Scenario: An older staging check stopped the whole current pass
- **WHEN** the submitting operator requests remaining work after a terminal import and a 404 interrupted the first staging check
- **THEN** require the original reservation, exact work records, unique acknowledgements, unchanged evidence, verified peers and no publication attempt
- **AND** preserve the sealed record, close members without staging confirmation as failures and allow only verified peers to proceed through normal publication checks
- **AND** never submit the package again or reopen any closed outcome

#### Scenario: A status request fails after the service accepted the import
- **WHEN** a current-only job stops after polling one acknowledged import and its operator requests a status review
- **THEN** confirm the original library reservation, exact work records, unique service identities and absence of any publication or terminal event for that package
- **AND** resume only the saved status cursor once for that import ID, keeping prior evidence and the existing verification and publication requirements
- **AND** refuse approval for an unknown acknowledgement, a modified record, a competing owner or a repeat review

#### Scenario: The service cannot provide progress for an acknowledged package
- **WHEN** a current-only metadata import has a unique acknowledgement and a status GET returns HTTP 500 before any publication
- **THEN** stop polling the affected ID, preserve its private evidence and withhold its files as failures with no baseline or publication
- **AND** keep its submission charged to the configured upload ceiling, continue unrelated work and retain the prior change checkpoint
- **AND** preserve the stop on an unacknowledged, ambiguous, changed or previously published package

#### Scenario: An already closed source identity reappears during the same direct pass
- **WHEN** a later change page repeats an identity already reported as failed or conflicted on a closed result page
- **THEN** retain the original result exactly once and do not read its versions or schedule another copy even after a rename
- **AND** keep deletion observations and continue processing other source IDs

### Requirement: Explicit import and metadata trust
The SWA SHALL preselect import and metadata trust for new direct current, changes and history jobs. The owner MAY change the mode before submission or during execution for newly admitted work only. The system SHALL distinguish metadata-only creations and updates from hashed results.

#### Scenario: Confirm a new direct job
- **WHEN** an operator reviews a direct job before submission
- **THEN** show the selected verification mode and indicate when content checks are omitted
- **AND** allow the operator to cancel and clear the trust option
- **AND** preserve the verification settings of existing jobs

#### Scenario: Neither verification option is selected
- **WHEN** a request specifies neither trust nor sampling
- **THEN** perform full content verification

#### Scenario: An acknowledged import in metadata mode
- **WHEN** an import finishes successfully in this mode
- **THEN** omit document hashing, random checks and destination content downloads, including retries
- **AND** check identity, count, sizes, authors, timestamps and revision labels with conditional publication and stable final evidence
- **AND** report eligible discrepancies only under the following new-file conditions

#### Scenario: A newly imported file differs only in observed metadata
- **WHEN** the selected direct copy has an unambiguous matching SharePoint JobEnd with zero errors, no preceding service failure and no conflicting member count
- **AND** a new file has an observed size, time, author or revision-list discrepancy while the source, staging assignment, target path and final identity checks hold
- **THEN** retain the successful creation, count the discrepancy separately and record it for manual review
- **AND** allow remaining files to continue without replaying this import or downloading its content
- **AND** never grant a future replacement or skip on the strength of the advisory result alone

#### Scenario: Incomplete evidence
- **WHEN** completion is ambiguous, the service reports an error, a required read fails or the expected file identity cannot be established
- **THEN** withhold success and keep existing failures visible without silently falling back to content downloads

#### Scenario: Protect previous copies
- **WHEN** a later pass encounters an existing destination file
- **THEN** preserve independent edits and unknown files and require a matching source-bound baseline
- **AND** do not represent earlier metadata-only evidence as a digest in a strict pass
- **AND** never relax the checks for replacements, retries of a closed result or a conflicting publication

### Requirement: One review row per affected file

New library jobs SHALL write a private `SpmoveFileLog` entry for each confirmed copy with a metadata discrepancy, failure, conflict or indeterminate file result. The key SHALL combine the job with the stable source item identity. Each row SHALL contain the relative source path, outcome, allowlisted reason and available comparison fields and byte counts. Rows MUST exclude credentials, service messages, storage locations and access links.

#### Scenario: An operator inspects an issue during or after copying
- **WHEN** the submitter or an installation administrator opens **Bestandslogboek**
- **THEN** the service checks the actual parent and viewer and returns a bounded page of affected files
- **AND** the viewer can compare the source, staged and final sizes when available, without triggering repair
- **AND** other operators cannot read the log

#### Scenario: A file has several differences
- **WHEN** one source file has both a size and an author discrepancy or the same delivery is repeated
- **THEN** the job retains one row for that source identity with its observed fields
- **AND** an unaffected file or an ordinary folder attribute warning produces no file row

#### Scenario: No historical data migration
- **WHEN** an earlier library job lacks the new log marker or a later page reports an already closed failure
- **THEN** no old result is imported into the new table and no closed file is reopened

### Requirement: Logging independent of copy progress

An independent timer SHALL project only changed issue summaries and the associated private results. A table outage MUST NOT delay or change copy processing, settlement or the main job checkpoint. Projected batches SHALL be idempotent and advance a separate cursor only after success.

#### Scenario: A table transaction times out after writing
- **WHEN** the projector loses confirmation of a batch
- **THEN** the next delivery replaces the same rows for the same job and the operator can see that projection is pending
- **AND** the copy continues without another SharePoint import or destination download

#### Scenario: A package reports an issue before its result is merged
- **WHEN** the parent summary includes the issue but the matching package evidence has not yet been saved
- **THEN** keep the projection pending until the result is available
- **AND** read only bound assignments without consuming their queue messages or changing job controls

### Requirement: Durable publication rates
The SWA SHALL show decimal GB per hour and documents per minute over the entire direct job and the past hour using elapsed wall time and successful creations and updates.

#### Scenario: Reload during copying
- **WHEN** the operator reopens the job
- **THEN** retain server measurements, include waiting time and withhold the hourly reading until a complete hour is available

#### Scenario: Confirmed activity during a service hour
- **WHEN** completed, unambiguous SharePoint import events span an hour
- **THEN** show the fraction of the hour ending at the latest observed completion with confirmed activity, counting overlapping intervals once
- **AND** show the longest gap in confirmation, without treating queued work or delayed polling as evidence of activity
- **AND** distinguish a sampled source download pause from a shared cooldown and show packages under construction
