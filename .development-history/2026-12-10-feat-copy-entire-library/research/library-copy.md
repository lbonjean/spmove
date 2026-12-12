# Library selection and initial execution

## Scope and service behavior

The existing UI and worker supported one document only. The copy-entire-library change already specified deterministic selection, cap/mode controls, preview, durable per-document execution and aggregate reporting. The operator approved implementing the first library release with new files only, verified skips for unchanged existing copies, and conflicts for other existing files. Incremental append remains disabled and its task remains open.

Microsoft's [Migration API content guidance](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package#file-overwriting), consulted on 2026-12-11, explicitly states that a resubmitted file replaces the original and its versions. The SharePoint Server Import-SPWeb append option is not a supported-online-API guarantee. The implementation therefore imports a new document into a unique temporary folder, reuses the established revision/author/content verification, and only then [moves the verified drive item](https://learn.microsoft.com/en-us/graph/api/driveitem-move?view=graph-rest-1.0) within the destination drive using a verified ETag and conflict=fail. Post-move identity, hashes, sizes, authors, instants and selected labels are verified again. No existing destination file enters the replacing API. Live move fidelity and actual conflict handling still need a capped operator trial.

## Design and safety

Inventory follows and validates Graph pagination, rejects duplicate or ambiguous paths/IDs and inaccessible contents, sorts by relative path and immutable item ID before applying the limit, and preserves empty folders only for unlimited selection. A bounded number of document revision inventories is processed per queued delivery. Full tree enumeration happens in the worker, never the HTTP request; very large trees may still require further page-level checkpointing. Preview counts provider revision sizes without downloading historical payloads. Its immutable records bind source IDs, paths and ETags, selected revisions, cap, mode and destination settings to the enrolled operator. Confirmation accepts only the private job UUID and rechecks both owners, grants and settings before reserving the destination library. A new cap/mode requires a new preview.

Parent container leases and a conditional destination reservation serialize execution across jobs. Each document's child UUID is deterministic, and the original single-file import/checkpoint/reconciliation machinery is reused. Publication intent is checkpointed before a conditional move; a retry checks the final destination GUID and evidence before declaring success. A changed verified staging file or a target collision is preserved as a conflict. Written bytes and counts derive from one durable document outcome. Private verified baselines bind source ETag to destination ID and ETag, allowing unchanged reruns to skip; changed or unverified targets remain untouched.

Mutable parent progress additionally uses the ETag observed at its last read/write, preventing a stale invocation from overwriting a newer checkpoint. Known lease loss fences external writes. New single-file submissions participate in the same destination reservation. Indeterminate child imports stop the parent and keep the destination reserved; failed parent reservations also require operator review. Progress-read failures after an acknowledged import retain the import ID and poll up to ten times before becoming indeterminate, rather than submitting again. Conditional reservation replacement is permitted only for confirmed non-ambiguous terminal owners.

Current-only reads and stages one payload, including a visible draft, and the manifest initializes one native 1.0 version. The original source label remains in private evidence; comparison permits native numbering while still checking count, content, size, instant and resolved author. History mode retains all accessible revisions. Source clients have only read operations; no source progress markers, moves, fields, versions or cleanup writes were added. Access/refresh tokens and client credentials are not sent to the browser or written into reports.

Folder fields are read independently of contents. Compatible primitive fields on newly created folders use conditional updates and readback. An explicit _ColorHex read handles hidden color where available, following the [PnP sample](https://pnp.github.io/script-samples/samples/spo-create-colored-folder/) consulted on 2026-12-11. Unsupported, missing or unreadable fields become de-duplicated private attribute warnings; other fields and documents continue. Existing different folder values are preserved. General complex-field conversion and source-only recoloring of existing folders remain open, as does live color acceptance.

Verified child private snapshots follow the existing cleanup path; failed children retain seven-day eligibility. Parent cleanup waits for child cleanup. Private inventory, outcomes, author resolutions and comparisons remain. SharePoint-provisioned migration containers keep their service-defined expiry. An empty application-created temporary destination folder is removed only after checking its contents, using an ETag captured before that check; a failed check or deletion records a warning. Failed or externally changed destination staging is not blindly deleted.

## Validation

Validation uses synthetic tenant responses and fixtures, including real MSAL generation tests retained from the callback repair. No live credentials, cookies, authorization codes or tokens were used or persisted. Live deployment and SharePoint acceptance remain with the operator. Azure MCP best-practices tools were unavailable; official Microsoft guidance above was consulted.

All 80 Python tests and eight Node tests passed. TypeScript validation and the Vite production build passed. Tests cover pagination, foreign next-link rejection, ambiguous IDs/paths, nested and empty folders, cap ordering below/above availability, metadata-only batched preview resumption, duplicate-content revision identity, current-only payload/manifest/native numbering, incomplete/inaccessible source rejection, frozen owner-bound confirmation, reservation exclusion, verified baseline skips, unknown existing-target conflicts, deterministic children across restarts, same-name files in distinct folders, lost publish acknowledgement, concurrent target creation, edited staging rejection, aggregate bytes counted once, read/write folder warnings, omitted hidden color not being assumed equal to default, existing-folder preservation, known lease loss, stale progress ETags and uncertain acknowledged imports without resubmission. OpenSpec validation passed without warnings, whitespace validation passed and history indexes were checked. No real SharePoint field, move, import or cleanup acceptance is claimed by these synthetic tests.

## 2026-12-12 large inventory and import recovery

The published pilot found more than 150,000 documents while still walking the source tree. Rewriting the whole job for every revision or listing a control container for every file would make the uncapped run impractical. Large selections now use private 64-row pages for revision evidence, folder fields and results. An immutable page precedes its ETag-protected cursor update. After interruption the worker can reuse that page without double counting. Confirmation checks the maximum number of major revisions on any document, the presence of minor revisions and the current target settings. The folder and document stages use separate progress denominators.

New previews use the parent lease for a document's durable import state. The worker persists dispatch intent before a Migration API call. A lost acknowledgement permits readback only. Verified imports retain private comparisons and retire their private staging snapshots. Failed staging references remain discoverable for delayed cleanup. Pre-existing inventories retain their original control path.

A synthetic source with 554,672 documents and 5,546 folders took 15 worker deliveries to scan with the fake Graph and blob clients, peaking at 369,332 KiB locally. This measures tree construction and partitioning only. The 89 backend and 11 frontend tests passed, including a simulated crash before cursor commit, cross-page resume, conflicting existing files, and recovery without another import. Live throughput and fidelity still need independent verification.

## Small document packages

[Microsoft Migration API content preparation](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package) recommends sizing packages by item count and total bytes, counting each revision. The uncapped paged worker groups up to 16 absent files, 100 revisions and 100 MB per package. A larger file uses the isolated single-document route. Existing names, duplicate leaf names and blocked parent folders end a group. All imports still use a unique staging path. Each file retains its own immutable ID, manifest item number, payload names, mapped authors, version evidence, readback and conditional publication. No package is sent directly over the final destination paths.

The worker checkpoints package membership before staging and records intent before dispatch. It keeps a shared user map and verifies each member before any publication. A lost acknowledgement permits readback only, including recovery when a subset has already been checked. HTTP 429 and 503 can defer the parent during target work as well as inventory. The selection tree uses 4,096-row blocks with 64-row revision checkpoints. Local tests cover two-file dispatch, distinct payloads and version histories, partially recovered readback, duplicate identity rejection, package limits and target retry timing. No production package acceptance is inferred from these tests.

## Count hints and cancellation

[SharePoint ItemCount](https://learn.microsoft.com/en-us/previous-versions/office/sharepoint-visio/jj245070%28v%3Doffice.15%29) counts list items. The root folder's [StorageMetrics.TotalFileCount](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.storagemetrics.totalfilecount?view=sharepoint-csom) was below the running tree count in the live test. No cause was established. The UI therefore uses only the optional item total, including folders. It falls back to indeterminate progress if unavailable or exceeded.

The operator API checks ownership, job kind and phase before recording a private, idempotent cancellation marker. The worker checks that marker before retry delays and during traversal, partitioning and revision inventory. A final check fences preview publication. The confirmation endpoint also rejects a marker that races preview publication. Cancellation makes no SharePoint calls and cannot stop a copy. Tests cover wrong operators, repeated requests, non-inventory phases, deferral and cancellation immediately before preview. The UI checks used synthetic jobs. The active ITCE job was preserved.

## Parallel folder reads

The revised live quick count returned 560,226 items including folders. During one interval the running scan advanced from 4,116 to 5,109 folders but from only 396,639 to 398,493 documents. Four independent pending folders can now be read together. A folder's continuation links and loop checks stay on that folder. Existing single-folder continuations finish in order. A failure on any response leaves the shared cursor unchanged. The worker persists only completed groups. Sorting, duplicate ID and path validation, cap selection and the read-only source boundary are unchanged. Tests force four overlapping reads, serialize cursors between pages, include an empty nested folder and inject a timeout or repeated continuation. All 100 workspace backend tests passed. The isolated pilot build passed its 94 tests.

## Revision identity

The pilot reached a validated tree of 549,452 documents. One of the first ten returned no stable Graph user ID. Rechecking the original generic revision failure from the saved tree isolated RevisionAuthorUnavailable. The source reader now checks the [corresponding list item version](https://learn.microsoft.com/en-us/graph/api/resources/listitemversion) before falling back. It rejects a different version label or timestamp and propagates transient failures. An unmapped service or site-local identity is kept separate from Entra object IDs. For a version with no identifiable user, the private evidence preserves available source identity fields and a deterministic per-revision marker. The original submitter substitution rule applies and the private resolution identifies the missing source identity. Readback still requires a matching destination author ID, timestamp, payload hash, length and revision history. Rechecking applies only to failed legacy metadata reads. It cannot authorize or restart a transfer.

## Post-import verification and ETag changes

An ETag can change even when a subsequent full comparison of all revision labels, UTC timestamps, authors, sizes and hashes succeeds. This happened on the pilot. The specific cause is unknown. A conditional move still requires the exact ETag checked and the original file GUID. An ETag change before publication now requires an additional full comparison. A second change during the move remains a conflict. An ETag change during final verification requires a new read and a stable identity across that read. The separate pilot check reads original and final histories, computes aggregate counts and verifies the absence of the temporary folders. It never writes to either SharePoint site. Refreshing a matching private baseline uses a conditional blob update.

## Changes during long previews

A large inventory may be hours old when a revision page is read. If the ETag differs before the page is frozen, the worker resolves the exact path on the same drive, requires the original file ID, rejects remote items and reads the entire selected history once more. A second ETag change or a replacement blocks the preview. The persisted page is immutable. No refresh runs after confirmation. Tests cover a replacement, an unstable second read and a successful reread with URL encoding.

## Destination property parsing

The first staged MHT differed in SHA-256 and length by 700 bytes. Its independently reread source matched the original evidence. A single operator-confirmed repeat used a new staging folder and import ID while the dedicated destination library's ParserDisabled property was true. The worker restored the previous false value and checked the readback. The ten published files then passed independent verification including the MHT. This is evidence from one file. It does not establish that all file types will be preserved. The temporary retry route was removed. Disposal of a superseded temporary file requires verified final results, a matching prior import, folder and file identities, matching full revision evidence, conditional ETags and an empty folder check.

## Conflicting identity evidence

An uncapped inventory reached revision enumeration and stopped with RevisionIdentityMismatch. A different list version label still blocks enumeration. When the label matches but the timestamp differs, discard that optional list record entirely, including the editor lookup ID and display fields. Preserve the authoritative drive version, timestamp and content and mark the unavailable identity using the existing substitution policy. Private evidence records why the lookup was rejected. The read-only recovery reuses the saved tree once. It cannot confirm or execute the copy.

## Inventory connections

The full inventory selected 549,467 documents and 10,774 folders. After resuming from the saved tree, the first five minutes yielded about four document histories per second. During paged revision inventory each of the four reader threads can reuse one dedicated HTTPS connection to Graph. The reader accepts only the v1.0 Graph origin and uses GET. Redirects fail closed. HTTP status and Retry-After headers remain available for the worker. Connections are closed when the pool exits. Document downloads use their original transport. The first interval after deployment still included throttling, so there is no reliable speedup estimate.

## Throughput and version selection at confirmation

The first 5,568 documents had 6,657 revisions. This path-ordered sample is not random. The ten-file pilot used individual imports. It cannot establish sustained package throughput. For 549,467 documents, each additional second of serial processing adds 6.36 days. Recompute estimates after measuring the first grouped transfers, including import waits and backoff. A second submission to the same file [replaces its versions](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package). No incremental overwrite is enabled.

A four-reader pool fills a free slot immediately. Completed rows in a throttled page are saved privately until the whole page can be frozen. Current-only volumes for already inventoried pages come from private evidence. The final confirmation rechecks eligibility and records the selected mode and bytes. A full history selection can narrow to the first revision per document. The frozen pages remain unchanged.

Source authentication is reused within one library invocation. A transfer package buffers at most 16 MiB of revision data, up to 4 MiB per revision. Small payloads use a create-only blob upload. Larger revisions retain range checkpoints. Uploaded snapshot digests are verified before import and the source ETag is checked again immediately before dispatch. Destination staging and final checks remain independent.

## Grouped post-read validation

For eight or more files sharing a parent on a page, the inventory now checks their ETags together after reading the revision metadata. A match requires the same source ID and exact name, file type and ETag. A changed item is rechecked at the original path. Files beyond three folder responses fall back to individual checks. Interrupted pages still require post-read validation on resume. The 64-file unit fixture required 65 requests instead of 128. The first 256 live checks were all satisfied by grouped responses. This reduces calls without assuming any specific service quota or time saving.

For large folders the first three Graph pages may never include the next group. The first 3,584 grouped checks included 2,607 individual fallbacks. Request name ordering and retain a single folder-specific continuation in private job progress. This is only a hint to find the appropriate folder page. Reread it after fetching the next group of versions. An expired continuation falls back to the first page. Unmatched documents still receive direct checks.

## Direct synchronization and replacement

[Graph drive delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0) provides the initial enumeration and subsequent changes. Stream bounded pages and keep server continuations in private job data. Re-resolve live IDs, collapse repeated events within a page, and compare the baseline on subsequent occurrences. Store the new cursor conditionally after the final verified page. A 410 response requires a fresh pass. Never use a partial preview as a synchronization cursor.

[Migration API resubmission](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package) replaces version history. Reimport to staging, then use [conditional moves](https://learn.microsoft.com/en-us/graph/api/driveitem-move?view=graph-rest-1.0) and [conditional recycling](https://learn.microsoft.com/en-us/graph/api/driveitem-delete?view=graph-rest-1.0) in the same drive. Never target an unverified existing file with the migration import. Local tests cover final readback failure, stale ETags, precondition failure, interrupted moves, private cursor isolation and conflict retention. Live SharePoint behavior, link changes and recovery from service failures require a separate pilot.

## Destination path resolution during direct copy

The first page contained 166 folders and 52 documents. A destination path read returned HTTP 403 at depth six after 136 folders. A read-only check confirmed that the destination root was accessible and no package or individual import was pending. A single recovery resumed that same job. Graph resolved the relative path using the ID of the parent folder. All 166 folders were processed with zero blocked branches. A rejected path alone never implies absence. A repeated denial records a blocked branch and prevents delta promotion. Tests cover parent identity checks, repeated rejection, grouped totals and the one-time probe. No permission or source changes were made.

## Current-only package recovery

At 14:29 UTC the first direct page stopped with HTTP 409. Six failures were visible in the SWA. Private comparison records included two additional mismatches in a submitted twelve-member package. Eight SHA-256 differences included three length differences. Five of eight files had the OneNote section extension. A scoped recovery checked the previous pilot, operator, destination and source IDs, reservation and prior parser state. The Worker persisted a restoration obligation before temporarily disabling the parser on the dedicated destination. It resumed verification of the submitted package without repeating the submission. Only closed unpublished staging failures received new child IDs for one retry. Evidence for rejected children was retained. This setting alone did not resolve every discrepancy.

An HTTP 409 or unstable download during readback after confirmed JobEnd is isolated to the affected member. Recovery without JobEnd remains conservative. A package that cannot read source bytes consistently may split into individual work only before durable dispatch. Keep the prior member evidence and use different IDs for the individual work. Neither path waives the final checksum check. An in-memory drive membership check is reused for the same Graph client, site and drive only. Files already verified during package readback avoid a duplicate pair of source and destination lookups before publication.

## Bounded current reads and OneNote diagnosis

A current package now uses at most four independent HTTP readers with one shared in-memory credential and at most 4 MiB of cached payload per reader. Ordered preparation starts only after all readers finish. The worker keeps destination writes serial. An unstable source read can identify its member by index. Before dispatch only, isolate that member for individual processing and give the others fresh identities so they can be grouped again. Tests exercise uneven groups, concurrent reads, byte budgets, abort before destination preparation, and association of failed reads with their source item.

[Microsoft OneNote migration guidance](https://learn.microsoft.com/en-us/sharepoint/dev/apis/onenote-migration-service) describes candidate folders and tagging only at the top level. [Graph package metadata](https://learn.microsoft.com/en-us/graph/api/resources/package?view=graph-rest-1.0) indicates when the source explicitly represents a notebook. Check failed index files with stable identities and ETags first, then inspect ancestors before nested indexes with a bounded traversal. Diagnostics report counts only. This check grants no authority to transform files or publish mismatched bytes. The first unordered check found two candidates and one unresolved subtree.

The ancestor-first check at 14:50 UTC found two notebook roots and both had the Graph oneNote package marker. Treat their sections as notebook content. No conversion was requested or performed. During the same pass one spreadsheet changed after the initial delta read. A direct current page may now refresh an unpublished outdated row once. It must still match the path and source identity, pass the revision ETag check and receive fresh staging IDs. The rejected attempt stays in private evidence. Skip this retry if the submission is pending, publication has started, or a previous target was recorded.

## Progress overhead

For a synthetic set of 266 folders with four repeated field warnings and a unique path per folder, compact JSON occupied 245,253 bytes. Gzip level one used 17,295 bytes in the last iteration and took 0.70 ms on average across 100 local attempts. This measures serialization only. The production throughput improvement remains unmeasured. Use compression for direct job checkpoints at or above 16 KiB, with backward reads of legacy JSON. Deploy a compatible reader before rolling back an active compressed job. Older Workers that accept only JSON cannot resume compressed records. A test of 20 existing folders with mocked I/O needs one final progress checkpoint, down from 40, while newly created folders retain their immediate ownership checks. Read source folder fields with at most four readers and apply destination writes in sequence. Report document status on a 20 second cadence plus transitions, waits and page boundaries. Keep private details and expose only a count of field warnings alongside the total.

## Destination readback

At 15:00:56 UTC the direct job had verified 65 new files and reported 4 skipped, 16 failed and no conflicts. At 14:58:14 UTC it had verified 49. The observed 16 additional publications took 162 seconds including scheduling, changing file sizes and deployment. Treat this as a short observation, not an estimate for the library.

After a confirmed migration JobEnd, verify at most four independent temporary files concurrently. Each member has an independent opener and evidence path. Only the lease owner checkpoints results, including the successful peers of a throttled member. Unknown dispatch recovery remains serial. The same submitter lookup is reused only for an identical site, login and object ID in one package. Tests cover a throttled member, ordered results, owner-thread checkpointing, resuming only the incomplete member and resolving the submitter once per package.

## Publishing verified current documents

From 15:02:37 to 15:05:43 UTC, the same job added 32 documents and 267,183 bytes in 186 seconds, without new failures or conflicts. This short sample covers small files. The next optimization handles up to four previously verified new files with distinct paths, matching child identities and pinned ETags. It persists intent before concurrent work and results after all four workers stop. Each worker uses a separate HTTP client and rechecks the exact staged ID, conditional move and final destination. Exclude replacements, ambiguous attempts, blocked paths, and the final member responsible for staging folder cleanup. The interruption test covers a foreign target, HTTP 412 on a conditional move, HTTP 429 on a peer and lack of resubmission. Publication still needs live throughput observations.

## Current package staging

From 15:13:33 to 15:17:11 UTC three live groups added 48 verified files and 44,046,470 bytes with no additional failure or conflict. The 13.2 files per minute observation excludes folder creation and history. Current direct groups can now combine 32 distinct names within the existing byte and revision bounds. Encrypted staging uses at most four simultaneous transfers, reduced to two when a payload exceeds 4 MiB. Keep child keys, snapshot checks, digest verification, ordered manifest construction, per-member source ETags before dispatch and a single submission. The 156 backend tests include injected mismatch and duplicate child rejection. The SWA browser stopped delivering periodic job responses around 15:19 UTC. Azure control metadata confirmed continuing execution of the same job. No new sign-in requested.

## Timing study

Azure Monitor reported a mean of 0.94% across 20 one-minute Function App CPU averages between 15:07 and 15:26 UTC. The highest minute average was 1.57%. The whole app includes other triggers. From 15:30:36 to 15:34:30 UTC the direct job grew from 365 to 424 verified new files and 239,359,161 to 257,349,539 bytes. Counters included 19.143 s of initial source reads, 2.580 s of source ETag checks, 0.463 s for source authentication, 7.398 s of target path lookups, 10.108 s of staging, 48 s sleeping between import polls, 20.066 s of staged verification and about 48 s of final publication including source rechecks. AES and padding used 48 ms of thread CPU across both packages, including encrypted manifests. This time overlaps staging and manifest creation. Poll delays are controlled by the Worker, so cannot be attributed entirely to server processing.

The first timers were captured after the final checkpoint of an invocation. A large standalone transfer produced a transient cumulative duration that decreased after restart. Persist the publication result after adding elapsed time, preserving immediate checkpoints on errors. Report separate single-file phase counters. The observed 574,421,350 byte jump between 15:34:54 and 15:37:33 UTC preceded these separate counters. Do not infer stage proportions for large files from the earlier small files.

Between the last standalone result at 15:39:09 and the 15:44:03 report, 68 more files passed verification. The corresponding measured group counters increased by 31.893 s for initial source reads, 5.108 s for source ETag checks, 0.530 s of source authentication, 13.107 s for destination path lookups, 19.113 s for mixed staging I/O, 48.001 s of deliberate polling delays, 2.582 s for progress requests, 31.471 s for temporary destination readback and 73.948 s for publication and final checks. Publication includes a source ETag check. Thread CPU for AES and padding was 0.092 s and is included in staging and manifest elapsed time. Checkpoint elapsed time increased by about 1.4 s, overlapping some phases. Treat these as phase samples, not a sum of the entire wall time. Package processing crossed reporting boundaries. The aggregate package timer can omit interrupted work and is not used for attribution. Azure Monitor app CPU minute averages ranged from 0.50% to 1.00% in the 15:34 through 15:43 UTC sample. The app has no Application Insights resource in this resource group. No telemetry service was added.

## Python and .NET HTTP comparison

On 12 December the Azure configuration showed Python 3.12 with 2,048 MB per instance and a maximum of 40 instances. Job delivery currently passes one job ID and takes a renewable lease on its control container. Extra instances cannot process the same job while its lease is held. During polling delays the Worker may now read up to 16 MiB of small source files ahead in memory. Reuse requires matching site, drive, item and ETag. Seven reused reads were confirmed by 15:56:40 UTC. The live job also registered a DestinationChangedBeforePublish conflict. No change to the publication guard.

The local HTTP test used a separate loopback server process with 60 ms simulated latency, 128 requests of 32 KiB and SHA-256 comparison on each response. Python 3.12 and .NET 10 ran sequentially against the same server. Results below are median elapsed seconds of three runs. No customer data, Azure services, TLS or throttling were involved. The first exploratory run with an in-process server was excluded due to potential interpreter contention.

| Concurrent requests | Python urllib threads | Python persistent connections | Python aiohttp | C# HttpClient |
| --- | ---: | ---: | ---: | ---: |
| 1 | 7.882 | 7.823 | 7.824 | 7.832 |
| 4 | 2.024 | 2.006 | 1.982 | 1.963 |
| 16 | 0.527 | 0.518 | 0.523 | 0.496 |
| 32 | 0.291 | 0.276 | 0.285 | 0.252 |

Throughput gain is Python elapsed time divided by C# elapsed time minus one. Against threaded urllib this gives 3.1%, 6.3% and 15.5% at 4, 16 and 32 requests. Against aiohttp it gives 1.0%, 5.4% and 13.1%. These figures do not predict end-to-end migration speed. No language migration was deployed.

## Concurrency trial

The four-lane reference on page five advanced from 624 at 15:52:02 UTC to 794 created at 16:03:35 UTC (170 files in 693 seconds, 14.72 per minute) with the folder count unchanged at 608. These are elapsed-time samples, not controlled comparisons on identical files. Use at least 96 additional created files per setting and change concurrency only at invocation boundaries. Start at six, then try eight, ten and twelve. Source preparation, grouped destination readback and publication use the trial width. The staging byte and concurrency limits remain independent. [Microsoft guidance on throttling](https://learn.microsoft.com/en-us/sharepoint/dev/general-development/how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online) describes Retry-After and rate limit signals. Stop further increases if remaining quota is at most 20 percent or a request is throttled. Preserve a delayed retry and halve the setting. The tests include both 429 and 503, reading the longest active delay and a simulated low quota.

### Live sample on 12 December 2026

Only the existing direct job ran. UTC wall time includes delays, retries and page transitions. Count only newly verified files. Use decimal MB and consecutive cumulative counters. Samples have different file sizes and folder counts. The six-lane sample starts at the last four-lane observation before the switch at 826, so four files belong to the transition.

| Concurrent operations | UTC window | Created | Files/min | MB/min | Group publication ms per created file |
| ---: | --- | ---: | ---: | ---: | ---: |
| 4 | 15:52:02–16:05:31 | 198 | 14.68 | 6.76 | 1107 |
| 6 | 16:06:02–16:14:13 | 100 | 12.22 | 57.82 | 1003 |
| 8 | 16:14:13–16:24:14 | 112 | 11.18 | 22.21 | 804 |
| 10 | 16:24:14–16:29:37 | 107 | 19.88 | 15.80 | 800 |
| 12 | 16:29:37–16:38:39 | 118 | 13.06 | 44.06 | 670 |

At twelve, excluding the initial page transition and 367 MB file, 98 new files took 396 seconds (14.85/min). No recorded quota warning or HTTP 429 or 503. The trial does not establish a service limit. Ten gave the highest observed document rate (+35.4% over four). At ten, source preparation averaged 219 ms per created file, publication 800 ms, waiting 354 ms, staged readback 213 ms, destination lookup 156 ms and encryption about 1 ms. These counters overlap and include different proportions of grouped work. Real throughput varies by workload.

Cap subsequent current copies at ten. A separate test after deployment used up to four readers for candidate destination paths. The first 32 files took 81 seconds. Over 118 files (16:41:57–16:50:39 UTC) including a page transition and retry, throughput fell to 13.56 files/min and lookup averaged 229 ms per created file versus 156 ms in the original ten-lane sample. The workload differs but there is no evidence for keeping the extra parallel requests. Restore serial lookup.

An unpublished unstable read or pre-publication conflict can be rechecked once using the same staged identity and full revision comparison. Never resubmit or overwrite an occupied path during this recovery. Exclude notebook components and replacements.

The SWA confirmed both previously unresolved non-notebook items were recovered. At 16:50:39 UTC the job reported 1,421 created, 16 failed, four skipped and no conflicts. Keep the delta checkpoint withheld while unresolved failures remain.

### Notebook readback, 12 December 2026

Two source roots have the Graph OneNote package facet. The [Microsoft conversion instructions](https://learn.microsoft.com/en-us/sharepoint/dev/apis/onenote-migration-service) require the top-level notebook folder to be marked. This alone does not demonstrate content equality. The worker sampled the smallest eligible staged component per failure category from the first sealed page, capped at 8 MB per file. Each current source download matched the saved SHA-256. For the HTTP 409 and comparison mismatch cases, the staging download had the same length and a different digest. For the unstable read case it was shorter. The target version content requests returned HTTP 400 for all three samples. These results do not prove the cause of the transformation or the status of the other components. Do not treat any of these samples as verified or promote the delta checkpoint. The probe only reads existing files, records aggregate outcomes and leaves counters and notebook tags unchanged.

### Evidence for the later history pass

The current-only comparison accepts a single destination-native revision label. Assuming a source label of 1.0 proved the destination also held 1.0 could cause an incorrect skip during the history pass. Keep the actual label from the final verified destination read in the existing baseline alongside its ID and ETag. In history mode, skip an unchanged single revision from a current-only baseline only with an exact label match. For earlier baselines, read the destination versions and recheck the path, ID and ETag. Unexpected additional versions, pagination or a racing destination edit prevent replacement. A proven different single label still requires the guarded full-history import. This change does not initiate a history job. The 173 local backend tests include matching and differing labels, stale identities, pagination, a changed ETag and a digest mismatch.

### Independent target download and timing breakdown

The one-time SharePoint REST download by pinned file UUID returned the same mismatch categories as Graph for the three staged samples (different, short, different). This rules out a discrepancy confined to the Graph download in those samples. It does not identify the conversion mechanism. No staged notebook was published.

The Dutch operator diagram in ITCE-kopie.html and ITCE-kopie.pdf uses 17:07:31–17:58:11 UTC (1,738 to 2,554 created, 841 to 1,129 folders). Individual selected timers total 2,098.822 seconds out of 3,040. Exclude the overlapping package, checkpoint and CPU counters. The unaccounted interval requires separate invocation and queue measurements. Playwright verified eleven expandable steps, the per-file view, mobile width and a single-page PDF.

### Delivery gaps, 12 December 2026

Measure active milliseconds inside direct-copy processing and milliseconds from the last metadata report to the next processing start. This gap includes the previous invocation tail and setup and may include retry delays. It is not pure queue latency. Use existing metadata updates with cumulative counters, excluding time before the first observation. After an acknowledged checkpoint at the time budget boundary, return a single UUID for the existing work queue only when the created count increased in this delivery and no group is pending, no limit or retry applies and the lease is healthy. Release the lease before writing the output binding. Preserve the minute timer for recovery and delays.

Before immediate continuation, three transitions totalled 105.240 s (35.08 s average). Exclude the deployment transition. From delivery 5 to 11 six transitions totalled 70.185 s (11.70 s average). Delivery 12 followed a retry and added 59.066 s, making the seven-transition average 18.46 s. Different files and errors preclude claiming equivalent document-rate gains. The tests include no progress, pending imports, retry, quota signals, completion and release-before-output. During this interval the same SWA job recovered from a timeout and encountered additional OneNote components beyond the two initially identified notebooks.

### Failure review, 12 December 2026

At 18:56:49 UTC the SWA and Azure reported 3,307 created, four skipped, 32 failed and zero conflicted. The worker classified all 32 failures as OneNote components by extension. These are file counts, not counts of distinct notebooks. The private cursor retains page numbers for reports with errors or conflicts, including pages that later contributed retries. Reconcile carried rows against the later report before deciding whether work remains. The per-page detail string is diagnostic and may describe an earlier transient failure. The UI shows the cumulative split only after catch-up. The deployed bundle matched the local SHA-256. Validation covered 180 backend tests, 14 frontend tests, the production build and strict change validation.

Status polling uses GetMigrationJobProgress on the destination site. The measured interval also includes deliberate waits and work on subsequent source files. A second simultaneous import would require an independent allocation of destination item numbers and a durable record per pending package.
