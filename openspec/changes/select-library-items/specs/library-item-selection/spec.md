# Spec Delta

## Purpose

Let operators copy chosen files and folders from a source library, make exceptions within folders and reuse the same selection for subsequent changes.

## ADDED Requirements

### Requirement: Explicit copy scope
The system SHALL offer whole-library and selective copying after the source library is chosen. Whole-library copying SHALL remain the default. A selective request MUST contain an effective inclusion before the operator can preview or start a copy.

#### Scenario: Existing workflows
- **WHEN** an operator uses the default scope or the existing single-file trial
- **THEN** the workflow retains its existing behavior without requiring a selection

#### Scenario: No items selected
- **WHEN** an operator chooses “Bestanden en mappen selecteren” and clears all inclusions
- **THEN** preview and start are disabled
- **AND** submitting the empty selection directly is rejected without creating a job

### Requirement: Bounded folder browsing
The system SHALL show files and folders with checkboxes and retrieve at most one bounded page of immediate children per open or load-more action. Browsing SHALL avoid recursive scans, file contents and version history. Ticking a folder MUST NOT trigger a request for its children.

#### Scenario: Large folder
- **WHEN** an operator opens a folder with several pages of children
- **THEN** the first page is usable before further pages are requested
- **AND** loading the next page preserves the current selections

#### Scenario: Unopened folder
- **WHEN** an operator ticks a collapsed folder
- **THEN** the folder is selected without loading its children

#### Scenario: A page fails to load
- **WHEN** a page request fails
- **THEN** the operator can retry that page without losing existing selections or seeing the failed page as an empty folder

### Requirement: Source access and isolation
The system SHALL restrict browsing and selection to the authorized operator and chosen source context. It MUST keep credentials private, leave the source unchanged and create no destination content or permission grants while browsing or saving a selection.

#### Scenario: Context changes while loading
- **WHEN** the operator changes the source library or signed-in identity with a page outstanding
- **THEN** the previous tree and selection are cleared and the late result is discarded

#### Scenario: Unauthorized access
- **WHEN** a caller requests another operator's page or supplies an item from another library
- **THEN** the request is denied without revealing children or starting a copy

#### Scenario: Browse and save
- **WHEN** an authorized operator browses folders and saves a selection
- **THEN** no source, destination library or permission is changed
- **AND** responses expose no source credentials or download links

### Requirement: Recursive selection with exceptions
The system SHALL exclude items by default in selective mode. A folder choice SHALL cover its entire subtree, including unloaded pages. The most specific explicit choice SHALL win. Explicitly selecting or clearing a whole folder SHALL replace all earlier choices beneath it.

#### Scenario: Select a folder and exclude a branch
- **WHEN** the operator includes Projects, excludes Projects/Archive and includes Projects/Archive/Keep.pdf
- **THEN** the selection includes Keep.pdf and all of Projects outside Archive
- **AND** every other item inside Archive stays excluded

#### Scenario: Select all with exceptions
- **WHEN** the operator ticks the library root and clears one folder
- **THEN** the selection includes all eligible items outside that folder across all pages

#### Scenario: Reset a branch
- **WHEN** the operator explicitly selects a whole folder again after excluding a child
- **THEN** the previous exception is removed, including when its page is collapsed

### Requirement: Accurate checkbox state
The system SHALL expose checked, unchecked and partially selected states visually and to keyboard and assistive technology users. It MUST preserve explicit choices across navigation and MUST NOT infer recursive selection from the visible items alone.

#### Scenario: All loaded children checked
- **WHEN** the operator selects each file on the first page of an otherwise unselected folder
- **THEN** the parent indicates a partial selection and files on the next page remain unchecked

#### Scenario: Reopen a mixed branch
- **WHEN** the operator reopens a selected folder containing an explicit exclusion
- **THEN** its partial state and each child's effective selection match the previous choices
- **AND** the operator can change the choices with the keyboard

### Requirement: Stable and bounded job scope
The system SHALL validate explicit choices against their original identities, types and locations and freeze the accepted rules per job. Missing, moved, substituted or unresolvable choices MUST require review. Invalid or unavailable scope information MUST never broaden a copy.

#### Scenario: Exclusion replaced at the same path
- **WHEN** an excluded folder is replaced by a different folder of the same name before start
- **THEN** the operator must review the selection before copying proceeds

#### Scenario: Rules become unavailable
- **WHEN** a worker resumes a selective job whose saved rules are unavailable or unsupported
- **THEN** it stops before submitting further items and reports the scope problem

#### Scenario: Later edits
- **WHEN** an operator edits the saved selection while a job is running
- **THEN** the running job retains its original scope

### Requirement: Selected copy output
The system SHALL copy each eligible selected item once at its original library-relative path, preserve selected empty folders on uncapped copies and create only required ancestor folders outside the selection. It MUST keep the chosen version policy, existing destination protections and exclusive destination use.

#### Scenario: Isolated file and empty folder
- **WHEN** the operator selects one deeply nested file and an empty folder
- **THEN** the copy creates their necessary parent folders and the selected empty folder
- **AND** siblings and unrelated folder contents are untouched

#### Scenario: Overlapping choices and resumed work
- **WHEN** a selected folder and a nested inclusion cover the same file and the job resumes
- **THEN** the file is handled once with the requested current-only or historical version policy

#### Scenario: Existing protected file
- **WHEN** a selected path contains an unrelated or independently changed destination file
- **THEN** the file is preserved and the conflict is reported

#### Scenario: Destination already in use
- **WHEN** another copy holds the destination library
- **THEN** a selective copy cannot bypass the existing destination lock

### Requirement: Consistent preview and direct copy
The system SHALL apply the same selection rules to previews and direct copies. Any document limit SHALL apply after filtering in the existing preview order. A confirmed preview MUST remain bound to its reviewed items and detect intervening changes.

#### Scenario: Limited preview
- **WHEN** the first items in preview order are excluded and the operator requests two documents
- **THEN** the preview contains the first two eligible selected documents if available and only their required folders

#### Scenario: Item changes after preview
- **WHEN** a reviewed file changes before confirmation
- **THEN** the copy reports the change and does not silently substitute the newer content or a different file

#### Scenario: Direct copy
- **WHEN** an operator starts a direct copy of a selected subtree
- **THEN** copying can begin as matching items are discovered without waiting for a full-library inventory

### Requirement: Selection progress
The system SHALL identify selective jobs and report only in-scope document results. Until a reliable total exists it MUST present progress without a percentage based on the full library.

#### Scenario: Scope smaller than library
- **WHEN** ten selected documents have been processed and the only available total covers the whole library
- **THEN** the operator sees ten processed documents and an indeterminate total
- **AND** excluded items do not count as skipped documents or failures

### Requirement: Reusable selection profiles
The system SHALL allow an operator to save, reopen and revise a named selection for the same source and destination library pair. Reuse MUST recheck access and include newly eligible children of selected folders. A rule change SHALL create a distinct selection revision.

#### Scenario: Reuse after new files arrive
- **WHEN** the operator reopens a profile after files arrive in both included and excluded branches
- **THEN** the new files inherit the saved folder rules without individual selections

#### Scenario: Wrong context
- **WHEN** another operator or a different library pair attempts to use a profile
- **THEN** the system rejects reuse without exposing its contents

### Requirement: Independent change tracking
The system SHALL enable changes-only copying after a successful uncapped direct baseline for the same operator, library pair, profile revision and version policy. It MUST keep this progress independent from whole-library jobs and other profiles. Previews, ad hoc selections and incomplete or failed runs MUST NOT advance it.

#### Scenario: Independent baselines
- **WHEN** a profile finishes its first successful baseline
- **THEN** only that profile revision and version policy become eligible for changes-only copying
- **AND** existing whole-library and other profile checkpoints remain unchanged

#### Scenario: Concurrent edits during enumeration
- **WHEN** an insertion or deletion changes page boundaries while establishing a profile baseline
- **THEN** unchanged selected files remain covered even if they shift between pages
- **AND** if coverage cannot be established, the baseline is not marked successful

#### Scenario: Rules or version policy change
- **WHEN** the requested rules or version policy lack a matching successful baseline
- **THEN** the operator is offered a new selective baseline before changes-only copying

#### Scenario: Interrupted or conflicting run
- **WHEN** a run is cancelled, fails or leaves unresolved conflicts
- **THEN** its last successful change point is retained

### Requirement: Changes within selected folders
The system SHALL apply the saved scope to changed items and folder moves, including changes made during the initial copy. It MUST preserve destination items when the source removes them or moves them out of scope. An expired change point or uncertain membership MUST require a new selective baseline or scope review.

#### Scenario: Mid-copy edit
- **WHEN** a selected file changes after being copied during the baseline
- **THEN** the next changes-only run considers the newer version under the existing destination safeguards

#### Scenario: Branch enters the selection
- **WHEN** a previously unselected folder moves under an included folder without an applicable exception
- **THEN** its eligible descendants are considered even if only the folder move is reported

#### Scenario: Item leaves the selection
- **WHEN** a tracked file is removed or moves out of scope
- **THEN** the existing destination copy is preserved and the departure is reported

#### Scenario: Change point expires
- **WHEN** the saved change point can no longer be used
- **THEN** the operator is offered a new selective baseline without an automatic whole-library copy
