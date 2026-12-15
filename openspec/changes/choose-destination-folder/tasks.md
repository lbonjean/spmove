# Destination location tasks

## 1. Authorized destination preparation

- [x] 1.1 Add destination-specific read and create contracts and validate names, site membership, folder identity and paging. Test stale pages, cross-site input, invalid names and filtered pages.
- [x] 1.2 Connect operator routes to restricted delegated destination requests. Test role, origin, source write denial, duplicate names, delayed listing and uncertain outcomes.

## 2. Durable copy location

- [x] 2.1 Verify and persist the folder on submission and confirmation. Test changed targets, identifier reuse, older jobs and protected job summaries.
- [x] 2.2 Resolve destination paths under the chosen folder in single-file, preview, publication, resume and pipeline flows. Test nested paths, existing files and lost anchors.
- [x] 2.3 Isolate checkpoint, history and profile keys by folder. Test independent baselines, original root key compatibility and unchanged library reservations.

## 3. Operator experience

- [x] 3.1 Add Dutch library creation, breadcrumb navigation, folder creation and current target display. Test keyboard operation, pending states, refresh and context changes.
- [x] 3.2 Send the verified location in all supported forms and show it on jobs. Test selection profiles, root compatibility and errors through the built frontend.

## 4. Verification and delivery

- [x] 4.1 Document operator steps and rollback. Run strict OpenSpec validation, backend tests, frontend tests, build and a Playwright exercise with isolated data.
- [ ] 4.2 Publish Worker before frontend in the authorized test installation. Verify deployed forms and destination navigation without altering existing jobs or granting rights.
