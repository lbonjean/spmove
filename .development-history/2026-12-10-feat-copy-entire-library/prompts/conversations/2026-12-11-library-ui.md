# Whole-library controls and safe initial execution

## User prompts, verbatim

```text
wat moet ik invullen bij folder?
```

The supplied screenshot showed the single-file PoC input labelled “Bestandsnaam of pad binnen de bronbibliotheek”. The response explained that the field expected one file and that whole-library controls were still missing.

```text
ok, voeg dat dan maar toe.
```

The assistant identified that the existing Migration API replaces an existing file and its history, conflicting with the planned safe append behavior. The user explicitly approved the following first-release scope through the clarification tool:

```text
Ja, begin met deze veilige beperking
```

The approved choice was new-file copying, skipping existing files only on verified equality, and preserving other existing files as conflicts. No approval was given for replacing destination histories, publishing code, changing credentials or mutating source files.

## Delivered implementation

Continued the existing copy-entire-library change on feat/copy-entire-library. Added whole-library UI controls, full-history/current-only selection, an optional positive document cap, asynchronous inventory cards, version-setting checks and explicit confirmation. The one-file PoC remains selectable. Preview creates only private work and performs read-only SharePoint inventory; confirmation accepts only the job UUID and rechecks the original owner, both site owners, grants and destination settings.

Added deterministic paged library inventory, persisted selection and batched preview processing. The existing timer/queue/lease worker now handles parent library jobs and deterministic per-document children. Children reuse the existing source app-only reader, author mapping, staged import and readback. Verified new imports are published from unique temporary folders to their preserved relative paths with conflict=fail, verified ETags and post-move fidelity checks. Durable publication intent and destination GUID checks reconcile a lost move acknowledgement. Existing files are never sent to the replacing import API. Unchanged verified baselines allow safe skips; other existing files become conflicts.

Added best-effort new-folder primitive field mapping and explicit color reads, conditional field updates, readback and private warnings. Existing different folder values remain intact. Added aggregate document counts/volume, hidden child rows and parent cleanup tracking. Tokens and secrets remain server-side; source file operations remain reads. Updated design, specification and process documentation for the approved first-release restriction. Tasks 2.1 and 2.2 were completed through local tests; execution, append, source immutability and folder fidelity pilot tasks remain open for further work and live acceptance.

## Validation and operator handoff

No live SharePoint migration or code publication was performed by the agent. The existing post-deploy callback changes had already been run by the operator and the browser reached library selection. This change requires publishing Worker and Frontend only, followed by a small capped preview in the agreed test libraries before confirming a copy. Real move/history fidelity, collision behavior, folder colors and restart/cleanup acceptance remain unverified. No new Entra phase, secret issuance or Bicep deployment is required.

Final validation: 80 Python tests passed, eight Node tests passed with subprocess isolation disabled, and TypeScript/Vite production compilation passed. OpenSpec validation and whitespace checks passed without warnings, and every development-history directory has an index. Tests cover paged/nested/empty inventory, stable limits, equal-sized distinct revisions, current-only payload selection, private preview-only work, owner-bound immutable confirmation, exclusive destination claims, stable child IDs on resume, lost publish acknowledgement, external collision and staging-edit rejection, exact once-only volume derivation, folder warning continuation, stale-checkpoint rejection, and submitted-import polling failures becoming indeterminate without resubmission. An omitted hidden color is treated as unreadable rather than falsely verified as the default. The existing general MSAL form_post warning remains unchanged from the documented static callback transport. No new dependencies or infrastructure settings were added.

Execution reservations also cover newly submitted single-file PoC jobs to avoid competing imports in the same library. Confirmed terminal jobs can release a reservation conditionally; failed or indeterminate jobs require operator review. A library with an uncertain child import stops before processing further documents. Parent checkpoint writes use ETags in addition to the existing lease, and known lease loss blocks external writes and progress changes. Task progress is 4/13 after completing 2.1 and 2.2; broader execution/live-acceptance tasks remain open.
