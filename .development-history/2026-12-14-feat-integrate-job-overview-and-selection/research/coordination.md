# Parent controls, selected jobs and operator boundaries

The two changes share the dispatch loop, job routes and a single operator view. Integration uses one authenticated owner and one authoritative parent decision for both whole and selected libraries. A selection is bound to the private immutable rules snapshot at submission. Only the format indicator reaches the job cards. Filters, continuation tokens and administrator summaries omit private selection rules and profiles. Administrators can see the individual document name and the file log for a library job. These views never confer use of another submitter's delegated sessions.

## Concurrency and recovery

The outer selection marker and inner control marker prevent an older Worker from admitting work it cannot interpret. Removing the scope from the parent breaks its binding to the private decision. The Worker refuses to continue when that binding or the immutable snapshot is missing. A pause suppresses open work. It still allows an accepted stop or a completion already in progress to settle.

The last profile check competes with the stop decision before publishing the profile checkpoint. A committed checkpoint can survive an interrupted response or final metadata write. Recovery checks the exact published checkpoint and its membership reference before completing the same job. A stopped or ambiguous job cannot publish new progress to the profile.

## Local checks

- Run `python -m unittest test_pipeline.LegacySplitTests test_selected_lifecycle` with `api-ui` and `api-ui/tests` on the module path. This order also checks that the nested Worker fixture releases its publication mock.
- Run the full Python and frontend suites, build the frontend and run `node frontend/tests/browser/job-overview.cjs` with Playwright and Chromium available. The process starts the local Python routes with private in-memory storage and synthetic users. Browser requests use local files and the Python test process. External service calls are blocked.
- The browser exercise verifies a stopped job and shared archive changes, saves an owner's restricted profile, changes the operator and checks that the tree and profile have cleared. Losing the application role during a second save must clear the job cards and profile immediately. A delegated site sign-in challenge preserves the operator and clears the site selection.
- The installer tests exercise selection off by default, activation, preservation and explicit pause on upgrade. The original proposals are preserved in the feature branches. See the [release checks](verification.md) for subsequent operator decisions and outstanding acceptance checks.

Production rollout remains separate. Complete the [identity checks](../../../infra/README.md#verify-the-approved-test-installation) with approved accounts before retiring any credentials. Use an isolated copy for the live stop and load comparison. Do not use the running migration to test a stop.
