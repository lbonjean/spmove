# Copy workflow

## Purpose

Give operators two ways to start a copy and report the actual outcome of the service operations for each file.

## ADDED Requirements

### Requirement: Two copy modes
The SWA SHALL offer exactly **1-op-1-kopie** and **Deelkopie** for new jobs. Both SHALL start a fresh direct copy after confirmation. The operator SHALL choose current or all available versions within either mode. The SWA MUST NOT offer incremental runs, a separate inventory, single-file jobs or replacement of previous copies.

#### Scenario: Start from a saved selection
- **WHEN** an operator opens a folder profile that has a previous successful copy
- **THEN** the form can reuse the selected folders without resuming from a previous synchronization point
- **AND** a profile with incompatible file rules or exclusions requires an explicit new selection and never silently expands the scope

#### Scenario: Confirm a copy
- **WHEN** the operator confirms the displayed libraries, folder mapping and version choice
- **THEN** the SWA submits one job, indicates the pending request immediately and opens its status on acceptance
- **AND** cancellation before submission creates no job

### Requirement: Complete library copy
A 1-op-1 copy SHALL copy the complete source library into the destination library root, including root files and empty folders. It SHALL preserve relative paths and request the selected revisions. It MUST NOT delete destination-only content or overwrite an existing file.

#### Scenario: Existing destination content
- **WHEN** a source file has an occupied destination path
- **THEN** preserve that destination file and its history, report a conflict and continue with other files
- **AND** leave all unrelated destination files intact

### Requirement: Folder copy
A partial copy SHALL require one or more source folders in one library and one explicitly chosen destination folder, which MAY be the library root. Operators MAY create the destination library or folder explicitly. The copy SHALL include descendants and empty folders once, preserving library-relative paths under the chosen destination.

#### Scenario: Multiple and nested selections
- **WHEN** an operator selects General/Foto, General/Foto/2025 and General/Video with destination Doel
- **THEN** create Doel/General/Foto and Doel/General/Video with their descendants
- **AND** copy the contents of 2025 once and omit unrelated siblings

#### Scenario: Missing or changed location
- **WHEN** a required folder is missing, belongs to another library or no longer matches the confirmed location
- **THEN** prevent writes to an unintended location without falling back to the library root

### Requirement: Service-confirmed completion
New copies SHALL count a file once as successful when the matching import finishes successfully and every required copy or move to the intended destination succeeds. Acknowledgement of submission alone SHALL NOT count. The system MUST NOT require hashing, sampling, destination content downloads or independent metadata comparisons to declare success.

#### Scenario: JPEG with metadata drift
- **WHEN** a 369500-byte JPEG is imported with zero errors and the same staged item is successfully placed at the requested unused path
- **THEN** count one successful copy even if observed tags, reported size, timestamps or version metadata differ between reads
- **AND** a warning alone never changes the result to failed

#### Scenario: Import still running
- **WHEN** the service acknowledges submission without a terminal result
- **THEN** keep the import pending and follow its status without duplicate submission

#### Scenario: Real API failure
- **WHEN** the import service explicitly fails a file or its required final placement fails
- **THEN** report the affected file and the failed operation without claiming success
- **AND** continue independent work and preserve existing content

#### Scenario: Ambiguous result
- **WHEN** a response is lost, the service reports partial results without attribution or the intended item cannot be identified safely
- **THEN** keep uncertain outcomes separate from confirmed successes and failures
- **AND** preserve evidence and any necessary reservation without blind replay

### Requirement: Safe placement and advisory reporting
The system SHALL keep the source read-only and preserve authorization, destination binding, job ownership and conditional creation without overwrite. Metadata observations SHALL be advisory only. The system SHALL use at most one review row per job and file for observed differences, independently of copy progress.

#### Scenario: Another writer creates the target
- **WHEN** the destination becomes occupied before the move
- **THEN** prevent replacement and report a conflict without promoting the staged item to success

#### Scenario: Review without extra verification
- **WHEN** an existing API response exposes multiple metadata discrepancies for one file
- **THEN** combine those observations in the file log without extra verification requests
- **AND** a log failure does not invalidate a successful copy

### Requirement: Existing job compatibility
The SWA SHALL retain status, authorized controls and logs for existing jobs including historical incremental copies. New workflow rules SHALL NOT change their execution policy, stored outcomes or checkpoints.

#### Scenario: Active copy during rollout
- **WHEN** an existing versioned copy is running
- **THEN** it continues with its original settings and progress without restart, conversion, backfill or automatic repair
