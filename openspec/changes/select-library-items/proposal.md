# Proposal

## Why

Operators can copy a whole SharePoint library, cap a preview by document count or submit a single path. They need to choose several folders and individual files, exclude exceptions and repeat that selection without loading a large library into the browser.

## What Changes

- Keep the entire library selected by default. Offer a second choice, **Bestanden en mappen selecteren**, after the operator chooses the source library.
- Show a paged, expandable tree with checkboxes. Selecting a folder includes its entire subtree, including unopened pages and empty folders. Allow narrower exclusions and explicit inclusions within excluded folders.
- Save the operator's rules with the job. Stream the matching items through the existing copy pipeline with their relative paths, revision choices, destination protections and progress reporting.
- Allow the operator to save a named selection profile, reuse it and request changes since its own successful baseline. Keep its change tracking independent of full-library copying and other profiles.
- Keep source access read-only. Browsing and saving a profile create no destination content and grant no permissions.

## Capabilities

### New Capabilities

- `library-item-selection` covers browsing, selection rules, execution of selected copies and profile-specific incremental synchronization.

### Modified Capabilities

## Impact

The change extends the Vue and PrimeVue operator interface, the protected operator API, the source traversal and job planning code, and private storage for selection rules and checkpoints. It reuses the existing copy queues, content transfer, verification and publication safeguards. It requires no new identity, permission or infrastructure by design.

The related `copy-entire-library` change is still in progress. This proposal adds an optional scope to that workflow. Existing full-library runs, saved checkpoints and the single-document trial keep their current behavior.
