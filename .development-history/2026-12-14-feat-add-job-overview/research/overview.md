# Local cutover rehearsal on 14 December 2026

The destination registration, application roles, private operator bindings, summary index and lifecycle decisions were tested locally. No tenant, role assignment, resource, source data or live job changed during this rehearsal. The existing website continues to use its earlier authentication flow.

## Ownership and deployment

The infrastructure fixtures exercised destination PreDeploy and PostDeploy, conflicting definitions, separate identities, both destination callback URLs, identity federation, preservation of existing settings, installer migration, direct backend protection and publication configuration. All 76 Pester cases passed. The Bicep build, lint and parameter build used synthetic inputs. PSScriptAnalyzer was unavailable. The [deployment checks](../../../infra/README.md#verify-the-approved-test-installation) include the Microsoft references and live conditions.

The API tests covered two submitters, a separate administrator, a roleless account, an obsolete invitation, role loss, binding conflicts and callback isolation. A changed sign-in label recovered the prior jobs only under the verified destination tenant and object ID. A new owner with a reused address did not inherit them. Destination code redemption and renewal used a simulated on-demand assertion with no secret fallback.

## Browser and Worker

After building the frontend, run `node frontend/tests/browser/job-overview.cjs` from the repository root with a local Playwright Chromium installation and a Python environment containing the Worker dependencies. Set `PYTHON` to the desired interpreter if needed. The test serves built files through Playwright routing, uses two independent browser contexts and connects the real Python route and Worker to the in-memory storage fixture. All external browser traffic is blocked and Python network connections are disabled.

The administrator filtered the list to another user's active job. Dismissing the stop dialog sent no request. The accepted stop was visible to both viewers and the Worker settled it. Archiving removed the card on refresh for both viewers. The administrator's checkbox restored access to the archived card without changing the owner's checkbox. Restoring visibility returned it to both views. The only decision requests were one stop and two archive state changes. There was no new queue submission. At 375 pixels both layouts fit the viewport. Switching to another operator removed administrative data, and a roleless account saw no jobs.

The older timer, job and package consumers from `db9e88a` were exercised with local fixtures before and after a stop. A protected parent and its linked active children could not be restarted by stale deliveries. With new actions disabled, a compatible Worker settled the previous import once, preserved the remaining three unprocessed files, the owner binding, stop history and archive decision. Separate tests simulated a lost acknowledgement, destination collision, interrupted settlement, old confirmation, history replacement and checkpoint races.

## Refresh cost

A local fixture indexed 120 parent jobs split between two submitters. Forty repeated requests per view used 25 rows per response. Replacing one simulated internal child with 500,000 children in the dispatcher inventory did not change the reads or the response lengths. The personal view took one policy lookup, three private reads and one summary page. The all-jobs view used the same calls with two summary pages. Neither view issued writes, child reads or a container scan. The personal median was 1.91 to 1.93 ms and the administrative median was 3.67 to 4.16 ms with in-memory storage. This measures local processing only. The number of summary pages still grows with the number of submitted jobs.

## Test isolation

Running the legacy split tests immediately before the combined preview and archive test reproduced a stale summary. The nested pipeline fixture had left its mock of the publisher active. Registering the nested cleanups on the outer case restored the real publisher and environment. The eight tests in that order and the full combined Python suite passed. No change to production publication was required.

## Outstanding live checks

Tasks 6.2 through 6.4 remain open. Verify the actual platform callback, role removal on fresh sign-in, direct access rejection and both delegated sign-ins including destination renewal without the old secret available to the test process. Keep that credential intact. Retire the dependency only after those checks pass. Use a separate controlled copy to verify stop, settlement and archive with concurrent viewers and compare equivalent workloads with and without the administrator view. Keep the active migration outside this test.
