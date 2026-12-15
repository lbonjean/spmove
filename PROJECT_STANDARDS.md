# Project standards

Project: SPMove
Standards revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`
Selection SHA-256: `71336d061b5fbce81b45b23ecfc8900c35e97c2e148d88888134c799c918ad87`

This is the self-contained, pinned snapshot of applicable shared standards.
Read it after the OpenSpec specs. Project-local agent
instructions (`AGENTS.md` files, path instructions, project lessons, and
documented project conventions and architecture decisions) take precedence
over this snapshot; their exceptions are listed under Project overrides.
User and platform instructions remain authoritative. Do not read personal
baseline files, catalog, or modules when this snapshot exists. Source paths
below are relative to the shared standards repository and are provenance only.
References to source documents within copied rules refer to their embedded
sections below, not to external files. Exempted references are shown as plain
text with their reason. No source repository access is needed.
Read this header, Project overrides, the Read index and the baseline sources;
then the modules whose triggers match the task and the reading dependencies
whose conditions apply, recursively, reading each target once. When a
condition is unclear, read the target. Read the complete snapshot for
whole-project reviews and requested refreshes.
Do not automatically refresh. Request an explicit refresh for missing coverage.
This document states rules, not a claim that existing code complies.

## Offline review basis

Use the embedded rules and external criteria for review without access to
the standards source, MCP or documentation sites. Source identities and links
are provenance only. A source instruction to consult live guidance does not
require it for review of this pinned basis. Report missing coverage and live
checks without evidence as unverified; never infer compliance from inclusion.
Project overrides and the existing instruction hierarchy remain authoritative.

## Project overrides

- Read the relevant OpenSpec requirements through the CLI. This project has an OpenSpec root and active change deltas with no published base specs at capture time. Use `openspec list --specs --json` first, then `openspec list --json` and `openspec show <change> --type change --json` for applicable deltas. Treat pending features as acceptance criteria for their change and distinguish them from released behavior. The installation process and `infra/README.md` supply the matching release procedure.
- The user-approved migration scope and `openspec/changes/copy-entire-library/specs/library-copy/spec.md` require immutable source content and protected existing files. Never grant permissions or activate privileged roles as a side effect of discovery, deployment or testing. Site access setup is a separate explicitly authorized operation. No past file-log backfill or automatic repair of closed failures is part of the rollout.
- The operator-access delta under `openspec/changes/add-job-overview/` selects destination-tenant Entra app roles, custom SWA authentication and workload federation. Apply this to the role-based release. Legacy invitation setup belongs to the older release only. Invitations do not authorize migrated users. Keep source and destination site sessions independent from website authentication. Preserve separate administrator PreDeploy and PostDeploy, and leave consent and user assignments with the tenant administrator as described in `infra/delegated-app-handoff.md`.
- The job-overview and job-stop deltas in `openspec/changes/add-job-overview/` and `process.md` govern role-based job visibility and control. Administrators may read all installation jobs and issue authorized stop and archive decisions. Pause and resume remain with the owner. Never include private authentication data in summaries or logs. Root-only jobs retain their existing contract across selection upgrades.
- The accepted destination-location request and `openspec/changes/select-library-items/specs/library-item-selection/spec.md` keep source selection independent of the destination. Only explicit destination actions may create content. Changing a folder must not bypass a destination-library reservation or reuse unrelated copy state. Retain the root as the default. These requirements apply to implementation and review of the corresponding features.
- `infra/README.md`, `infra/scripts/deploy.ps1` and `infra/scripts/publish.ps1` use the existing PowerShell, Bicep, Functions Core Tools and SWA CLI installation flow. Preserve scoped, reversible releases to the authorized test installation and the Linux Python 3.12 prepared payload. Generic remote builds or a new azd or CI release path would change that operational contract. The GitHub Actions module supplies package defaults and applies to a future workflow, without requiring workflow creation during review.
- Microsoft’s migration speed page suggests at least 250 files per transfer. The content package guide recommends staying below 250 items or 250 MB. Favor the stricter ordinary batch bounds in `api-ui/library_package.py` and the bounded asynchronous copy requirements in `openspec/changes/copy-entire-library/specs/library-copy/spec.md`. Target 225,000,000 bytes with ceilings of 249 entries and 249,999,999 bytes for grouped current-version copies. Keep service acknowledgement separate from confirmed publication. This trades more submissions for bounded work and predictable recovery.
- The copy verification modes in `openspec/changes/copy-entire-library/specs/library-copy/spec.md` and `process.md` distinguish full verification, sampling and explicit import trust. A qualifying advisory discrepancy may be logged once per file. Never report service-only evidence as an independent hash check. Keep final path, identity and overwrite protections in every mode. Keep existing unittest, Node and Pester suites as the project test frameworks.

## Known deviations (not exemptions)

- `technologies/azure-functions.md` requires distinct functions per method and route. `api-ui/operator_api.py` still dispatches GET and POST actions through a parameterized route. No exception is recorded. This increases the chance of route and authorization drift. Compare every action to SWA method rules and plan separate host routes with coverage for denied requests.
- `technologies/azure-storage/queues.md` calls for poison handling and alerts. Queue and host configuration are present in `infra/` and `api-ui/host.json`, but the repository does not establish a deployed poison-queue alert or its owner. Verify external coverage or add an operational response and alert in an approved infrastructure change. Silent stalls are a risk.
- `technologies/devcontainers.md` calls for deliberate version pins and a usable setup hook. `.devcontainer/devcontainer.json` contains floating feature references and a commented setup hook. The lock file does not describe a complete project bootstrap. Verify a clean rebuild, pin required inputs and supply idempotent project setup.
- The Vue module prefers PrimeVue DataTable and its list controls. The role-based release uses custom job articles in `frontend/src/App.vue` and a paged native table in `frontend/src/FileLog.vue`. Verify focus, semantics, keyboard navigation, page changes and mobile readability. Document the design decision or adopt shared components where they improve usability.

## Excluded scope

- `technologies/azure-logic-apps.md` is outside scope. Dispatch, timers and transfer work use Functions and Storage Queues.
- `technologies/entra-cloud-sync.md` is outside scope. Identity registration and SharePoint document synchronization do not configure directory synchronization agents.
- No separate integration API, AI workload or existing GitHub Actions workflow was identified. Embedded defaults for those boundaries apply only if they enter scope. No personal setup, account details, live credentials or workstation login instructions are part of this selection.

## Read index

Baseline sources apply to every task. Read another module when its trigger
matches the task; project paths show where it usually applies. Markdown
links inside rules do not make their targets required reading.

- [core/general.md](#source-core-general-md)
  - Read when: always (baseline).
  - Project paths: not path-specific.
  - Dependencies: none.
- [core/architecture.md](#source-core-architecture-md)
  - Read when: always (baseline).
  - Project paths: not path-specific.
  - Dependencies: none.
- [core/security.md](#source-core-security-md)
  - Read when: always (baseline).
  - Project paths: not path-specific.
  - Dependencies: none.
- [core/secrets.md](#source-core-secrets-md)
  - Read when: Planning, implementing, operating or reviewing secret input, deployment, verification or Key Vault references.
  - Project paths: not path-specific.
  - Dependencies: none.
- [core/documentation.md](#source-core-documentation-md)
  - Read when: Designing, writing or reviewing documentation or operator handoffs and their replies. Merely suggesting a README or answering a chat question does not qualify.
  - Project paths: not path-specific.
  - Dependencies: none.
- [core/collaboration.md](#source-core-collaboration-md)
  - Read when: Recording or reviewing project history, evidence retention or traceability requirements. Looking up lessons or reporting verification alone does not qualify.
  - Project paths: not path-specific.
  - Dependencies: none.
- [workflows/azure.md](#source-workflows-azure-md)
  - Read when: Planning, implementing, diagnosing, operating, deploying or reviewing Azure resources, SDK calls, identity or Entra changes. Consult before substantive work with the owning modules.
  - Project paths: not path-specific.
  - Dependencies: none.
- [workflows/code-reviews.md](#source-workflows-code-reviews-md)
  - Read when: Reviewing code or a pull request.
  - Project paths: not path-specific.
  - Dependencies: none.
- [workflows/lessons-learned.md](#source-workflows-lessons-learned-md)
  - Read when: Making project changes when a lessons index exists, or recording a durable finding after a verified fix.
  - Project paths: not path-specific.
  - Dependencies: none.
- [workflows/pull-requests.md](#source-workflows-pull-requests-md)
  - Read when: Preparing branches, commits or pull requests, or reviewing their delivery procedure. Mentioning future delivery or inspecting Git state alone does not qualify.
  - Project paths: not path-specific.
  - Dependencies: none.
- [architecture/frontend-tables.md](#source-architecture-frontend-tables-md)
  - Read when: Planning, implementing, diagnosing or reviewing grids, record lists, forms, paged job views and file logs, including before UI files exist. Use alongside Vue.
  - Project paths: `frontend/src/**`
  - Dependencies: none.
- [architecture/fullstack.md](#source-architecture-fullstack-md)
  - Read when: Planning, changing, operating or reviewing this application’s SWA topology, UI API and worker boundaries, shared logic or caching. A single Vue component or standalone Function does not select the whole profile.
  - Project paths: `api-ui/**`, `frontend/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
- [architecture/azure.md](#source-architecture-azure-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing cloud design, Entra registration, service principals, operator tools and handoffs. Read Operator-managed Entra registrations outside Bicep before preparing Entra scripts, commands or handoffs.
  - Project paths: `infra/**`, `infra/scripts/entra.ps1`, `process.md`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
- [architecture/abbreviations.md](#source-architecture-abbreviations-md)
  - Read when: Choosing, maintaining or reviewing abbreviations in Azure resource names, including provisioning and deployment changes.
  - Project paths: `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
- [architecture/authentication.md](#source-architecture-authentication-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing identity, authorization, authentication, sessions, app roles, grant checks or secrets.
  - Project paths: `api-ui/**`, `frontend/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — when planning, changing, deploying, operating or reviewing Azure-related behavior
- [architecture/storage.md](#source-architecture-storage-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing data persistence, access patterns, durability, cleanup or concurrency.
  - Project paths: `api-ui/**`, `infra/**`
  - Dependencies: none.
- [technologies/azure-functions.md](#source-technologies-azure-functions-md)
  - Read when: Planning, changing, deploying, operating or reviewing Function App code, triggers or configuration
  - Project paths: `api-ui/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
    - [technologies/azure-static-webapps.md § Browser authorization](#source-technologies-azure-static-webapps-md--browser-authorization) — when changing authorization at the linked UI API boundary
    - [architecture/authentication.md](#source-architecture-authentication-md) — when changing authentication or authorization
- [technologies/azure-static-webapps.md](#source-technologies-azure-static-webapps-md)
  - Read when: Planning, changing, deploying, operating or reviewing Static Web Apps configuration and linked API boundaries
  - Project paths: `frontend/**`, `api-ui/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
    - [architecture/authentication.md](#source-architecture-authentication-md) — when changing authentication, authorization or role authority
- [technologies/azure-storage/INDEX.md](#source-technologies-azure-storage-index-md)
  - Read when: Planning, implementing, troubleshooting, deploying, operating or reviewing Azure Table or Queue access and resource initialization. Read the relevant detail modules.
  - Project paths: `api-ui/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
- [technologies/azure-storage/tables.md](#source-technologies-azure-storage-tables-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing Table access, key design, authorization, retention, projection and pagination.
  - Project paths: `api-ui/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
    - [technologies/azure-storage/INDEX.md](#source-technologies-azure-storage-index-md) — always (unconditional prerequisite).
- [technologies/azure-storage/queues.md](#source-technologies-azure-storage-queues-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing Queue producers, triggers, backpressure, retries and recovery.
  - Project paths: `api-ui/**`, `infra/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
    - [technologies/azure-storage/INDEX.md](#source-technologies-azure-storage-index-md) — always (unconditional prerequisite).
- [technologies/bicep.md](#source-technologies-bicep-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing Bicep templates, modules, parameters and their deployment contract.
  - Project paths: `infra/**/*.bicep`, `infra/**/*.bicepparam`, `infra/scripts/**`, `infra/tests/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — always (unconditional prerequisite).
- [technologies/css.md](#source-technologies-css-md)
  - Read when: Planning, implementing, diagnosing or reviewing styles, layout, responsive behavior or deployed CSS.
  - Project paths: `frontend/src/**`, `frontend/public/**`
  - Dependencies: none.
- [technologies/devcontainers.md](#source-technologies-devcontainers-md)
  - Read when: Planning, implementing, troubleshooting, operating or reviewing the development container, its image, features, setup and rebuilds.
  - Project paths: `.devcontainer/**`
  - Dependencies: none.
- [technologies/github-actions.md](#source-technologies-github-actions-md)
  - Read when: Review Azure deployment defaults for local or automated publishing. Also apply the workflow rules when designing, implementing, diagnosing, deploying, operating or reviewing GitHub Actions.
  - Project paths: `infra/scripts/publish.ps1`, `.github/workflows/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — when planning, changing, deploying, operating or reviewing Azure-related behavior
- [technologies/powershell.md](#source-technologies-powershell-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing PowerShell scripts, functions and tests.
  - Project paths: `infra/scripts/**`, `infra/tests/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — when planning, changing, deploying, operating or reviewing Azure-related behavior
- [technologies/python.md](#source-technologies-python-md)
  - Read when: Planning, implementing, diagnosing, deploying, operating or reviewing Python code, dependencies or tests.
  - Project paths: `api-ui/**`
  - Dependencies:
    - [workflows/azure.md](#source-workflows-azure-md) — when planning, changing, deploying, operating or reviewing Azure-related behavior
- [technologies/vue.md](#source-technologies-vue-md)
  - Read when: Planning, implementing, diagnosing, building, deploying, operating or reviewing the Vue application and frontend integration.
  - Project paths: `frontend/**`
  - Dependencies:
    - [architecture/frontend-tables.md](#source-architecture-frontend-tables-md) — when designing, changing or reviewing frontend tables, record lists or CRUD interactions
- [Scope of Azure reviews](#guidance-azure-review)
  - Read when: Reviewing Azure design, deployment, SDK integration or operations.
  - Project paths: not path-specific.
- [Controlled application and infrastructure rollout](#guidance-azure-changes)
  - Read when: Planning, changing, deploying or reviewing templates, scoped switches and handoffs.
  - Project paths: not path-specific.
- [SWA authentication and access boundaries](#guidance-swa-identity)
  - Read when: Reviewing browser identity, routes, role mapping or linked Function protection.
  - Project paths: not path-specific.
- [Application identities and delegated sessions](#guidance-entra-sessions)
  - Read when: Reviewing Entra phases, browser callbacks, account switching or silent renewal.
  - Project paths: not path-specific.
- [Runtime credentials and rotation](#guidance-key-vault)
  - Read when: Reviewing secrets, configuration, deployment or workload identity changes.
  - Project paths: not path-specific.
- [Worker and website publication](#guidance-publish-artifacts)
  - Read when: Changing, reviewing or executing local packaging and publication.
  - Project paths: not path-specific.
- [Function queues, concurrency and timers](#guidance-queue-recovery)
  - Read when: Reviewing job dispatch, worker stages, retries, timer checkpoints or capacity.
  - Project paths: not path-specific.
- [Storage keys, isolation and concurrency](#guidance-storage-consistency)
  - Read when: Reviewing durable jobs, checkpoint ownership, log access, pagination or cleanup.
  - Project paths: not path-specific.
- [Site access and destination preparation](#guidance-graph-access)
  - Read when: Reviewing site resolution, library discovery, folder navigation or creation.
  - Project paths: not path-specific.
- [Graph changes, versions and throttling](#guidance-graph-synchronization)
  - Read when: Reviewing inventory, delta cursors, version capture, concurrency or retry policy.
  - Project paths: not path-specific.
- [SharePoint Migration API submission and settlement](#guidance-migration-safety)
  - Read when: Reviewing packages, import state, version retention, integrity or performance.
  - Project paths: not path-specific.

<a id="guidance-azure-review"></a>
## External guidance: Scope of Azure reviews

Source: Microsoft Learn · [Well-Architected security](https://learn.microsoft.com/en-us/azure/well-architected/security/) · [Azure MCP Best Practices](https://learn.microsoft.com/en-us/azure/developer/azure-mcp-server/tools/azure-best-practices)
Consulted on: 2026-12-15
Read when: Reviewing Azure design, deployment, SDK integration or operations.

Trace each caller and its data flow across browser, SWA, Functions, storage, Entra, Graph and SharePoint. Verify identity and authorization separately at each trust boundary. Identify the minimum effective resource, role and operation. Require an explicit deployment scope and a recovery path for durable state.

Check private access, protection in transit and at rest, sanitized telemetry, recovery from partial operations and credential rotation. Distinguish permissions already present from provisioning permission. Report unavailable operational evidence without granting access to obtain it.

Limitations: Azure MCP Best Practices was unavailable. The official service documentation supplied the criteria here. Live tenant, platform, policy and network state require separate dated evidence.


<a id="guidance-azure-changes"></a>
## External guidance: Controlled application and infrastructure rollout

Source: Microsoft Learn · [Bicep best practices](https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/best-practices) · [Resource Manager What-If](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-what-if)
Consulted on: 2026-12-15
Read when: Planning, changing, deploying or reviewing templates, scoped switches and handoffs.

Validate the target tenant, subscription, resource group and instance against the installation record. Use typed parameters, symbolic references and deterministic ordering for dependent resources. Keep credential values out of outputs. Check generated templates and parameter files.

Preview the exact parameter combination, including default-off switches. Examine replacements, deletions, unexpected networking or role changes and complete settings collections. Treat unsupported or unevaluated changes as unknown and compare live readback to the intended state.

Verify effective application settings against the consumer contract, including exact lowercase boolean strings. Check the linked backend after a configuration restart. Do not copy secret settings into a report. Retain the last verified handoff when verification fails.

Limitations: An infrastructure preview cannot establish successful authentication, absence of drift after deployment or live availability.


<a id="guidance-swa-identity"></a>
## External guidance: SWA authentication and access boundaries

Source: Microsoft Learn · [SWA custom authentication](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom) · [Role assignment](https://learn.microsoft.com/en-us/azure/static-web-apps/assign-roles-microsoft-graph) · [User information](https://learn.microsoft.com/en-us/azure/static-web-apps/user-information) · [Routing](https://learn.microsoft.com/en-us/azure/static-web-apps/configuration) · [Linked Functions](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own)
Consulted on: 2026-12-15
Read when: Reviewing browser identity, routes, role mapping or linked Function protection.

Bind the custom Entra provider to the destination tenant and registered application. Route resolution stops at the first matching path and method. Place the administrative GET rule before broader operator rules, restrict other methods, and ensure static fallback cannot expose API responses.

Use the platform role source to map approved tenant roles. Reject missing, foreign, ambiguous and unassigned identities. Treat invitations as obsolete for this provider. Check role changes with a fresh session. Keep authentication payloads and private identity caches outside logs.

Accept platform-provided principals only via the authenticated linked site. Check private current bindings and enforce tenant, owner and administrative permissions server-side. Direct backend and external role-callback requests must have no authority to create bindings. Verify the actual link, HTTPS, default denial and absence of bypass paths.

Limitations: Role assignment via a function is documented as preview. Verify Flex hosting compatibility on the actual installation. Multi-user, role removal and unassigned account scenarios need dedicated identities.


<a id="guidance-entra-sessions"></a>
## External guidance: Application identities and delegated sessions

Source: Microsoft Learn · [Federated managed identity](https://learn.microsoft.com/en-us/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity) · [Authorization code and hybrid flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [Web token settings](https://learn.microsoft.com/en-us/graph/api/resources/implicitgrantsettings?view=graph-rest-1.0)
Consulted on: 2026-12-15
Read when: Reviewing Entra phases, browser callbacks, account switching or silent renewal.

Verify the application, tenant, intended role IDs and exact Web redirects. The website provider requests both a code and an ID token. Enable and confirm Web ID-token issuance on the destination app. Preserve the independent access-token setting. Check both phases against the recorded installation.

Use distinct managed identities for website and Worker. Match the same-tenant issuer, each principal ID as the subject and only api://AzureADTokenExchange as the public-cloud audience. Use the corresponding client IDs for runtime selection. Recheck the trust after propagation.

Keep the SWA session separate from the two delegated site sessions. Validate callback state, redirect, tenant and submitting operator on the correct side. Use PKCE and server-side code exchange. Clear browser fragments promptly. Keep tokens, authorization codes and caches out of URLs sent to diagnostics, browser storage and responses.

Limitations: Effective consent, Conditional Access and renewal after token expiry require authorized runtime tests. This review grants no permission to change registration or assignments.


<a id="guidance-key-vault"></a>
## External guidance: Runtime credentials and rotation

Source: Microsoft Learn · [Key Vault references](https://learn.microsoft.com/en-us/azure/app-service/app-service-key-vault-references)
Consulted on: 2026-12-15
Read when: Reviewing secrets, configuration, deployment or workload identity changes.

Confirm the reference uses the intended vault and secret name. Set the intended reference identity and verify that it has only required read access and network reachability. Verify resolution in the consuming app without displaying values. An enabled vault entry alone does not establish successful resolution.

Allow for app-side caching of unversioned references for up to 24 hours. Use authorized refresh or configuration rollout only when appropriate and verify service health afterward. Keep the existing credential during a reversible transition until removal is separately authorized.

Limitations: Credential validity, actual network routes and cached values cannot be inferred from code.


<a id="guidance-publish-artifacts"></a>
## External guidance: Worker and website publication

Source: Microsoft Learn · [Python build options](https://learn.microsoft.com/en-us/azure/azure-functions/functions-reference-python#build-options) · [Flex Consumption](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-plan) · [Core Tools publish](https://learn.microsoft.com/en-us/azure/azure-functions/functions-core-tools-reference#func-azure-functionapp-publish) · [SWA CLI deployment](https://learn.microsoft.com/en-us/azure/static-web-apps/static-web-apps-cli-deploy)
Consulted on: 2026-12-15
Read when: Changing, reviewing or executing local packaging and publication.

Prepare the complete Linux x86-64 Python 3.12 payload in .python_packages/lib/site-packages with locked compatible distributions. Load it in isolation. Ensure host.json is at the package root, the trigger set is discovered and the remote build is disabled for this prepared package.

Build and type-check the frontend. Verify the destination issuer, route configuration and callback artifacts inside the actual output directory. Restrict the deployment token to the publish process, select the intended site and environment and compare served assets to the build.

Publish backward-compatible consumers before exposing new commands. Wait for old hosts to drain and reconcile persisted state. Verify role denial, linked health and the callable views before enabling controls. Preserve consumers for accepted decisions and pending imports through rollback.

Limitations: The project uses the existing prepared-package deployment scripts. Local build success does not prove a healthy deployed host.


<a id="guidance-queue-recovery"></a>
## External guidance: Function queues, concurrency and timers

Source: Microsoft Learn · [Queue triggers](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-storage-queue-trigger) · [Queue identity](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-storage-queue#identity-based-connections) · [Timer triggers](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-timer)
Consulted on: 2026-12-15
Read when: Reviewing job dispatch, worker stages, retries, timer checkpoints or capacity.

Use identity-based storage configuration for the appropriate account and service. Check queue names, encoding, visibility, batch size, per-instance concurrency and scale-out together. Apply shared limits across workers instead of relying on the batch size as a global limit.

Make every stage safe after redelivery, host interruption and stale leases. With default settings a message can be delivered five times including the first attempt before poison-queue transfer. Monitor that queue and define safe investigation without repeating uncertain imports.

Persist timer progress and recover on subsequent scheduled runs. A failed timer invocation has no automatic retry by default. Keep summary reconciliation and file-log projection separate from the copy acknowledgement path.

Limitations: Live delivery counts, queue depth, poison handling and sustained throughput need runtime evidence.


<a id="guidance-storage-consistency"></a>
## External guidance: Storage keys, isolation and concurrency

Source: Microsoft Learn · [Table data roles](https://learn.microsoft.com/en-us/azure/storage/tables/assign-azure-role-data-access) · [Entity group transactions](https://learn.microsoft.com/en-us/rest/api/storageservices/performing-entity-group-transactions) · [Table queries](https://learn.microsoft.com/en-us/azure/storage/tables/table-storage-design-for-query) · [Blob concurrency](https://learn.microsoft.com/en-us/azure/storage/blobs/concurrency-manage)
Consulted on: 2026-12-15
Read when: Reviewing durable jobs, checkpoint ownership, log access, pagination or cleanup.

Scope the Worker table data role to the provisioned log table. Derive partition and row keys from access patterns and stable job and file identity. Prefer exact key or partition range queries. Bind pagination to the authorized job and avoid scanning all files to render an overview.

Keep each table transaction within one table and partition with at most 100 distinct entities, one operation per entity and a total payload no larger than 4 MiB. Use repeatable keys and replay-safe writes when acknowledgement is lost.

Condition state transitions on the lease and current ETag. On a failed precondition, reload state and reconcile the decision before retrying. Prevent stale writes after loss of ownership, and avoid surfacing private blob contents.

Limitations: Actual data-plane access, firewall behavior and end-to-end file-log delivery require an authorized workload.


<a id="guidance-graph-access"></a>
## External guidance: Site access and destination preparation

Source: Microsoft Learn · [Selected permissions](https://learn.microsoft.com/en-us/graph/permissions-selected-overview) · [Site permission creation](https://learn.microsoft.com/en-us/graph/api/site-post-permissions?view=graph-rest-1.0) · [Lists](https://learn.microsoft.com/en-us/graph/api/list-create?view=graph-rest-1.0) · [List templates](https://learn.microsoft.com/en-us/graph/api/resources/listinfo?view=graph-rest-1.0) · [Folder creation](https://learn.microsoft.com/en-us/graph/api/driveitem-post-children?view=graph-rest-1.0) · [Child listing](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0) · [Drive items](https://learn.microsoft.com/en-us/graph/api/resources/driveitem?view=graph-rest-1.0) · [Item reference](https://learn.microsoft.com/en-us/graph/api/resources/itemreference?view=graph-rest-1.0)
Consulted on: 2026-12-15
Read when: Reviewing site resolution, library discovery, folder navigation or creation.

Check tenant, canonical HTTPS site, current delegated owner evidence, site-to-drive membership and the runtime reader separately. Sites.Selected requires both consent and a specific resource assignment. Never infer a grant from sign-in, create one during discovery or expand it on a failed read.

Limit explicit destination creation to a documentLibrary list on the resolved site or one folder under a verified parent on that drive. Reject invalid names, foreign parents and remote items. Request conflict failure and check the returned identity, parent, type and name. Require a read-only refresh on an uncertain creation result.

Scope folder navigation to the authorized operator, target drive and parent. Follow a validated next page even when filtering removes every file from the current page. Encode path components once, bind the chosen folder by ID and verified relative location and block publication when it no longer matches.

Limitations: Existing access can differ between sites. Document-library creation with the installed delegated permissions and tenant policy must be checked on an authorized destination.


<a id="guidance-graph-synchronization"></a>
## External guidance: Graph changes, versions and throttling

Source: Microsoft Learn · [Delta enumeration](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0) · [Version enumeration](https://learn.microsoft.com/en-us/graph/api/driveitem-list-versions?view=graph-rest-1.0) · [Throttling](https://learn.microsoft.com/en-us/graph/throttling)
Consulted on: 2026-12-15
Read when: Reviewing inventory, delta cursors, version capture, concurrency or retry policy.

Validate returned continuation origins and drive scope and follow the complete server-supplied link through the final delta link. Keep links private. Commit a new checkpoint only after the covered run succeeds. Separate tenant, drive, selected location, scope and version semantics. An invalid cursor requires a new baseline. A source deletion must never delete a destination file.

Treat version results as newest first. Collect every required page, identify the current revision and assemble chronological import order explicitly. Verify that library settings support the requested history. Missing or unstable revision evidence prevents destructive replacement.

Respect 429 and Retry-After for each failed operation, including individual batch responses. Apply bounded backoff with jitter if a delay is absent. Reduce shared pressure and persist deferred work. Retry a potentially committed write only after the result is reconciled.

Limitations: Service limits vary by tenant and workload. A short sample cannot establish sustained capacity.


<a id="guidance-migration-safety"></a>
## External guidance: SharePoint Migration API submission and settlement

Source: Microsoft Learn · [Content packages](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-content-package) · [Migration progress](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-job-progress-api-reference) · [Speed guidance](https://learn.microsoft.com/en-us/sharepointmigration/sharepoint-online-and-onedrive-migration-speed) · [Migration API](https://learn.microsoft.com/en-us/sharepoint/dev/apis/migration-api-overview)
Consulted on: 2026-12-15
Read when: Reviewing packages, import state, version retention, integrity or performance.

Create bounded encrypted packages with consistent manifest identities, source revisions, metadata and staged content. Use the project’s 225 MB fill target and 249-item ceiling below 250 MB for normal multi-file packages. Handle exceptional files separately. Do not equate service backlog limits with safe concurrent submissions.

Import into job-specific staging. A resubmission with version history can replace prior versions. Require the previous verified identity and unchanged destination before controlled replacement. An existing user file, uncertain identity or changed target must be preserved.

Persist the import identity at acknowledgement. Poll the same job from the initial position through all event pages and retain the next position. A successful submission is not settlement. Reconcile warnings, errors, partial counts, missing results and job termination before releasing reservations. Do not submit a second import to resolve an ambiguous first request.

Apply only the explicitly chosen verification mode. In trust mode a clean service result can support a reported metadata discrepancy on new files, with separate advisory rows and counts. Keep staging, final identity, path and collision checks. Report one-hour and whole-job throughput from durable publication evidence.

Limitations: Package sizing guidance differs between Microsoft pages. Project constraints are recorded below. Confirm actual live results independently of synthetic timing.


<a id="source-core-general-md"></a>
## core/general.md

Source: `core/general.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `10d5d1f9917dd9200c611fca9d397468fac448e82d5219cc7a1d53caf9b3ee61`.
Applies because: Baseline for all SPMove work and reviews.

<a id="source-core-general-md--engineering-defaults"></a>
### Engineering defaults

- Follow the project's design and naming. Write code, comments, documentation,
  commits and logs in English by default. Keep decisions and terms consistent.
- Respect scope, confirmations and existing work. Plans, trials and reviews
  grant no permission to edit or publish. Check the working tree before edits.
  Follow project delivery policy. Never merge a PR without explicit instruction.
- Prefer the smallest complete change, existing dependencies and native platform
  features. Explain necessary complexity. Ask only for a material unresolved
  choice, required permission or blocker. Continue independent authorized work.
- Use clear names, focused functions and comments explaining intent. Remove
  only obsolescence caused by this change. Prefer idempotence and never blindly
  retry non-idempotent operations. Separate environment configuration, handle
  failures explicitly and give safe, actionable diagnostics.
- Update affected docs with behavior. Preserve decisions and verified lessons.
  Require explicit traceability for verbatim prompts. Avoid routine diaries.
- Use infrastructure as code for repeatable Azure provisioning and PowerShell
  for deployment orchestration. Respect established project contracts.

<a id="source-core-general-md--validation"></a>
#### Validation

- Check affected behavior first. Broaden for dependencies, failures or material
  risks. Reuse tools. Test owned decisions, transformations, authorization,
  regressions and important failures. For simple configuration, docs and
  pass-through steps prefer targeted parsers, linters or platform checks.
  Avoid testing platform internals or incidental layout. A scenario needs
  evidence, not necessarily a separate test.
- For a diagnosed user error, search the active project for the same cause,
  fix confirmed occurrences in scope and report unresolved ones. Check quoting,
  escaping, interpolation and serialization with synthetic special characters
  across affected paths, especially for secrets.
- Run `git diff --check` for edits. Report evidence, warnings, failures and
  unavailable checks. Builds alone cannot prove deployed behavior.

<a id="source-core-architecture-md"></a>
## core/architecture.md

Source: `core/architecture.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `1ae9e9d354a3059fffb3d9d744fcb0c34aa65c6d2a22d590a6dfeabc53381525`.
Applies because: Baseline for all SPMove work and reviews.

<a id="source-core-architecture-md--living-architecture"></a>
### Living architecture

Read existing decisions and patterns before designing. Distinguish proposals
from accepted choices. Explain material alternatives, conflicts and recommended
resolution. Preserve history and align documentation with implementation.

For changes to patterns, dependencies, trust, deployment, infrastructure,
networking, storage, integrations, APIs or durable constraints, update affected
architecture documents. Record significant decisions in OpenSpec `design.md`
and durable behavior in specs. Reference any superseded archived change.
Elsewhere update `ARCHITECTURE.md` or `docs/` and use `docs/adr/` for significant
decisions, marking replaced ADRs superseded. Report discrepancies and pending
decisions. Keep proposals and validation proportional.

<a id="source-core-architecture-md--overruled-legacy-sections"></a>
##### Overruled legacy sections

In OpenSpec projects `.development-history/legacy/` is reference only. When
replacing behavior, insert this marker directly below the affected heading
in the same change and leave original text intact.

```markdown
> **Overruled** by OpenSpec change `<change-name>`; see `openspec/specs/<capability>/spec.md`.
```

<a id="source-core-security-md"></a>
## core/security.md

Source: `core/security.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `2142ae0a73e6ae8884e6ebf1a40c945e78b5c4aa09ff74f119b259b12df570bd`.
Applies because: Baseline for all SPMove work and reviews.

<a id="source-core-security-md--security"></a>
### Security

<a id="source-core-security-md--security-standards"></a>
#### Security standards

- Use least privilege for identities, roles, permissions, network access, and tokens.
- Apply least privilege within the constraints of the selected access and delegation model.
- When custom roles are unavailable, choose the narrowest suitable built-in role and document unavoidable additional permissions.
- Prefer workload identity, Managed Identity, or OIDC federation over stored credentials.
- Never commit secret values. Use the platform's secret store and document only required non-secret names and references.
- Treat all external input as untrusted; validate and sanitize it at the boundary and encode output for its destination.
- Use HTTPS for network communication and do not weaken TLS or certificate validation merely to make a test pass.
- Do not weaken authorization or other security checks merely to make a test pass.
- Avoid logging credentials, tokens, personal data, or complete request bodies containing sensitive values.
- Declare direct dependencies with compatible version ranges in manifests, commit lock files that pin the resolved versions where the ecosystem supports them, and keep dependencies current through reviewed updates.
- Include relevant security implications in implementation and code-review findings.
- Highlight security-sensitive trade-offs and unsafe local-development exceptions.
- Passwords and secrets that you generate or configure, such as service credentials and test or seed accounts, must be at least 24 characters long and contain each of the following: a digit, a punctuation mark, an uppercase letter, and a lowercase letter. User-facing password policies follow the project specification or the identity provider.

<a id="source-core-security-md--operational-security"></a>
#### Operational security

- do not activate pim roles without permissions
- if asked to activate a pim role double check with the user and ask for permission
- if data will be deleted double check with the user
- ask whether it is ok to use sudo. The only exception: inside a devcontainer, installing a package that you also add to the devcontainer setup in the same change does not require asking
- never try to elevate your permissions in entra, azure, computers and others. If additional permissions are required, consult with the user

<a id="source-core-security-md--access"></a>
#### Access

Access never grants permission to publish, deploy, delete, merge or elevate.
Use only the intended existing account. Never initiate interactive login unless
explicitly requested. Stop the affected operation if interaction is required.
Keep credentials ephemeral. Never print, persist or log them. For automated
Git/GitHub use `GH_PROMPT_DISABLED=1`, `GIT_TERMINAL_PROMPT=0` and
`GCM_INTERACTIVE=0`. Host helpers may require separate configuration.

Read [secret handling](#source-core-secrets-md) before planning, implementing, operating or
reviewing secret input, deployment, verification or Key Vault references.

<a id="source-core-secrets-md"></a>
## core/secrets.md

Source: `core/secrets.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `a901cb4f4d83a07b5485706970b578a7dd650a1374a03d0520db5f82cfada01c`.
Applies because: Managed identities, source credentials, vault settings and publish tokens.

<a id="source-core-secrets-md--secret-handling"></a>
### Secret handling

<a id="source-core-secrets-md--azure-key-vault-secret-references"></a>
#### Azure Key Vault secret references

- Always use versionless Azure Key Vault secret URIs in documentation, handoffs, configuration, deployment outputs and environment variables containing secret references. Use `https://<vault>.vault.azure.net/secrets/<secret-name>` without a version segment; do not pin references to a specific secret version.
- When an available identifier includes a secret version, derive the corresponding versionless reference before passing it to a consumer or including it in a handoff. Preserve historical evidence separately from the reference used for configuration.
- Use fictitious vault and secret names in examples. For example, `SIGNING_SECRET_URI` may reference `https://example-vault.vault.azure.net/secrets/example-secret`.
- If a consumer cannot support a versionless reference, report the concrete limitation. Do not silently fall back to a version-pinned reference.
- These requirements govern secret references. Continue to supply and handle actual secret values through the established secure input mechanisms; never expose them in documentation, outputs or logs.

<a id="source-core-secrets-md--secret-input-integrity-verification"></a>
#### Secret input integrity verification

- Treat secret values as opaque literal data. Preserve case, whitespace, quotes, dollar signs, backslashes, backticks and Unicode; do not trim, normalize, interpolate or interpret them as regular expressions or replacement templates.
- Immediately after accepting masked input or reading a supplied environment value, compute SHA-256 over its exact UTF-8 bytes before escaping, serialization or transfer. Keep the expected hash in memory for comparison with the deployed value.
- After successful explicit secret deployment, read the affected secret from the intended target using existing authorized access. For Key Vault, use its versionless reference. Capture and parse the provider response without altering the value; hash the actual secret value rather than CLI formatting, metadata or a reference URI.
- Compare the hashes in memory and report each secret by name as verified, mismatched or unverified. A match verifies preservation from accepted input to stored value; it does not prove that the application can use the secret.
- For a mismatch or unavailable verification, show a red warning explicitly requiring operator review and give a sanitized reason. Include a readable `WARNING` prefix even when color is unavailable. Both conditions are non-terminating verification warnings: allow subsequent steps to continue, but never report a mismatched or unverified secret as verified.
- Report deployment completion separately from integrity verification. Keep existing input-validation and deployment failures terminating; verification warnings do not turn a failed deployment into a successful one.
- Never display or persist secret values or hashes in logs, files, handoffs, deployment outputs or other artifacts. Release temporary references after verification and restore process environment changes in `finally`, including on failure.
- Do not grant data-plane roles, change access policies, switch identities, elevate permissions or enable template secret reads for verification. If authorized readback is unavailable, warn and leave the check with the operator.

<a id="source-core-documentation-md"></a>
## core/documentation.md

Source: `core/documentation.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `065ded4cdf1615da0c448c021d50cee99eac1df90c133fb8cec6b4baa28ed556`.
Applies because: The operator process and the administrator handoff span two tenants.

<a id="source-core-documentation-md--documentation-standard"></a>
### Documentation standard

Documentation is part of the source code and changes with the implementation.

- Write for the person who must use, operate, or maintain the result.
- Keep the root README concise: purpose, prerequisites, quick start, configuration, verification, and links to deeper material.
- Document setup, configuration, API usage, and relevant third-party dependencies.
- Explain why for non-obvious constraints. Do not narrate self-explanatory code.
- Use diagrams when relationships, flow, or topology are materially clearer visually.
- Keep documentation organized, navigable, and consistent in terminology.
- Keep commands copyable and match the project's supported shell and operating system.
- Update examples and configuration references in the same change as the implementation.
- Never include real secrets, access tokens, private keys, or production customer data.
- Use English for project documentation unless a project-specific rule explicitly requires another language.

<a id="source-core-documentation-md--operator-handoffs-and-replies"></a>
#### Operator handoffs and replies

Use this approach when handing work to another repository owner or administrator, including work that requires permissions unavailable to the current operator, such as Entra PreDeploy or PostDeploy setup.

- Deliver one concise, self-contained Markdown document. Briefly state the purpose, who must act, the target environment, required access and the intended result. Use references the recipient can access across repositories.
- Include one compact, copyable PowerShell block for the requested action. Keep commands linear and human-readable, with clear variables and brief comments where useful. Reuse existing project scripts instead of duplicating their implementation or introducing a framework.
- Supply known non-secret values and resolve derivable values from available identifiers or URIs. Ask only for genuinely missing, necessary inputs; do not leave placeholders for values that can already be determined. Use the established secure input mechanism for unavoidable secrets and never include secret values in the document or returned output.
- Keep the block within the agreed scope and ownership boundary. Do not add unrelated configuration changes, restarts or permission grants.
- State the required authenticated context and reuse an existing session. Missing permissions call for a handoff to the authorized operator, not automatic sign-in, account switching or privilege escalation.
- Put the result verification at the end of the block. Retain necessary error handling and checks that prevent execution against the wrong target, but avoid repetitive intermediate tests and speculative validation layers.
- Finish with readable, non-secret output that demonstrates the requested result. State exactly which output the recipient should return and who owns the next step.
- For dependent phases, such as Entra PreDeploy, deployment and PostDeploy, make the execution order and dependencies explicit. Provide a separate handoff block for each execution point rather than one block that runs across an unmet dependency.

When receiving a handoff or its execution results:

- Establish the requested action, target, ownership and unresolved inputs from the supplied context and relevant project material. Resolve discoverable details before asking questions, and perform only work authorized by the current request.
- Compare returned output with the requested target and result. Reply with a short, forwardable summary of what was done, what the evidence confirms and any remaining action with its owner. If the evidence is insufficient, request only the missing output or a focused follow-up check.
- Distinguish prepared commands, reported execution, verified configuration and effective runtime behavior. For example, a confirmed role assignment does not by itself prove that an application can retrieve a secret.
- When the task authorizes repository changes, record relevant non-secret confirmation beside the affected integration or in its project documentation and keep the handoff reference current.

<a id="source-core-collaboration-md"></a>
## core/collaboration.md

Source: `core/collaboration.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `a000bcfc6010f1d0ab4d421acc60c502ad99a3e04a8059e185a4e9fd32e5b18c`.
Applies because: Retained test evidence and decision history must stay sanitized.

<a id="source-core-collaboration-md--project-history"></a>
### Project history

Keep project decisions and verification with the work. Preserve existing
history and stricter local retention requirements. Routine changes need no
transcript or separate test diary. Record durable research or required evidence
once, summarizing the finding, verification, limitations and consequence.
Keep verified reusable fixes in active lessons and architecture decisions in
the governing design documents.

<a id="source-core-collaboration-md--when-a-record-is-needed"></a>
#### When a record is needed

- Use `.development-history/YYYY-MM-DD-<branch>/` with the branch's first
  record date and `/` replaced by `-`. Reuse its existing directory. Keep
  research in `research/` and conversations in `prompts/conversations/`.
- Only retain verbatim prompts for explicit user or project traceability.
  Preserve language and formatting, label gaps and redactions, and summarize
  decisions and checks in English. Exclude credentials, sensitive personal or
  customer data, hidden reasoning, raw logs and tool traces.
- Keep legacy references in `.development-history/legacy/`. Follow the
  lessons workflow for active lessons. Maintain the root README distinction
  between branch/legacy history and active guidance. Update only affected
  README links and ancestors whose navigation changes. Use `INDEX.md` for
  lessons. Leave unrelated history intact.

<a id="source-workflows-azure-md"></a>
## workflows/azure.md

Source: `workflows/azure.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `5320bd17b9744aedadb4c74f1013c3763d31527f3c2d27e806cd97b0851508d5`.
Applies because: SPMove runs on Azure and relies on two Microsoft Entra registrations.

<a id="source-workflows-azure-md--azure-best-practices-workflow"></a>
### Azure best-practices workflow

Apply this workflow when planning, developing, reviewing, deploying or operating
Azure code, infrastructure or services, including Azure SDK integrations and
Azure-related Entra work. Keep the assessment within the affected work; it does
not authorize an environment-wide audit, application migration or resource change.

<a id="source-workflows-azure-md--consult-applicable-guidance"></a>
#### Consult applicable guidance

- Before substantive planning or execution, retrieve the applicable Azure MCP
  Best Practices when the tool is available. Discover its supported resources and
  actions; select general and service-specific guidance relevant to the task.
  Use specialized guidance, such as Azure AI application guidance, when applicable.
- Reuse guidance already retrieved during the current task when it still covers
  the work. Retrieve additional guidance when the service or task scope changes.
- Verify changeable details and doubtful or conflicting recommendations against
  current official Microsoft documentation. Use official documentation as the
  fallback when the MCP tool is unavailable or cannot provide the relevant guidance.
- Identify the guidance used in the result: the tool and resource/action where
  applicable, documentation links and the consultation date. Record significant
  decisions in the project's existing specification or architecture documentation
  when that documentation needs to change; do not introduce a separate audit log.
- Report unavailable tools, inaccessible sources and checks that remain
  unconfirmed. Continue supported work within the existing authorization; ask for
  missing information only when it materially prevents a reliable result. Never
  claim compliance or live verification from merely reading guidance. Do not sign
  in, change accounts or elevate access merely to complete this consultation.

<a id="source-workflows-azure-md--self-contained-project-reviews"></a>
#### Self-contained project reviews

During explicit snapshot generation or refresh, capture the applicable external
review criteria with sources and consultation dates, plus limitations and resolved
project choices. A future review must not need MCP or external source access to
discover its rules. Use the embedded criteria for reviewing that pinned snapshot;
additional live consultation is optional for the review. Report missing coverage
and live checks without evidence as unverified, and propose an explicit refresh
when needed. This does not remove consultation for new implementation or operations.

<a id="source-workflows-azure-md--assess-and-report-deviations"></a>
#### Assess and report deviations

- Compare relevant recommendations with the governing instructions and the
  affected implementation. Apply the existing instruction precedence, including
  higher-priority user and platform instructions. External recommendations do not
  replace explicit project choices or grant permission to change them.
- Explicitly report each material deviation: identify the recommendation and its
  source, the chosen or observed approach, the governing rule or reason, and the
  relevant security, reliability, compatibility or operational consequence. State
  an unknown reason or consequence as unknown rather than inventing a justification.
- Distinguish an intentional, documented choice from unexplained implementation
  noncompliance. Report the latter with evidence and a proposed follow-up; do not
  present it as an accepted exception or repair it outside the authorized work.
- Follow a resolved higher-priority instruction and report the difference without
  adding an approval step. Ask only when a material conflict remains unresolved.
  A recommendation alone does not authorize migration or an automatic deployment.

For example, retain the established Bicep/PowerShell deployment approach when
MCP guidance prefers `azd`, and the built-in-role restriction when MCP guidance
suggests custom RBAC roles. Explain the applicable project constraint and its
consequence for the task. These examples introduce no new Azure configuration rules.

<a id="source-workflows-azure-md--sources"></a>
#### Sources

- [Azure MCP Best Practices tools](https://learn.microsoft.com/en-us/azure/developer/azure-mcp-server/tools/azure-best-practices)
- [Azure Well-Architected Framework](https://learn.microsoft.com/en-us/azure/well-architected/)

Workflow sources checked on 2026-11-25. This date does not replace current
consultation for future tasks.

<a id="source-workflows-code-reviews-md"></a>
## workflows/code-reviews.md

Source: `workflows/code-reviews.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `34ca6c8ae6b7551f11f131109ebe0d2d6f24bc7228618a2dd9d82180caea763d`.
Applies because: Common criteria for every review of code or delivery.

<a id="source-workflows-code-reviews-md--code-review-workflow"></a>
### Code-review workflow

- Review for correctness, readability, maintainability, security, and consistency with documented architecture.
- Prioritize concrete defects, regressions and unsafe behavior over stylistic preferences. Flag a missing test only when a material behavior or risk lacks adequate verification; apply the proportional validation rules in `core/general.md`.
- Check boundary conditions, failure paths, retries, concurrency, and authorization where relevant.
- Verify that documentation and architecture updates accompany behavior changes.
- Suggest performance improvements when they are supported by a plausible bottleneck or evidence.
- Give constructive, actionable feedback with file and location references where possible.
- Distinguish blocking findings from optional improvements.
- A review request does not authorize modifying the reviewed code unless the user explicitly asks for fixes.

<a id="source-workflows-lessons-learned-md"></a>
## workflows/lessons-learned.md

Source: `workflows/lessons-learned.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `3fef46d951c8426ac36599af091ce5e204d51d618d32af101572e0489464383f`.
Applies because: Apply the project lessons workflow if a lessons index exists or a verified fix warrants a reusable finding.

<a id="source-workflows-lessons-learned-md--lessons-learned-workflow"></a>
### Lessons-learned workflow

Keep cumulative, reusable project knowledge under `.development-history/lessons/` in the active project repository, never in the shared standards repository. Unlike the branch directories and `legacy/` in `.development-history/`, which are history, `lessons/` contains active project guidance. The shared repository supplies the workflow and template only. Do not load the complete history for every task.

The lessons root index is `.development-history/lessons/INDEX.md`. When it does not exist and `prompts/lessons/INDEX.md` does, read and update the lessons in `prompts/lessons/` instead. Move them to `.development-history/lessons/` only when the user requests it; a snapshot refresh does not move them.

<a id="source-workflows-lessons-learned-md--before-project-changes"></a>
#### Before project changes

When planning, reviewing or changing part of the project and a lessons root index exists:

1. Read the small root index.
2. Open only category indexes relevant to the affected technology, paths, symptoms, or failure mode.
3. Read only the individual lessons whose triggers match the current task.
4. Do not load every category or lesson by default.
5. Treat active project lessons as project-local guidance, which overrides shared standards and `PROJECT_STANDARDS.md`; such exceptions belong in the snapshot's project overrides.

Do not read conversation logs merely to discover lessons. Reusable knowledge belongs in the lessons hierarchy.

In projects with `PROJECT_STANDARDS.md`, the snapshot loader carries this route, so it applies whether or not this workflow was selected into the snapshot.

<a id="source-workflows-lessons-learned-md--after-a-verified-bug-fix"></a>
#### After a verified bug fix

Ask internally whether the fix produced a durable, reusable finding that could prevent a similar failure.

Add or update a lesson only when the finding is:

- verified by a test, reproduction, deployment, or other concrete evidence;
- reusable beyond the exact incident;
- specific enough to recognize from a future trigger, symptom, technology, or path;
- safe to store without credentials, unnecessary personal data, or customer data.

When recording a lesson:

1. Select an existing category or create a narrowly scoped category. In a project without lessons, create `.development-history/lessons/INDEX.md`, using `templates/project/.development-history/lessons/INDEX.md` from the shared standards root when available, and add the lessons explanation to `.development-history/README.md`.
2. Create one lesson file from `templates/lessons/lesson.md` in the shared standards root. When that template is not available, as in snapshot projects, use the fields listed in step 5.
3. Add a short routing entry to the category `INDEX.md`.
4. Add the category to the root index only when it is new.
5. Record the date, status, scope, trigger, related paths, finding, verified solution, verification, and practices to avoid.
6. Keep incident transcripts, raw logs, prompts, and tool traces out of the lesson.

Do not add a lesson for a typo, a one-off mistake, an unverified hypothesis, or information already expressed clearly in an existing standard.

<a id="source-workflows-lessons-learned-md--corrections-and-supersession"></a>
#### Corrections and supersession

- Correct inaccurate guidance explicitly.
- Preserve useful history by marking an outdated lesson `superseded`.
- Link the old lesson to its replacement and the replacement back to the old lesson.
- Remove secrets or unsafe data immediately rather than preserving them for history.

<a id="source-workflows-pull-requests-md"></a>
## workflows/pull-requests.md

Source: `workflows/pull-requests.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `084dcaf6a83d34cf02ab98c7d86bcd5bc69d74e985ef85e6bf182a9c683fb19b`.
Applies because: Local branches, reviewable commits and change delivery.

<a id="source-workflows-pull-requests-md--pull-request-workflow"></a>
### Pull-request workflow

- Follow project branch and commit policy. Check the working tree first. Protect
  unrelated changes and recommend a checkpoint when separation is risky.
- Commit only authorized, relevant changes. Never manufacture an empty commit.
- Run `git diff --cached --check` before committing.
- Keep commits coherent and use messages that explain the intent.
- Do not rewrite shared history or force-push unless the user explicitly approves it.
- Include implementation, relevant tests, and documentation in the same pull request.
- In the PR description, summarize the outcome, list verification performed, and call out known risks or follow-up work.
- Keep unrelated cleanup out of the pull request.
- Never merge the pull request unless the user explicitly requests it.

<a id="source-architecture-frontend-tables-md"></a>
## architecture/frontend-tables.md

Source: `architecture/frontend-tables.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `e7b09c166cd39e7d9a5554842c5aa8b1cd1c993c5a404530f6fec8d64e7f6801`.
Applies because: Operators browse jobs, select items and page through file warnings.

<a id="source-architecture-frontend-tables-md--frontend-tables"></a>
### Frontend tables

<a id="source-architecture-frontend-tables-md--applicability"></a>
#### Applicability

- Use these defaults when designing, building or changing frontend tables, regardless of framework. Explicit project requirements and documented exceptions take precedence.
- Apply interaction features where they have a meaningful purpose. Read-only tables do not gain edit or mutation controls; provide New only when the application supports creating those records.
- For editable management tables, provide selection and bulk editing of suitable shared fields by default. Record the supported fields and any project-specific exception.
- A standards update does not authorize retrofitting an existing application or refreshing its pinned snapshot. During an explicitly requested refresh, document project overrides and implementation deviations separately.

<a id="source-architecture-frontend-tables-md--search-pagination-and-sorting"></a>
#### Search, pagination and sorting

- Provide global search across relevant fields the user is permitted to access, including relevant fields not displayed as columns.
- Default to 25 records per page and offer 10, 25, 50 and 100. Reset to the first page when search, sort or page size changes.
- Make every data column sortable in ascending and descending order. Selection and action columns remain controls.
- Filter and sort the complete matching result set before paginating. For server-paginated data, sort on the server or use an equivalent complete-result strategy; never sort only the loaded page and present it as a globally sorted result.
- Use case-insensitive text ordering and appropriate numeric, boolean and chronological ordering. Define consistent missing-value handling and use a stable record identifier to break ties.
- Keep the active sort visible and accessible. If complete sorting cannot be performed within supported limits, report the limitation or failure rather than returning misleading partial ordering.

<a id="source-architecture-frontend-tables-md--opening-a-record"></a>
#### Opening a record

- Clicking a data row opens its primary detail view or a prefilled edit form/dialog. Do not require a separate Edit button by default, and do not save merely because a row was activated.
- Provide equivalent keyboard activation with visible focus. For focusable rows use Enter/Space; preserve appropriate table semantics and native keyboard behavior of embedded controls.
- Editing provides explicit Save and Cancel. Cancel does not persist changes; closing the view restores focus appropriately. Disable duplicate activation while an operation prevents safe editing.
- Checkboxes, buttons and links within a row perform only their own action, including keyboard activation. Selection and navigation controls must not also open the row's detail/edit view.

<a id="source-architecture-frontend-tables-md--selection-and-bulk-editing"></a>
#### Selection and bulk editing

- Provide row checkboxes, a visible selected count, and a header checkbox that selects all eligible records on the current page. Label the scope clearly; do not silently include off-page or filtered-out records.
- Clear selection on paging, searching, sorting, page-size changes, reloads, navigation, and account or context changes. An explicit project requirement for persistent or cross-page selection must define its scope and lifecycle.
- Offer bulk editing only for fields that can validly receive a shared value. Exclude identifiers, immutable fields and unsupported record-specific operations. Enforce permissions and validation for every affected record.
- Let users explicitly choose the fields to change and their replacement values. Show mixed values as mixed; opening the form must not convert mixed values to a default, empty value or the first record's value.
- Keep every untouched field unchanged on each record. Distinguish an intentional empty value, false or null (where valid) from leaving the field untouched.
- Show the selected count and intended changes before explicit Save; Cancel performs no write. Specific bulk actions such as enable/disable may accompany bulk edit where meaningful. A second generic confirmation dialog is not required by this default.

<a id="source-architecture-frontend-tables-md--reliable-operations-and-feedback"></a>
#### Reliable operations and feedback

- Validate before saving, prevent duplicate submissions, and retain the backend's authorization and concurrency protections. Do not silently overwrite concurrent edits or automatically retry stale writes.
- Distinguish complete success, partial success and failure. Identify successful changes and individual failures without claiming atomicity or rollback that the backend does not provide.
- Refresh affected records after successful writes and obtain current versions before an explicit retry. Preserve useful failure feedback rather than hiding it behind an automatic reload.
- On lost authority or account/context changes, stop subsequent writes and clear stale selection and account-scoped data/feedback. Already accepted writes may finish; do not claim they were cancelled or rolled back without evidence.
- Prevent older requests from repopulating the table after a newer load, navigation or account/context change. Use the existing application's request and state patterns rather than requiring a new state library or bulk API.

<a id="source-architecture-frontend-tables-md--presentation-and-access"></a>
#### Presentation and access

- Prefer readable record names, with stable technical identifiers inspectable and available as fallbacks. Display labels do not replace identifiers used for authorization or API addressing.
- Use short, contextual column and action labels. Repeated actions such as View need an accessible name identifying the relevant record; domain-specific labels such as Pools are examples, not universal column names.
- Distinguish loading, a successful empty result, no search matches, failure, denied access and inability to verify access. Provide actionable feedback and appropriate retry where possible.
- Follow the project's signed-out and access-denied experience. Hide unavailable navigation/actions based on trusted capabilities where applicable; the backend must still authorize every operation. An empty anonymous workspace is not a universal default.
- Keep tables and dialogs usable on narrow screens and with the keyboard. Preserve visible focus, meaningful accessible names and announced loading/errors; use scrolling or an appropriate responsive presentation without making controls unreachable.

<a id="source-architecture-frontend-tables-md--verification"></a>
#### Verification

When implementing these behaviors, verify the relevant scenarios: sorting beyond one page with equal values; page reset after search/size changes; pointer and keyboard row activation; nested-control isolation; selection scope and clearing; mixed-value bulk edits and Cancel; partial failures and concurrent updates; stale responses after context changes; and narrow-screen access with visible focus. Match checks to the changed behavior and distinguish local evidence from deployed acceptance.

<a id="source-architecture-fullstack-md"></a>
## architecture/fullstack.md

Source: `architecture/fullstack.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `4a443f69476ca2831ad77b80bd2055ecfc0130b301fd753bad7c3df6e235eacd`.
Applies because: This application has its own SWA frontend, linked UI API, Worker and Bicep provisioning.

<a id="source-architecture-fullstack-md--fullstack-application-profile"></a>
### Fullstack application profile

<a id="source-architecture-fullstack-md--scope"></a>
#### Scope

- Use this Azure Static Web Apps (SWA) profile as the default for new fullstack web applications when explicit project requirements do not specify otherwise.
- A fullstack web application is a browser UI plus a server-side API owned by the same project, whether or not the request uses the word fullstack. A browser application that only calls external APIs does not use the complete profile.
- Respect established implementations and explicit project choices; do not automatically migrate existing applications to this profile.
- Explicit project requirements and pinned project standards snapshots take precedence over these rules. The technology modules that the profile references state the same rules; they do not hold separate conflicting defaults.
- This handbook defines instructions, not a deployable application scaffold.

<a id="source-architecture-fullstack-md--components-and-caller-boundaries"></a>
#### Components and caller boundaries

The frontend and UI API are independently deployed components. Add a third, independently deployed Integration API only when direct external callers require it.

```text
Browser --> SWA frontend --> /api proxy --> UI Function App

External clients --> Integration Function App (when needed)
```

- SWA hosts the frontend. Browser calls go through SWA to its linked UI API.
- The UI API serves only the SWA browser boundary; do not expose it as a general-purpose direct API.
- The Integration API serves automation, scripts, command-line clients, workloads, GitHub Actions, external applications, integrations and webhooks that must call an API directly. It must not depend on a SWA browser session.
- Choose endpoint placement by caller and trust boundary, not merely business functionality. If direct access versus SWA-only access is unclear, ask before adding the endpoint.
- Do not combine the two APIs, move endpoints between them or open the UI API merely for code reuse or an integration.

<a id="source-architecture-fullstack-md--repository-layout"></a>
#### Repository layout

Use this layout unless explicit project requirements specify otherwise:

```text
/
  AGENTS.md
  README.md
  frontend/
    public/
      staticwebapp.config.json
    src/
      components/
      views/
      router/
      services/
      types/
  api-ui/
    host.json
    src/
      functions/
      services/
      models/
      auth/
  api-integration/             (only when needed)
    host.json
    src/
      functions/
      services/
      models/
      auth/
  infra/
    main.bicep
    modules/
      static-web-app.bicep
      ui-function-app.bicep
      integration-function-app.bicep  (only when needed)
    scripts/
      entra.ps1               (only if Entra registrations are needed)
      deploy.ps1              (Bicep operator entrypoint)
      publish.ps1             (devcontainer code publication)
      configure-github-environment.ps1  (GitHub environment variables via gh)
    instances/
      <instance>/             (non-sensitive handoff/configuration only)
  openspec/
  .development-history/
```

Standalone direct-call Function Apps also use `api-integration/` rather than `backend/functions/`; omit `frontend/` and `api-ui/` when absent. Use `infra/` consistently for new projects. Existing layouts and pinned project snapshots are not renamed automatically. Entra setup and Bicep deployment remain separate operator scripts, with the two-phase handoff defined in [Azure architecture](#source-architecture-azure-md--operator-managed-entra-registrations-outside-bicep).

The exact Python or PowerShell layout inside each Function App follows its runtime conventions. Do not force a `src/functions` layout where the runtime requires another structure. The frontend application root is `frontend`, with source inside `frontend/src`. The SWA configuration lives in `frontend/public/staticwebapp.config.json`, so the build copies it to the root of the build output.

<a id="source-architecture-fullstack-md--deployment"></a>
#### Deployment

- At successful completion of each operator script (`infra/scripts/entra.ps1`, `infra/scripts/deploy.ps1`, `infra/scripts/publish.ps1`), optionally print **one concise, single-line reminder** of the next relevant script that may still need to run (for example after deploy: `Reminder: publish.ps1 may still be needed`). Tailor it to the actual phase and present components; never claim another step is mandatory when already completed or irrelevant. This is informational only: do not automatically invoke another script, block success, repeat lengthy instructions or print secrets.
- Keep infrastructure deployment (`infra/scripts/deploy.ps1`) separate from local application publication (`infra/scripts/publish.ps1`). The latter is required for new projects with Function and/or SWA code and can select either or both existing components. It uses an existing Azure CLI session, Functions Core Tools (`func`) for Function publication and SWA CLI (`swa deploy`) for frontend publication; it never performs login or changes subscription.

- Follow the Standard Azure Deployment Pattern merge-to-main deployment defaults in [GitHub Actions](#source-technologies-github-actions-md--azure-deployment-defaults): conditional infrastructure, backend, optional Integration API, then frontend, using simple component workflows and platform actions.
- Build the frontend and stop publishing when `staticwebapp.config.json` is missing from the root of the build output.
- A local PowerShell deployment entrypoint is optional. Preserve an existing operator script and its supported switches; do not create a general-purpose script framework solely to orchestrate CI/CD.
- Follow the [Bicep RBAC switch](#source-technologies-bicep-md--rbac-deployment-switch) for project-managed role assignments. Do not automatically replace established deployments or refresh pinned project snapshots.

<a id="source-architecture-fullstack-md--endpoints-and-authorization"></a>
#### Endpoints and authorization

- Create one function per route and HTTP method; share logic through modules within the API boundary.
- Linked UI API functions use `authLevel: anonymous`. Endpoint authorization is in the `staticwebapp.config.json` route, method and `allowedRoles` rules; tenant, ownership and business checks are in the backend.
- Every Integration API path belongs to exactly one access category: Entra bearer token by default, or an explicitly required Function-key or public exception.

<a id="source-architecture-fullstack-md--api-local-reuse"></a>
#### API-local reuse

- Keep reusable services, models and shared helpers within each API boundary.
- Do not introduce a shared backend library between the UI API and Integration API by default. Small duplication is preferable to accidental coupling of trust boundaries.
- Discuss the architectural impact before introducing a cross-API library for substantial shared domain logic.
- Authentication and authorization code must remain specific to each boundary, including when domain code is shared.

<a id="source-architecture-fullstack-md--external-api-efficiency-and-caching"></a>
#### External API efficiency and caching

- Treat external API calls as potentially expensive, slow and rate-limited. Actively check for unnecessary calls when implementing or modifying functionality.
- Before adding a call, check whether the data is already in the request or verified principal, was fetched elsewhere, can be retrieved in bulk or can safely be reused.
- Fetch once and reuse results instead of repeating Microsoft Graph, Azure Resource Manager or other external calls inside loops. Prefer bulk/list operations where available.
- Cache suitable slowly changing reference data such as tenant metadata, configuration or stable Entra information with lifetimes reflecting the source's rate of change.
- Cache identity, role mappings and authorization data only when security requirements permit it and the acceptable revocation window is documented. Do not silently keep revoked permissions effective beyond that window.
- Ask before caching identity or authorization information when its safety or acceptable lifetime is materially unclear.
- Avoid polling when an event-driven or cached approach is suitable.

<a id="source-architecture-azure-md"></a>
## architecture/azure.md

Source: `architecture/azure.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `27531e99ee94bcada981a4e145df366aa428c54e2580dcba34e3415b1565a664`.
Applies because: The host link, managed identities, Bicep topology and separate tenant administrator steps are architectural decisions.

<a id="source-architecture-azure-md--azure-architecture"></a>
### Azure architecture

- Use infrastructure as code for repeatable resources and configuration.
- Prefer resource IDs and outputs over reconstructing Azure identifiers as strings.
- Make tenant, subscription, region, resource group, naming, and tags explicit inputs.
- Use Managed Identity and Azure RBAC with the narrowest suitable built-in role. Do not define, deploy or assign custom Azure roles in any project, including as a least-privilege workaround.
- Design for idempotent deployment and safe reruns.
- Keep diagnostic settings, alerts, retention, and operational ownership part of the design.
- Consider regional availability and service-plan constraints before selecting SKUs or features.
- Record material cost, availability, and security trade-offs.

<a id="source-architecture-azure-md--azure-lighthouse-constraints"></a>
#### Azure Lighthouse constraints

These constraints apply only to deployments into customer subscriptions that are delegated through Azure Lighthouse. Deployments into the managing organization's own subscriptions follow the general RBAC rules above: Managed Identity and the narrowest suitable built-in role.

- Use built-in Azure roles for delegated access and customer deployments.
- Do not introduce custom role definitions for Azure Lighthouse delegations or deployments into delegated customer scopes.
- Select the narrowest suitable built-in role.
- When no sufficiently narrow built-in role exists, document the additional permissions and the operational reason for accepting them.
- As an operational constraint for this environment, role assignments created by delegated deployments may target only managed identities.
- Do not assume that a role assignment possible inside the managing tenant is also possible in a delegated customer subscription.
- Treat a correctly configured Lighthouse delegation, including the limited User Access Administrator authorization and required delegatedRoleDefinitionIds, as a provided prerequisite. Do not onboard, repair, revalidate or activate that delegation as an extra deployment phase unless explicitly requested.
- Design role assignments for the provided delegation: supported built-in roles only, targeting managed identities in the customer tenant. Do not require Owner or full unrestricted UAA, and do not add role-definition deployment or automatic permission escalation.

<a id="source-architecture-azure-md--operator-managed-entra-registrations-outside-bicep"></a>
#### Operator-managed Entra registrations outside Bicep

When application registrations or service principals cannot be provisioned through Bicep, provide a **separate, versioned, human-readable PowerShell Entra script** under `infra/scripts/`. Do not mix Microsoft Graph operations into the Bicep deployment script. Experienced Azure/Entra operators run this setup when installing or deliberately changing the integration, not on routine GitHub deployments.

- Support two explicit, idempotent phases in the Entra script: `PreDeploy` creates or reuses the required application-registration and service-principal placeholders and emits non-sensitive IDs; `PostDeploy` consumes Bicep outputs to configure final callback/redirect URLs and other deployment-dependent registration settings.
- The script MUST NOT sign in or call `Connect-MgGraph`. Before making changes, inspect the existing `Get-MgContext` and fail clearly if no context exists or its tenant differs from the explicit target tenant. Do not require `AuthType = 'Delegated'` or reject `UserProvidedAccessToken`: an externally supplied token may represent a delegated user or an application identity. Reuse the existing Graph context; do not obtain a different token merely to validate it.
- Allow delegated or app-only authentication when the required Microsoft Graph operations support it. Require a particular authentication type only for a documented, operation-specific reason. Avoid blanket delegated-scope checks, JWT decoding, and bespoke token-validation logic. Let Microsoft Graph enforce effective permissions and report authorization failures clearly. Where practical, report the operation's required permissions or directory roles without attempting automatic elevation.
- Respect Microsoft Graph dependency ordering for application registrations. For example, when an API exposes a new `api.oauth2PermissionScopes` scope and preauthorizes a client through `api.preAuthorizedApplications`, persist the scope first, read back the API application's saved scopes and confirm the referenced scope ID exists, and only then update preauthorization in a separate request. Do not rely on Graph resolving a newly defined scope and its preauthorization within the same PATCH. If the required scope is still missing, stop with an actionable error identifying the missing scope instead of submitting an invalid preauthorization request. Keep reruns idempotent and preserve unrelated existing configuration.
- Prefer managed identities and federation over client secrets whenever supported. Azure deployment UAMIs and their GitHub federation remain Bicep-managed, not created by the Entra script.
- Use `infra/instances/<instance>/` for **non-sensitive, Git-tracked** handoff artifacts: PreDeploy registration IDs feed Bicep; Bicep output IDs and URLs feed PostDeploy. Define and document stable per-instance handoff filenames and schemas containing only the necessary non-secret values (for example, instance, tenant ID, registration IDs and deployment URLs). Commit these handoff files to the repository so later GitHub Actions runs can reuse them. Do not create `.gitignore` rules, including directory-wide rules, that exclude these handoff files. Never write credentials, client secrets, API keys, access/refresh tokens, certificates/private keys or other sensitive values to these files, parameter files, generated artifacts, or console output. If a required value is sensitive, handle it through the established secret input mechanism instead of adding it to a handoff.
- For deployments that depend on an Entra PreDeploy registration, `infra/scripts/deploy.ps1` MUST consume that instance's committed handoff and pass the required registration IDs into Bicep rather than merely keeping the file available. Check for a missing/malformed handoff, instance or tenant mismatch, and missing required IDs before starting deployment; fail with an actionable message instead of silently using empty values, placeholders, duplicate hardcoded IDs or a different instance's configuration. GitHub Actions MUST use the same tracked handoff, without rerunning Entra registration creation in CI or maintaining a separate copy of IDs. Projects without external Entra registrations need no such handoff.
- If an unavoidable secret is required, read it from a specifically named environment variable and show only that variable's **name**, never its value, including errors, verbose/debug logs and CI logs. Never create, rotate, overwrite or print a secret implicitly during a routine rerun. Environment variables are input channels, not durable secret storage.
- Keep scripts linear, readable and explicitly commented step by step for experienced operators. Prefer straightforward Microsoft Graph cmdlets and Azure CLI/PowerShell calls to generic frameworks. Syntax/parser checks and PSScriptAnalyzer suffice for these operator scripts; do not require a bespoke Pester suite unless substantial behavior later warrants it.
- Keep both phases outside ordinary GitHub Actions publication. An operator performs initial setup and any deliberate Entra configuration change; the GitHub workflow deploys using the already provisioned identities and registrations.

<a id="source-architecture-azure-md--resource-naming"></a>
#### Resource naming

<a id="source-architecture-azure-md--default-pattern"></a>
##### Default pattern

```text
<prefix>-<name>-<environment>-[<region>-][<instance>-][<token>-]<abbreviation>
```

- prefix: customer identification.
- name: name of the project.
- environment: always present, for example `dev`, `tst`, `acc` or `prd`.
- region: a short region code such as `weu`, only for deployments that span multiple regions.
- instance: a two-digit number such as `01`, only when several resources of the same type exist in one environment.
- token: only for resources that require globally unique names.
- abbreviation: see the [Azure resource abbreviations](#source-architecture-abbreviations-md) table.

Examples for prefix `ctso`, project `portal` and the Function App abbreviation `func`:

- single region, one instance: `ctso-portal-dev-func`
- multi-region production: `ctso-portal-prd-weu-func`
- two Function Apps in one environment: `ctso-portal-tst-01-func` and `ctso-portal-tst-02-func`

<a id="source-architecture-azure-md--project-naming-data"></a>
##### Project naming data

- Record the prefix, the project name and the environments in a naming section of the project's root `AGENTS.md`. When a value is missing, ask and record it there.
- The abbreviations table is the default. A documented project naming convention, such as an abbreviation listed in that naming section, takes precedence over it.

<a id="source-architecture-azure-md--exceptions"></a>
##### Exceptions

- When an Azure resource provider prohibits hyphens or imposes other constraints, use the closest deterministic variant and document it in the project's naming section, starting by stripping the abbreviation.
- When the user specifies something else, follow the user's choice.

Reference: [Cloud Adoption Framework resource abbreviations](https://learn.microsoft.com/en-us/azure/cloud-adoption-framework/ready/azure-best-practices/resource-abbreviations)

<a id="source-architecture-abbreviations-md"></a>
## architecture/abbreviations.md

Source: `architecture/abbreviations.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `c7a827668d05ccc6f1c40991d0703a7c8962971eeb4f6330e1a480de324c6e12`.
Applies because: Resource modules derive names for Azure hosting, identity, storage and monitoring.

<a id="source-architecture-abbreviations-md--azure-resource-abbreviations"></a>
### Azure resource abbreviations

Source: [Microsoft Learn — Abbreviation recommendations for Azure resources](https://learn.microsoft.com/en-us/azure/cloud-adoption-framework/ready/azure-best-practices/resource-abbreviations)
Checked: 2026-09-23

These are Microsoft's suggested abbreviations and the default for the resource naming pattern in `architecture/azure.md`. A documented project naming convention takes precedence over this table. Check the resource provider's naming constraints before applying a naming pattern.

<a id="source-architecture-abbreviations-md--ai--machine-learning"></a>
#### AI + machine learning

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| AI Search | `Microsoft.Search/searchServices` | `srch` |
| Foundry Tools (multi-service account) | `Microsoft.CognitiveServices/accounts` (kind: `CognitiveServices`) | `ais` |
| Foundry account | `Microsoft.CognitiveServices/accounts` (kind: `AIServices`) | `aif` |
| Foundry account project | `Microsoft.CognitiveServices/accounts/projects` | `proj` |
| Foundry hub | `Microsoft.MachineLearningServices/workspaces` (kind: `Hub`) | `hub` |
| Foundry hub project | `Microsoft.MachineLearningServices/workspaces` (kind: `Project`) | `proj` |
| Azure AI Video Indexer | `Microsoft.VideoIndexer/accounts` | `avi` |
| Azure Machine Learning workspace | `Microsoft.MachineLearningServices/workspaces` | `mlw` |
| Azure OpenAI Service | `Microsoft.CognitiveServices/accounts` (kind: `OpenAI`) | `oai` |
| Bot service | `Microsoft.BotService/botServices` (kind: `azurebot`) | `bot` |
| Computer vision | `Microsoft.CognitiveServices/accounts` (kind: `ComputerVision`) | `cv` |
| Content moderator | `Microsoft.CognitiveServices/accounts` (kind: `ContentModerator`) | `cm` |
| Content safety | `Microsoft.CognitiveServices/accounts` (kind: `ContentSafety`) | `cs` |
| Custom vision (prediction) | `Microsoft.CognitiveServices/accounts` (kind: `CustomVision.Prediction`) | `cstv` |
| Custom vision (training) | `Microsoft.CognitiveServices/accounts` (kind: `CustomVision.Training`) | `cstvt` |
| Document intelligence | `Microsoft.CognitiveServices/accounts` (kind: `FormRecognizer`) | `di` |
| Face API | `Microsoft.CognitiveServices/accounts` (kind: `Face`) | `face` |
| Health Insights | `Microsoft.CognitiveServices/accounts` (kind: `HealthInsights`) | `hi` |
| Immersive reader | `Microsoft.CognitiveServices/accounts` (kind: `ImmersiveReader`) | `ir` |
| Language service | `Microsoft.CognitiveServices/accounts` (kind: `TextAnalytics`) | `lang` |
| Speech service | `Microsoft.CognitiveServices/accounts` (kind: `SpeechServices`) | `spch` |
| Translator | `Microsoft.CognitiveServices/accounts` (kind: `TextTranslation`) | `trsl` |
<a id="source-architecture-abbreviations-md--analytics-and-iot"></a>
#### Analytics and IoT

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Analysis Services server | `Microsoft.AnalysisServices/servers` | `as` |
| Azure Databricks Access Connector | `Microsoft.Databricks/workspaces/accessConnectors` | `dbac` |
| Azure Databricks workspace | `Microsoft.Databricks/workspaces` | `dbw` |
| Azure Data Explorer cluster | `Microsoft.Kusto/clusters` | `dec` |
| Azure Data Explorer cluster database | `Microsoft.Kusto/clusters/databases` | `dedb` |
| Azure Data Factory | `Microsoft.DataFactory/factories` | `adf` |
| Azure Digital Twin instance | `Microsoft.DigitalTwins/digitalTwinsInstances` | `dt` |
| Azure Stream Analytics | `Microsoft.StreamAnalytics/cluster` | `asa` |
| Azure Synapse Analytics private link hub | `Microsoft.Synapse/privateLinkHubs` | `synplh` |
| Azure Synapse Analytics SQL Dedicated Pool | `Microsoft.Synapse/workspaces/sqlPools` | `syndp` |
| Azure Synapse Analytics Spark Pool | `Microsoft.Synapse/workspaces/bigDataPools` | `synsp` |
| Azure Synapse Analytics workspaces | `Microsoft.Synapse/workspaces` | `synw` |
| Data Lake Store account | `Microsoft.DataLakeStore/accounts` | `dls` |
| Event Hubs namespace | `Microsoft.EventHub/namespaces` | `evhns` |
| Event hub | `Microsoft.EventHub/namespaces/eventHubs` | `evh` |
| Event Grid domain | `Microsoft.EventGrid/domains` | `evgd` |
| Event Grid namespace | `Microsoft.EventGrid/namespaces` | `evgns` |
| Event Grid subscriptions | `Microsoft.EventGrid/eventSubscriptions` | `evgs` |
| Event Grid topic | `Microsoft.EventGrid/domains/topics` | `evgt` |
| Event Grid system topic | `Microsoft.EventGrid/systemTopics` | `egst` |
| Fabric Capacity | `Microsoft.Fabric/capacities` | `fc` |
| HDInsight - Hadoop cluster | `Microsoft.HDInsight/clusters` | `hadoop` |
| HDInsight - HBase cluster | `Microsoft.HDInsight/clusters` | `hbase` |
| HDInsight - Kafka cluster | `Microsoft.HDInsight/clusters` | `kafka` |
| HDInsight - Spark cluster | `Microsoft.HDInsight/clusters` | `spark` |
| HDInsight - Storm cluster | `Microsoft.HDInsight/clusters` | `storm` |
| HDInsight - ML Services cluster | `Microsoft.HDInsight/clusters` | `mls` |
| IoT hub | `Microsoft.Devices/IotHubs` | `iot` |
| Provisioning services | `Microsoft.Devices/provisioningServices` | `provs` |
| Provisioning services certificate | `Microsoft.Devices/provisioningServices/certificates` | `pcert` |
| Power BI Embedded | `Microsoft.PowerBIDedicated/capacities` | `pbi` |
| Time Series Insights environment | `Microsoft.TimeSeriesInsights/environments` | `tsi` |
<a id="source-architecture-abbreviations-md--compute-and-web"></a>
#### Compute and web

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| App Service environment | `Microsoft.Web/hostingEnvironments` | `ase` |
| App Service plan | `Microsoft.Web/serverFarms` | `asp` |
| Azure Load Testing instance | `Microsoft.LoadTestService/loadTests` | `lt` |
| Availability set | `Microsoft.Compute/availabilitySets` | `avail` |
| Azure Arc enabled server | `Microsoft.HybridCompute/machines` | `arcs` |
| Azure Arc enabled Kubernetes cluster | `Microsoft.Kubernetes/connectedClusters` | `arck` |
| Azure Arc private link scope | `Microsoft.HybridCompute/privateLinkScopes` | `pls` |
| Azure Arc gateway | `Microsoft.HybridCompute/gateways` | `arcgw` |
| Batch accounts | `Microsoft.Batch/batchAccounts` | `ba` |
| Cloud service | `Microsoft.Compute/cloudServices` | `cld` |
| Communication Services | `Microsoft.Communication/communicationServices` | `acs` |
| Disk encryption set | `Microsoft.Compute/diskEncryptionSets` | `des` |
| Function app | `Microsoft.Web/sites` | `func` |
| Gallery | `Microsoft.Compute/galleries` | `gal` |
| Hosting environment | `Microsoft.Web/hostingEnvironments` | `host` |
| Image template | `Microsoft.VirtualMachineImages/imageTemplates` | `it` |
| Managed disk (OS) | `Microsoft.Compute/disks` | `osdisk` |
| Managed disk (data) | `Microsoft.Compute/disks` | `disk` |
| Notification Hubs | `Microsoft.NotificationHubs/namespaces/notificationHubs` | `ntf` |
| Notification Hubs namespace | `Microsoft.NotificationHubs/namespaces` | `ntfns` |
| Proximity placement group | `Microsoft.Compute/proximityPlacementGroups` | `ppg` |
| Restore point collection | `Microsoft.Compute/restorePointCollections` | `rpc` |
| Snapshot | `Microsoft.Compute/snapshots` | `snap` |
| Static web app | `Microsoft.Web/staticSites` | `stapp` |
| Virtual machine | `Microsoft.Compute/virtualMachines` | `vm` |
| Virtual machine scale set | `Microsoft.Compute/virtualMachineScaleSets` | `vmss` |
| Virtual machine maintenance configuration | `Microsoft.Maintenance/maintenanceConfigurations` | `mc` |
| VM storage account | `Microsoft.Storage/storageAccounts` | `stvm` |
| Web app | `Microsoft.Web/sites` | `app` |
<a id="source-architecture-abbreviations-md--containers"></a>
#### Containers

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| AKS cluster | `Microsoft.ContainerService/managedClusters` | `aks` |
| AKS system node pool | `Microsoft.ContainerService/managedClusters/agentPools` (mode: `System`) | `npsystem` |
| AKS user node pool | `Microsoft.ContainerService/managedClusters/agentPools` (mode: `User`) | `np` |
| AKS Fleet manager | `Microsoft.ContainerService/fleets` | `fleet` |
| Container apps | `Microsoft.App/containerApps` | `ca` |
| Container apps environment | `Microsoft.App/managedEnvironments` | `cae` |
| Container apps job | `Microsoft.App/jobs` | `caj` |
| Container registry | `Microsoft.ContainerRegistry/registries` | `cr` |
| Container instance | `Microsoft.ContainerInstance/containerGroups` | `ci` |
| Service Fabric cluster | `Microsoft.ServiceFabric/clusters` | `sf` |
| Service Fabric managed cluster | `Microsoft.ServiceFabric/managedClusters` | `sfmc` |
<a id="source-architecture-abbreviations-md--databases"></a>
#### Databases

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Cosmos DB database | `Microsoft.DocumentDB/databaseAccounts/sqlDatabases` | `cosmos` |
| Azure Cosmos DB for Apache Cassandra account | `Microsoft.DocumentDB/databaseAccounts` | `coscas` |
| Azure Cosmos DB for MongoDB account | `Microsoft.DocumentDB/databaseAccounts` | `cosmon` |
| Azure Cosmos DB for NoSQL account | `Microsoft.DocumentDb/databaseAccounts` | `cosno` |
| Azure Cosmos DB for Table account | `Microsoft.DocumentDb/databaseAccounts` | `costab` |
| Azure Cosmos DB for Apache Gremlin account | `Microsoft.DocumentDb/databaseAccounts` | `cosgrm` |
| Azure Cosmos DB PostgreSQL cluster | `Microsoft.DBforPostgreSQL/serverGroupsv2` | `cospos` |
| Azure Managed Redis | `Microsoft.Cache/RedisEnterprise` | `amr` |
| Azure SQL Database server | `Microsoft.Sql/servers` | `sql` |
| Azure SQL database | `Microsoft.Sql/servers/databases` | `sqldb` |
| Azure SQL Elastic Job agent | `Microsoft.Sql/servers/jobAgents` | `sqlja` |
| Azure SQL Elastic Pool | `Microsoft.Sql/servers/elasticpool` | `sqlep` |
| MySQL database | `Microsoft.DBforMySQL/servers` | `mysql` |
| PostgreSQL flexible server | `Microsoft.DBforPostgreSQL/flexibleServers` | `pgsql` |
| SQL Managed Instance | `Microsoft.Sql/managedInstances` | `sqlmi` |
<a id="source-architecture-abbreviations-md--developer-tools"></a>
#### Developer tools

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| App Configuration store | `Microsoft.AppConfiguration/configurationStores` | `appcs` |
| Maps account | `Microsoft.Maps/accounts` | `map` |
| SignalR | `Microsoft.SignalRService/SignalR` | `sigr` |
| WebPubSub | `Microsoft.SignalRService/webPubSub` | `wps` |
<a id="source-architecture-abbreviations-md--devops"></a>
#### DevOps

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Managed Grafana | `Microsoft.Dashboard/grafana` | `amg` |
| Managed DevOps Pools | `Microsoft.DevOpsInfrastructure/pools` | `mdp` |
<a id="source-architecture-abbreviations-md--integration"></a>
#### Integration

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| API management service instance | `Microsoft.ApiManagement/service` | `apim` |
| Integration account | `Microsoft.Logic/integrationAccounts` | `ia` |
| Logic app | `Microsoft.Logic/workflows` | `logic` |
| Service Bus namespace | `Microsoft.ServiceBus/namespaces` | `sbns` |
| Service Bus queue | `Microsoft.ServiceBus/namespaces/queues` | `sbq` |
| Service Bus topic | `Microsoft.ServiceBus/namespaces/topics` | `sbt` |
| Service Bus topic subscription | `Microsoft.ServiceBus/namespaces/topics/subscriptions` | `sbts` |
<a id="source-architecture-abbreviations-md--management-and-governance"></a>
#### Management and governance

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Automation account | `Microsoft.Automation/automationAccounts` | `aa` |
| Azure Policy definition | `Microsoft.Authorization/policyDefinitions` | &lt;descriptive&gt; |
| Application Insights | `Microsoft.Insights/components` | `appi` |
| Azure Monitor action group | `Microsoft.Insights/actionGroups` | `ag` |
| Azure Monitor data collection rule | `Microsoft.Insights/dataCollectionRules` | `dcr` |
| Azure Monitor alert processing rule | `Microsoft.AlertsManagement/actionRules` | `apr` |
| Data collection endpoint | `Microsoft.Insights/dataCollectionEndpoints` | `dce` |
| Deployment scripts | `Microsoft.Resources/deploymentScripts` | `script` |
| Log Analytics workspace | `Microsoft.OperationalInsights/workspaces` | `log` |
| Log Analytics query packs | `Microsoft.OperationalInsights/querypacks` | `pack` |
| Management group | `Microsoft.Management/managementGroups` | `mg` |
| Microsoft Purview instance | `Microsoft.Purview/accounts` | `pview` |
| Resource group | `Microsoft.Resources/resourceGroups` | `rg` |
| Template specs name | `Microsoft.Resources/templateSpecs` | `ts` |
<a id="source-architecture-abbreviations-md--migration"></a>
#### Migration

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Migrate project | `Microsoft.Migrate/assessmentProjects` | `migr` |
| Database Migration Service instance | `Microsoft.DataMigration/services` | `dms` |
| Recovery Services vault | `Microsoft.RecoveryServices/vaults` | `rsv` |
<a id="source-architecture-abbreviations-md--networking"></a>
#### Networking

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Application gateway | `Microsoft.Network/applicationGateways` | `agw` |
| Application security group (ASG) | `Microsoft.Network/applicationSecurityGroups` | `asg` |
| Azure Enclave community | `Microsoft.Mission/communities` | `cmt` |
| Azure Enclave community endpoint | `Microsoft.Mission/communities/communityEndpoints` | `ce` |
| Azure Enclave dedicated hub | `Microsoft.Mission/communities/dedicatedHubs` | `dh` |
| Azure Enclave transit hubs | `Microsoft.Mission/communities/transitHubs` | `th` |
| Azure Enclave enclave | `Microsoft.Mission/virtualEnclaves` | `ve` |
| Azure Enclave enclave endpoints | `Microsoft.Mission/virtualEnclaves/enclaveEndpoints` | `ee` |
| Azure Enclave enclave connections | `Microsoft.Mission/enclaveConnections` | `ec` |
| Azure Enclave workloads | `Microsoft.Mission/virtualEnclaves/workloads` | `wl` |
| CDN profile | `Microsoft.Cdn/profiles` | `cdnp` |
| CDN endpoint | `Microsoft.Cdn/profiles/endpoints` | `cdne` |
| Connections | `Microsoft.Network/connections` | `con` |
| DNS | `Microsoft.Network/dnsZones` | &lt;DNS domain name&gt; |
| DNS forwarding ruleset | `Microsoft.Network/dnsForwardingRulesets` | `dnsfrs` |
| DNS private resolver | `Microsoft.Network/dnsResolvers` | `dnspr` |
| DNS private resolver inbound endpoint | `Microsoft.Network/dnsResolvers/inboundEndpoints` | `in` |
| DNS private resolver outbound endpoint | `Microsoft.Network/dnsResolvers/outboundEndpoints` | `out` |
| DNS zone | `Microsoft.Network/privateDnsZones` | &lt;DNS domain name&gt; |
| Firewall | `Microsoft.Network/azureFirewalls` | `afw` |
| Firewall policy | `Microsoft.Network/firewallPolicies` | `afwp` |
| ExpressRoute circuit | `Microsoft.Network/expressRouteCircuits` | `erc` |
| ExpressRoute direct | `Microsoft.Network/expressRoutePorts` | `erd` |
| ExpressRoute gateway | `Microsoft.Network/virtualNetworkGateways` | `ergw` |
| Front Door (Standard/Premium) profile | `Microsoft.Cdn/profiles` | `afd` |
| Front Door (Standard/Premium) endpoint | `Microsoft.Cdn/profiles/afdEndpoints` | `fde` |
| Front Door firewall policy | `Microsoft.Network/frontdoorWebApplicationFirewallPolicies` | `fdfp` |
| Front Door (classic) | `Microsoft.Network/frontDoors` | `afd` |
| IP group | `Microsoft.Network/ipGroups` | `ipg` |
| Load balancer (internal) | `Microsoft.Network/loadBalancers` | `lbi` |
| Load balancer (external) | `Microsoft.Network/loadBalancers` | `lbe` |
| Load balancer rule | `Microsoft.Network/loadBalancers/inboundNatRules` | `rule` |
| Local network gateway | `Microsoft.Network/localNetworkGateways` | `lgw` |
| NAT gateway | `Microsoft.Network/natGateways` | `ng` |
| Network interface (NIC) | `Microsoft.Network/networkInterfaces` | `nic` |
| Network security perimeter | `Microsoft.Network/networkSecurityPerimeters` | `nsp` |
| Network security group (NSG) | `Microsoft.Network/networkSecurityGroups` | `nsg` |
| Network security group (NSG) security rules | `Microsoft.Network/networkSecurityGroups/securityRules` | `nsgsr` |
| Network Watcher | `Microsoft.Network/networkWatchers` | `nw` |
| Private Link | `Microsoft.Network/privateLinkServices` | `pl` |
| Private endpoint | `Microsoft.Network/privateEndpoints` | `pep` |
| Public IP address | `Microsoft.Network/publicIPAddresses` | `pip` |
| Public IP address prefix | `Microsoft.Network/publicIPPrefixes` | `ippre` |
| Route filter | `Microsoft.Network/routeFilters` | `rf` |
| Route server | `Microsoft.Network/virtualHubs` | `rtserv` |
| Route table | `Microsoft.Network/routeTables` | `rt` |
| Service endpoint policy | `Microsoft.Network/serviceEndPointPolicies` | `se` |
| Traffic Manager profile | `Microsoft.Network/trafficManagerProfiles` | `traf` |
| User defined route (UDR) | `Microsoft.Network/routeTables/routes` | `udr` |
| Virtual network | `Microsoft.Network/virtualNetworks` | `vnet` |
| Virtual network gateway | `Microsoft.Network/virtualNetworkGateways` | `vgw` |
| Virtual network manager | `Microsoft.Network/networkManagers` | `vnm` |
| Virtual network peering | `Microsoft.Network/virtualNetworks/virtualNetworkPeerings` | `peer` |
| Virtual network subnet | `Microsoft.Network/virtualNetworks/subnets` | `snet` |
| Virtual WAN | `Microsoft.Network/virtualWans` | `vwan` |
| Virtual WAN Hub | `Microsoft.Network/virtualHubs` | `vhub` |
<a id="source-architecture-abbreviations-md--security"></a>
#### Security

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Bastion | `Microsoft.Network/bastionHosts` | `bas` |
| Key vault | `Microsoft.KeyVault/vaults` | `kv` |
| Key Vault Managed HSM | `Microsoft.KeyVault/managedHSMs` | `kvmhsm` |
| Managed identity | `Microsoft.ManagedIdentity/userAssignedIdentities` | `id` |
| SSH key | `Microsoft.Compute/sshPublicKeys` | `sshkey` |
| VPN Gateway | `Microsoft.Network/vpnGateways` | `vpng` |
| VPN connection | `Microsoft.Network/vpnGateways/vpnConnections` | `vcn` |
| VPN site | `Microsoft.Network/vpnGateways/vpnSites` | `vst` |
| Web Application Firewall (WAF) policy | `Microsoft.Network/firewallPolicies` | `waf` |
| Web Application Firewall (WAF) policy rule group | `Microsoft.Network/firewallPolicies/ruleGroups` | `wafrg` |
<a id="source-architecture-abbreviations-md--storage"></a>
#### Storage

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Azure Backup Resource Guard | `Microsoft.DataProtection/resourceGuards` | `rgd` |
| Backup Vault name | `Microsoft.DataProtection/backupVaults` | `bvault` |
| Backup Vault policy | `Microsoft.DataProtection/backupVaults/backupPolicies` | `bkpol` |
| File share | `Microsoft.Storage/storageAccounts/fileServices/shares` | `share` |
| Storage account | `Microsoft.Storage/storageAccounts` | `st` |
| Storage Sync Service name | `Microsoft.StorageSync/storageSyncServices` | `sss` |
<a id="source-architecture-abbreviations-md--virtual-desktop-infrastructure"></a>
#### Virtual desktop infrastructure

| Resource | Resource provider namespace | Abbreviation |
| --- | --- | --- |
| Virtual desktop host pool | `Microsoft.DesktopVirtualization/hostPools` | `vdpool` |
| Virtual desktop application group | `Microsoft.DesktopVirtualization/applicationGroups` | `vdag` |
| Virtual desktop workspace | `Microsoft.DesktopVirtualization/workspaces` | `vdws` |
| Virtual desktop scaling plan | `Microsoft.DesktopVirtualization/scalingPlans` | `vdscaling` |

<a id="source-architecture-authentication-md"></a>
## architecture/authentication.md

Source: `architecture/authentication.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `01984af8d61ec6ca1bb03cbc23fba393dc73da623ec75fd3685c0ab748927b7d`.
Applies because: SWA authentication, operator ownership, delegated sessions, workload federation and private secrets have different trust boundaries.

<a id="source-architecture-authentication-md--authentication-and-authorization"></a>
### Authentication and authorization

- Use standards-based authentication through the platform identity provider; do not build a password store.
- Distinguish authentication, application authorization, and Azure resource authorization.
- Ensure issuer, audience, signature, lifetime and required claims are validated at each trusted token boundary by its authoritative platform mechanism or, when explicitly required, application authentication.
- Enforce authorization server-side; client-side role checks are navigation and usability aids only.
- Prefer delegated access for user actions and application access only for unattended workloads.
- Request the smallest scopes and roles required.
- Use phishing-resistant authentication for privileged access where the identity platform supports it.
- Never use an access token intended for one resource with another resource.

<a id="source-architecture-authentication-md--platform-first-security"></a>
#### Platform-first security

- Prefer platform authentication and authorization, then declarative configuration, then application authorization where necessary. Custom application authentication implementations are a last resort. Platform-supported custom identity-provider configuration, including SWA custom authentication, remains platform authentication.
- Do not duplicate platform authentication or implement custom JWT validation when SWA or EasyAuth already provides the required boundary, unless explicitly required.
- Authentication does not imply authorization. Identify the caller, how and at which boundary they were authenticated, the authoritative role/permission source and whether the operation is allowed.
- Enforce business permissions such as tenant isolation and record ownership in the backend when declarative endpoint checks cannot express them. Never rely on client-side visibility.

<a id="source-architecture-authentication-md--fullstack-role-authority"></a>
#### Fullstack role authority

- Distinguish Entra application roles, SWA roles and application/business authorization. Document the mapping rather than treating them as interchangeable.
- Application roles normally originate from the Entra application. Do not invent roles in application code; use the project's defined role model.
- Ask before implementing authorization when single-tenant versus multitenant operation, trusted role source or role mapping is materially unspecified.
- In multitenant applications, an administrator in an external/customer tenant must not gain privileged application access merely by assigning roles in their own tenant.
- Keep the authoritative mapping to trusted SWA roles under this application's control. Do not automatically trust external tenant assignments of `administrator`, `admin`, `owner` or equivalent privileges.
- Where the project specifies function-based role resolution (for example a getRoles function), configure SWA's `auth.rolesSource`. This requires custom authentication; when enabled, invitation-based role assignments are ignored. Do not invent a `getRoles` configuration property.

<a id="source-architecture-authentication-md--integration-api-authentication"></a>
#### Integration API authentication

- The fullstack Integration API defaults to Microsoft Entra bearer-token authentication through App Service/Functions EasyAuth unless explicitly specified otherwise. It has its own authentication boundary, independent of browser sessions.
- By default, create a separate Entra App Registration for the Integration API, because it has its own authentication boundary and external callers.
- Share the SWA registration with the Integration API only when the project specifies sharing, custom SWA authentication provides an application-owned registration, and the documented token audiences, permissions and trust model support it.
- Preconfigured SWA authentication does not provide an application-owned registration to reuse. Do not infer one or silently switch providers to make registration sharing possible; clarify the registration model when needed.
- Do not assume a SWA-authenticated browser possesses a token for the Integration API or add frontend token acquisition merely to reach it.
- Follow [Functions endpoint access categories](#source-technologies-azure-functions-md) for explicit Function-key/public exceptions and `excludedPaths`/`authLevel` alignment.

<a id="source-architecture-authentication-md--secrets"></a>
#### Secrets

- Never expose client secrets, Function keys, API keys, connection strings, refresh tokens or service credentials to frontend code, configuration or browser-exposed Vite variables.
- Store backend secrets using secure Azure configuration, preferably Key Vault or application settings referencing Key Vault. Add a Key Vault only when the solution has secrets.
- Follow the [Azure Key Vault secret reference rules](#source-core-secrets-md--azure-key-vault-secret-references) for secret URIs used in configuration, documentation and handoffs.
- Prefer managed identities over secrets where supported and appropriate.

<a id="source-architecture-storage-md"></a>
## architecture/storage.md

Source: `architecture/storage.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `53165628263c9d829aac5bf1a565c05c76acfa3e131e7a36685369ea96aaf6e2`.
Applies because: The copy pipeline, personal views, advisory log and checkpoints depend on durable private state.

<a id="source-architecture-storage-md--storage"></a>
### Storage

- Choose the simplest storage model that supports access patterns, consistency, scale, and retention requirements.
- Define partitioning and keys from actual query patterns; avoid designs that require full scans.
- Treat storage entities and messages as versioned contracts.
- Make write operations idempotent when retries or duplicate delivery are possible.
- Use separate identities and least-privilege data-plane roles for applications.
- Prefer private access and explicit network boundaries where operationally viable.
- Define backup, retention, lifecycle, deletion, and recovery behavior.
- For shared reference data, default consumers to read-only access, treat the shared resources as provisioned by their owner so consumers never create them, and keep application-owned links or state in separate storage.

This document covers storage architecture. When `azure-storage` is selected, follow its technology guidance for safely initializing and using tables and queues.

<a id="source-technologies-azure-functions-md"></a>
## technologies/azure-functions.md

Source: `technologies/azure-functions.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `ada435526eb4bc37f6a61a29f2494dbba455ad75ba6e42403eaf28606aab9c4b`.
Applies because: The linked API, timer triggers and queue consumers run as Python Functions on Flex Consumption.

<a id="source-technologies-azure-functions-md--azure-functions"></a>
### Azure Functions

<a id="source-technologies-azure-functions-md--general"></a>
#### General

- Use Azure Functions Core Tools for local development and verification.
- For Flex Consumption, verify that features and deployment settings are supported by Flex Consumption.
- Declare and package every non-platform dependency. Do not assume modules or packages are preinstalled on the host.
- Keep application settings outside source control. Use Managed Identity for Azure access whenever possible.
- Give each function a narrow responsibility and keep reusable business logic outside trigger handlers.
- Validate trigger input at the boundary and return stable, documented error responses.
- Use structured logging with correlation context; never log secrets or access tokens.
- Make retries and duplicate delivery safe for queue, event, and timer workloads.
- Honor `UseDevelopmentStorage=true` locally when it is configured; do not replace it with a live Azure Storage connection.
- Keep `local.settings.json` out of source control. Always provide a sanitized `local.settings.json-example` with every required setting, using descriptive placeholder values instead of real values.
- Verify locally where possible and validate the deployment artifact or workflow.
- Let Azure provide authentication: standalone direct APIs default to EasyAuth, while browser authentication for a linked SWA UI API is handled by SWA with linked-backend platform protection.
- Create one function per route and HTTP method, and let the Functions host route requests to it. Share logic between functions through modules; do not build a custom router inside a catch-all function.
- For new standalone direct-call Function Apps, use `api-integration/` (the same name as the fullstack Integration API), unless the project specifies otherwise. Fullstack UI APIs use `api-ui/`. Use `infra/` for infrastructure; do not rename existing project layouts automatically. Follow the runtime's required internal layout.
- In Azure Functions host.json, set Host.Results and Host.Aggregator to Information, even when default is Warning, so invocations and execution metrics remain visible in Application Insights.

<a id="source-technologies-azure-functions-md--plan"></a>
#### Plan

- Prefer Flex Consumption for new Function Apps when it supports the selected runtime, deployment, required authentication and any SWA backend linking. Preserve existing project plans.
- Verify current support for the complete combination; do not infer linked-backend compatibility from runtime support alone.
- If the preferred plan cannot meet the requirements, explain the incompatibility and ask before choosing another plan. Do not weaken authentication, bypass SWA or silently select a fallback SKU.
- Flex Consumption does not provide PowerShell managed dependencies; package required modules with application content. Verify current packaging constraints for the selected plan.

<a id="source-technologies-azure-functions-md--security"></a>
#### Security

- Use EasyAuth for direct APIs unless specified otherwise; do not impose a separate direct-caller provider on the linked SWA UI API. Follow [SWA](#source-technologies-azure-static-webapps-md) for that boundary.
- Function runs with a managed identity, this identity will be used to access the storage account
- Add `https://portal.azure.com` to CORS only when required for direct API tooling and compatible with the security model. Do not add it as a blanket UI API requirement or as an authorization mechanism.
- Do not implement custom authentication, such as sign-in flows, token issuance or validation, or MSAL token acquisition, unless explicitly asked; the platform authenticates callers. Do implement the authorization checks the project requires, based on the platform-provided identity (for example `X-MS-CLIENT-PRINCIPAL` or EasyAuth claims).

<a id="source-technologies-azure-functions-md--integration-api-endpoint-categories"></a>
##### Integration API endpoint categories

Before adding an Integration API endpoint, explicitly determine its category from the project requirements and defaults below. Ask if the intended model remains unclear; do not rely on accidental app-level configuration.

| Category | Path convention | EasyAuth | Function `authLevel` |
| --- | --- | --- | --- |
| Entra bearer token (default) | `/api/...` | Authentication required | `anonymous` |
| Function-key integration (explicit requirement) | `/api/integrations/...` | Matching `excludedPaths` | `function` |
| Public endpoint (explicit unauthenticated-access requirement) | `/api/public/...` | Matching `excludedPaths` | `anonymous` |

- Entra endpoints run only after EasyAuth authentication; Function `anonymous` does not make them publicly unauthenticated.
- An EasyAuth `excludedPaths` entry disables EasyAuth on that path. It does not automatically add Function-key protection; align the exclusion with the Function's `authLevel`.
- Require a valid Function key for the key-protected category. Never create a genuinely public endpoint without an explicit public-access requirement.
- Use exact paths or carefully scoped supported exclusion patterns so an exception does not unintentionally expose another endpoint.
- EasyAuth exclusions apply to a whole path regardless of HTTP method, so each path belongs to exactly one category. When an Entra-protected method and a Function-key or public method are needed for the same resource, place them on different paths, for example `/api/orders` and `/api/integrations/orders`. Never exclude a path that also serves an Entra-protected method.
- These categories apply to the Integration API, not to opening the linked UI API for external callers.

<a id="source-technologies-azure-functions-md--linked-ui-api"></a>
##### Linked UI API

- Set `authLevel` to `anonymous` for every function in the UI Function App that is linked as the SWA backend. The linked-backend platform protection admits only SWA callers; a `function` level would require a key that SWA does not send.
- Endpoint authorization for the UI API lives in the `staticwebapp.config.json` route, HTTP method and `allowedRoles` rules. Enforce tenant, ownership and other business checks in the function, based on the platform-provided `X-MS-CLIENT-PRINCIPAL`.

<a id="source-technologies-azure-functions-md--deployment"></a>
#### Deployment

- Follow the merge-to-main workflow and runtime-specific Functions publication defaults in [GitHub Actions](#source-technologies-github-actions-md--azure-deployment-defaults), including for local publication: both Python and PowerShell on Flex publish complete, prepared packages without remote build. For local Python publication, prepare dependencies in a compatible Ubuntu environment as specified there and use `func azure functionapp publish <APP_NAME> --no-build`. Prefer the Azure Functions action over a custom publication script in CI/CD.
- Provide `infra/scripts/publish.ps1` for new projects with Function code, separate from the Bicep `deploy.ps1`. In a devcontainer it uses the existing Azure CLI session and Azure Functions Core Tools (`func azure functionapp publish`) with explicit target app and runtime-appropriate build options. Support publishing Function code alone or together with an existing SWA, without logging in or switching subscription. Keep it linear, commented and syntax/lint validated, without a mandatory Pester suite. Keep one-time Entra setup in a separate, commented `infra/scripts/entra.ps1`, not in routine code publication or the Bicep operator script.

<a id="source-technologies-azure-functions-md--worker-language"></a>
#### Worker language

- The worker language will be specified in the project explicit or implicit if working on an existing project
- Do not change without consult
- Within the fullstack profile, use Python or PowerShell according to explicit project requirements or the existing implementation. Do not introduce another backend language or change the selected language without an explicit requirement.
- If a new Function App's language is unspecified, ask before choosing. Follow runtime-appropriate internal file layouts.

<a id="source-technologies-azure-functions-md--python"></a>
##### Python

- Use the V2 model for azure functions

<a id="source-technologies-azure-functions-md--development"></a>
#### Development

- make sure to do tests with the powershell modules from the Modules directory of the function

<a id="source-technologies-azure-static-webapps-md"></a>
## technologies/azure-static-webapps.md

Source: `technologies/azure-static-webapps.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `b2da93bce6b6890f313903bb86def0f71b51530aeb59bebd9dec543125cade86`.
Applies because: Static Web Apps hosts the operator UI and links the Functions API.

<a id="source-technologies-azure-static-webapps-md--azure-static-web-apps-swa"></a>
### Azure static web apps (SWA)

- Use `frontend` as the application root and `frontend/src` for source, unless project requirements specify otherwise.
- Show Sign in for anonymous visitors. For authenticated Vue applications,
  follow the [standard profile menu](#source-technologies-vue-md--user-profile-menu).

<a id="source-technologies-azure-static-webapps-md--browser-authentication-and-api-access"></a>
#### Browser authentication and API access

- Browser authentication is handled by SWA, using its preconfigured Microsoft Entra ID provider or a custom Microsoft Entra App Registration. Ask which model to use before implementing authentication if the project has not specified it.
- Custom SWA authentication requires the Standard plan. Configuring a custom registration disables preconfigured providers; account for that choice rather than silently mixing models.
- Use the authenticated SWA session. Do not implement custom frontend authentication or introduce MSAL unless explicitly required.
- Do not acquire, parse, store or manage Entra access/refresh tokens in frontend code for normal SWA authentication. Do not store tokens in localStorage, sessionStorage, frontend configuration or browser-exposed Vite variables unless a different documented authentication architecture explicitly requires it.
- Use `/.auth/me` when the frontend needs the current authenticated principal.
- Call browser APIs through relative `/api/...` URLs, such as `fetch("/api/tenants")`. Normal SWA session requests do not add an `Authorization: Bearer` header.
- Do not call the underlying UI Function App directly or add custom CORS workarounds for that purpose. Same-origin SWA proxy calls do not require browser CORS configuration; CORS is not authentication or authorization.

<a id="source-technologies-azure-static-webapps-md--profile-menu-authentication-actions"></a>
#### Profile menu authentication actions

- Use SWA platform endpoints for profile-menu authentication actions.
- For Microsoft Entra work or school accounts, View account links to
  https://myaccount.microsoft.com/. App settings stays inside the application.
- Implement Sign in with a different account as one action that ends the
  SWA app session and immediately starts a new provider sign-in.
  URL-encode the local sign-in URL in `post_logout_redirect_uri`.
- For custom Entra authentication, configure
  `auth.identityProviders.azureActiveDirectory.login.loginParameters`
  with `prompt=select_account`. This applies to every new sign-in.
- Do not assume that calling `/.auth/login/aad` while already authenticated
  forces account selection. An existing SWA session can bypass that step.
- Account switching through logout clears the previous app session.
  Cancelling the subsequent sign-in leaves the application signed out.
- Verify account switching in the deployed application: account picker,
  successful login with another allowed account, updated principal and
  correctly scoped application data. Local SWA simulation is insufficient.
- Do not introduce frontend token handling or MSAL solely to implement
  the profile menu.

<a id="source-technologies-azure-static-webapps-md--linked-ui-api"></a>
#### Linked UI API

- In the fullstack profile, link the separate UI Function App as the SWA backend and keep it exclusively for SWA callers. Do not add direct bearer-token, Function-key or anonymous external access without an explicit requirement; integrations belong in the separate Integration API.
- Bring-your-own Functions linking requires SWA Standard. Keep the Function host's `/api` prefix and leave the API location of the SWA deployment empty for the linked backend, rather than deploying managed SWA functions.
- Set `authLevel` to `anonymous` for the linked UI API functions; SWA does not send a Function key. Endpoint authorization stays in the route rules described under browser authorization, and tenant, ownership and business checks stay in the backend.
- Linked backends are not supported in SWA pull-request environments. Plan testing accordingly rather than assume production linking applies to preview environments.
- Preserve and verify the platform's linked-backend authentication protection against arbitrary direct callers. Public network reachability is not permission for anonymous application access.
- The documented linking model requires a publicly reachable Function App; do not apply unsupported IP restrictions, private-link or service-endpoint restrictions as a substitute for its platform protection. If the project requires incompatible network restrictions, ask before selecting an alternative architecture.
- Do not remove the linked identity provider, add another direct-caller provider or allow unauthenticated direct traffic merely to support an integration. When App Service authentication is configured on the linked App, use authentication provider version 2.
- Verify current runtime, hosting-plan and linking support before deploying; do not assume every Functions plan supports the required combination.

<a id="source-technologies-azure-static-webapps-md--browser-authorization"></a>
#### Browser authorization

- Keep the SWA configuration in `frontend/public/staticwebapp.config.json`, so the build copies it to the root of the build output. SWA ignores a configuration file that is not in the deployed output, and its rules then silently do not apply.
- Use `staticwebapp.config.json` route, HTTP method and `allowedRoles` combinations as the primary browser endpoint authorization layer. For example, allow readers and administrators to GET a resource while reserving write methods for administrators.
- Prefer declarative SWA checks over duplicating equivalent route/method/role checks across handlers.
- Hiding routes, controls, fields or menu items is not authorization. Vue Router guards provide user experience, not security.
- Enforce fine-grained business permissions in the backend when route, method and role rules cannot express them. Follow [authentication and authorization](#source-architecture-authentication-md) for role authority and business checks.

<a id="source-technologies-azure-static-webapps-md--trusted-identity-in-the-ui-api"></a>
#### Trusted identity in the UI API

- For normal UI API requests, obtain identity only from platform-injected headers at the verified linked-backend boundary. For the reserved auth.rolesSource callback, consume the documented SWA-provided request body only through the verified platform-protected callback boundary.
- When needed, decode the Base64 `X-MS-CLIENT-PRINCIPAL` server-side and use the principal supplied by the platform. Base64 decoding itself does not establish trust; the protected proxy boundary does.
- Never trust identity values supplied by the frontend or other untrusted callers through headers, query parameters or request bodies.
  The platform-protected `auth.rolesSource` callback described above is a separate trusted input.
- Verify which claims are actually available under the chosen SWA authentication model. Do not assume a tenant, user or other claim exists; ask if required identity information or its source is unclear.

Platform references: [linked Functions](https://learn.microsoft.com/en-us/azure/static-web-apps/functions-bring-your-own) and [custom authentication](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-custom).

<a id="source-technologies-azure-static-webapps-md--local-testing"></a>
#### Local testing

- Application should start locally with swa cli.
- swa start should start frontend and backend (if configured)

<a id="source-technologies-azure-static-webapps-md--deployment"></a>
#### Deployment

- Follow the merge-to-main workflow and SWA publication defaults in [GitHub Actions](#source-technologies-github-actions-md--azure-deployment-defaults). Publish frontend content separately from the linked Function App. Preserve existing local operator scripts; they are not the required CI/CD route.
- Before publishing, build the frontend and stop the deployment when `staticwebapp.config.json` is missing from the root of the build output.

<a id="source-technologies-azure-static-webapps-md--custom-multitenant-entra-authentication"></a>
#### Custom multitenant Entra authentication

- For custom SWA authentication with organizational accounts across multiple
  tenants, default to:
  - openIdIssuer: https://login.microsoftonline.com/common/v2.0
  - Entra signInAudience: AzureADMultipleOrgs
- Do not substitute /organizations/v2.0 without deployed browser verification.
  A real deployment returned callback HTTP 401 with /organizations/v2.0,
  while the same login succeeded with /common/v2.0.
  Treat this as a tested compatibility default, not a universal Entra limitation.
- Keep tenant authorization explicit in the backend. Using /common does not
  authorize every tenant or replace issuer, tenant and ownership checks.
- Configure the actual SWA callback URL as a Web redirect URI:
  `https://<hostname>/.auth/login/aad/callback`.
  Verify ID-token issuance and the configured client credential.
- Do not silently replace multitenant authentication with a tenant-specific
  issuer as a permanent workaround.

<a id="source-technologies-azure-static-webapps-md--function-based-role-resolution"></a>
#### Function-based role resolution

- For when to configure `auth.rolesSource` and which role authority to use,
  follow [Fullstack role authority](#source-architecture-authentication-md--fullstack-role-authority).
- SWA invokes the `auth.rolesSource` callback internally after provider
  authentication. Users and frontend code must not invoke it themselves.
- Preserve the platform reservation and linked-backend protection.
  Do not add anonymous route exceptions or EasyAuth exclusions merely
  because login returns 401; first identify the failing boundary.

<a id="source-technologies-azure-static-webapps-md--linked-backend-deployment-verification"></a>
#### Linked-backend deployment verification

- Perform these checks as separate operator acceptance for a new installation or changes to linking/authentication, not as mandatory pre/post gates on every code upload unless the project explicitly requires them.
- Read authsettingsV2 explicitly and validate its properties.
  Do not depend on az webapp auth show returning V2 without the authV2 extension.
- Verify authentication settings after backend linking and redeployment.
  Linking can change the unauthenticated response behavior.
- For a SWA-only UI API, explicitly disable unused identity providers;
  omission does not reliably result in enabled: false.
- On the linked UI Function App, require authentication through the SWA provider and return HTTP 401 for unauthenticated API requests instead of an interactive login redirect.

<a id="source-technologies-azure-static-webapps-md--deployed-authentication-acceptance"></a>
#### Deployed authentication acceptance

- Distinguish successful deployment from verified authentication.
- Verify a real browser login through callback completion, an authenticated
  /.auth/me response, and a successful protected API request.
- For multitenant acceptance, test users from two allowed tenants and verify
  rejection of a tenant outside the application's authorization policy.
- Verify anonymous and forged direct-backend requests remain denied.
- If real-user testing is unavailable, report authentication as unverified.
- During diagnosis, do not log passwords, tokens, cookies or callback bodies.

<a id="source-technologies-azure-static-webapps-md--local-code-publication"></a>
#### Local code publication

- For new projects with a SWA frontend, provide `infra/scripts/publish.ps1` shared with optional Function publication. Build the frontend and verify that `staticwebapp.config.json` is in the build output before calling `swa deploy` with the existing Azure CLI context.
- Obtain the target SWA deployment token only when needed using the already authenticated Azure CLI session, hold it in memory, never print, persist or pass it in a logged command, and clear it after use. Use the explicit target SWA resource and resource group; do not guess targets or perform login. Verify SWA CLI supports the selected token handoff without exposure.
- Keep GitHub publication on `Azure/static-web-apps-deploy`; local `swa deploy` is a separate operator entrypoint, not a requirement to run SWA CLI in CI/CD.

<a id="source-technologies-azure-storage-index-md"></a>
## technologies/azure-storage/INDEX.md

Source: `technologies/azure-storage/INDEX.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `60d10e4568d64c729c1e27ad6580d4731b95fbd7622526f316e2c23026dd64fe`.
Applies because: Provisioning and runtime use both Azure Tables and Storage Queues.

<a id="source-technologies-azure-storage-index-md--azure-storage"></a>
### Azure Storage

This module covers application use of data-plane resources inside an existing Azure Storage account. It does not define how the Storage Account itself is provisioned.

Read only the document relevant to the current task:

| Resource | Guidance |
|---|---|
| Azure Tables | [tables.md](#source-technologies-azure-storage-tables-md) |
| Azure Queues | [queues.md](#source-technologies-azure-storage-queues-md) |

<a id="source-technologies-azure-storage-index-md--resource-initialization"></a>
#### Resource initialization

Classify each required table or queue by who is responsible for creating it, not by who owns it:

- **Runtime-created** (default): the application creates the resource before first use.
- **Provisioned**: the project's infrastructure code, another deployment or another owner creates it. This includes application-owned resources that the project's own Bicep creates.

Treat a resource as provisioned when the project's infrastructure code or specification creates or assigns it. Ask when responsibility for creation is unclear.

<a id="source-technologies-azure-storage-index-md--runtime-created-resources"></a>
##### Runtime-created resources

- Create the resource idempotently before the first read or write; do not assume it was provisioned manually.
- Prefer the SDK's atomic create-if-not-exists operation.
- Treat an already-existing resource as success.
- Make initialization safe when multiple application instances start concurrently.
- Cache successful initialization per application instance; do not check existence before every operation.
- Do not perform a separate existence check followed by creation because that introduces a race condition.
- Ensure the application identity has the required data-plane permission to create the resource. Missing create permission is a configuration error; fail fast and name the resource.

<a id="source-technologies-azure-storage-index-md--provisioned-resources"></a>
##### Provisioned resources

- Never create a provisioned resource from the application, and do not require additional permissions for initialization.
- Use the narrowest suitable role and scope for the application's data operations. When that built-in role also grants create permission, document the bundled permission; it does not make the resource runtime-created.
- A missing provisioned resource is a configuration error. Fail with a message that names the resource instead of creating it.

<a id="source-technologies-azure-storage-index-md--all-resources"></a>
##### All resources

- Never delete or recreate an existing resource automatically.
- If a resource disappears after successful initialization, report the read or write failure clearly. For a runtime-created resource, retry initialization once on a confirmed not-found response only when automatic recovery is appropriate.

<a id="source-technologies-azure-storage-tables-md"></a>
## technologies/azure-storage/tables.md

Source: `technologies/azure-storage/tables.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `a723d8da638353bf450da60f14b874bc30ec925d0bae995aacb3796bad356c09`.
Applies because: SpmoveFileLog stores paged per-file advisory records.

<a id="source-technologies-azure-storage-tables-md--azure-tables"></a>
### Azure Tables

Follow the common initialization rules in [INDEX.md](#source-technologies-azure-storage-index-md).

- Create each runtime-created table idempotently before its first read or write. Never create a provisioned table from the application.
- For runtime-created tables, use the SDK's create-if-not-exists operation where available; otherwise handle the already-exists response as success.
- Centralize table names and validate them against Azure naming constraints.
- Choose `PartitionKey` and `RowKey` from actual access and distribution requirements.
- Treat stored entities as versioned contracts and tolerate older entity shapes during migrations.
- Use optimistic concurrency with ETags when concurrent updates could overwrite data.
- Make retries safe and avoid blind replacement of fields owned by another process.
- Do not scan an entire table when a key-based or filtered query can satisfy the operation.
- Never delete or recreate a table during application startup.

<a id="source-technologies-azure-storage-tables-md--entity-properties-and-serialization"></a>
#### Entity properties and serialization

- Store each business field as a separate, explicitly named Azure Table
  entity property, following the existing table schema where available.
- Do not serialize an entire entity into a generic JSON property such as
  Data, Payload, Content, or similar.
- Define the physical properties and their storage types before implementing
  a repository. Preserve decimal precision for billable quantities.
- Model nested objects using explicitly named flattened properties or
  related entities/tables. Document their keys and relationships.
- JSON storage for individual complex fields requires explicit user approval.
  Never use it as an implicit fallback.
- When changing an existing storage representation, provide a migration
  strategy that preserves data, ETags, and concurrency guarantees.

<a id="source-technologies-azure-storage-queues-md"></a>
## technologies/azure-storage/queues.md

Source: `technologies/azure-storage/queues.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `8bafabf4bb216a70d87f74f0f15b37996f01edf9c561520a7d89cc4854958098`.
Applies because: Dispatch and five copy stages use Storage Queues and bounded consumers.

<a id="source-technologies-azure-storage-queues-md--azure-queues"></a>
### Azure Queues

Follow the common initialization rules in [INDEX.md](#source-technologies-azure-storage-index-md).

- Create each runtime-created queue idempotently before its first send or receive operation. Never create a provisioned queue from the application.
- For runtime-created queues, use the SDK's create-if-not-exists operation where available; otherwise handle the already-exists response as success.
- Centralize queue names and validate them against Azure naming constraints.
- Configure message encoding consistently across all producers and consumers.
- Treat messages as versioned contracts.
- Assume at-least-once delivery and make message processing idempotent.
- Set visibility timeouts and retry behavior according to the expected processing duration.
- Define poison-message handling and operational alerting.
- Delete a message only after processing has completed successfully.
- Never delete or recreate a queue during application startup.

<a id="source-technologies-bicep-md"></a>
## technologies/bicep.md

Source: `technologies/bicep.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `86c2d4e5a89734567ac40c92ea389f6fe9693e053084416d6c01f3965e97fb94`.
Applies because: Infrastructure, scoped configuration and instance parameters use Azure Bicep.

<a id="source-technologies-bicep-md--azure-bicep"></a>
### Azure Bicep

- Use small reusable modules with clear inputs and outputs.
- Prefer Azure Verified Modules when a suitable module meets the project's requirements.
- Keep deployments idempotent and avoid deployment-time scripts unless the resource model cannot express the requirement.
- Use parameters for environment-specific values and variables for derived values. Build resource names from the naming pattern in `architecture/azure.md`, with prefix, project name and environment as parameters.
- Use symbolic references and implicit dependencies; add explicit `dependsOn` only when Bicep cannot infer the dependency.
- Use existing resources for dependencies owned outside the deployment boundary.
- Run Bicep build and lint validation before submitting changes.
- Keep secrets out of parameter files and deployment outputs.
- Use built-in Azure role definitions only. Never deploy Microsoft.Authorization/roleDefinitions or accept a custom role ID as a parameter; reuse supported built-in role IDs and narrow their assignment scopes.

<a id="source-technologies-bicep-md--deployment-naming"></a>
#### Deployment naming

- Every Bicep deployment invocation MUST use an explicit deployment name ending in `-yyyyMMdd-HHmmss` (UTC is acceptable), for example `deploymentxxx-20261115-134400`. Use a human-readable stable prefix followed by the timestamp generated once per invocation, such as PowerShell `(Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')`.
- Pass the resulting name through the Azure CLI `--name` argument for the deployment operation, whether invoked locally or in GitHub Actions. Do not use an implicit Azure-generated name or a name without the timestamp suffix. Keep the name within Azure deployment naming constraints.

<a id="source-technologies-bicep-md--rbac-deployment-switch"></a>
#### RBAC deployment switch

- Every Azure Bicep deployment that can manage role assignments must expose `param deployRbac bool = false` at its public entrypoint. Pass the value to modules and condition all project-managed role assignments, including nested modules, on that switch. Entrypoints without role assignments need no unused switch.
- With `deployRbac = false`, ordinary deployment performs no role-assignment writes and must not run a helper, bootstrap script or fallback that creates them. Do not grant the deployment identity additional permissions to bypass this choice.
- With `deployRbac = true`, deploy only the required assignments at explicit authorized scopes, using stable assignment names and least privilege. The operator must already have the necessary role-assignment permissions.
- Do not put `deployRbac` in instance `.bicepparam` files. The operator `infra/scripts/deploy.ps1` exposes one PowerShell switch `-DeployRbac`, default off, and always passes `--parameters deployRbac=true` when selected or `--parameters deployRbac=false` otherwise as a final Azure CLI parameter override (alongside the independent secret-deployment override when applicable). No separate `-AllowRbacChanges` flag or double confirmation. GitHub workflows never pass `-DeployRbac` and deploy with false. Document separately provisioned role assignments needed when the switch is off.
- Invoke `az deployment group create` with `--parameters <instance>/main.bicepparam` (whose `using` declaration points to `main.bicep`), followed by `--parameters deployRbac=<true|false>`; do not also specify `--template-file`, rewrite the parameter file or generate a temporary one just to set this switch.
- Disabling the switch does not revoke existing assignments in an incremental deployment, remove required runtime access, or disable authentication. Treat revocation as a separate explicit operation; do not describe the switch as an access on/off control.

<a id="source-technologies-bicep-md--key-vault-secret-deployment"></a>
#### Key Vault secret deployment

- Entrypoints that manage Key Vault secrets expose `param deploySecrets bool = false`, pass it to the relevant modules, and condition every project-managed `Microsoft.KeyVault/vaults/secrets` resource on it. Do not add an unused switch to projects without managed secrets.
- With `deploySecrets=false`, do not request secret input or write/delete secrets. Existing values remain unchanged in incremental deployments. Declare secret-value parameters with `@secure()` and allow empty defaults when secret deployment is off; neither parameter validation nor environment-variable loading may require secrets for ordinary deployments.
- The operator `infra/scripts/deploy.ps1` exposes one `-DeploySecrets` switch, off by default and independent of `-DeployRbac`. Do not put `deploySecrets` in instance parameter files. Pass the resulting `deploySecrets=true|false` alongside `deployRbac=true|false` as final CLI overrides after the existing instance `.bicepparam` file, without `--template-file` or parameter-file rewriting. The switch itself is the explicit instruction to create/update all project-declared secrets; do not add another confirmation.
- Document each managed secret's target vault, secret name and input environment-variable name. Read existing process environment variables first. When explicitly selected in an interactive operator session, prompt for missing values using masked input and expose them only temporarily to the deployment child process. In non-interactive runs, fail clearly if required values are missing or empty. Validate all required input before starting deployment; never generate replacement values automatically. Restore any script-modified environment variables in `finally`, including on failure.
- Bicep writes the supplied values; the script does not call `az keyvault secret set` or introduce another secret-writing path. Reference named environment variables from `.bicepparam` using `readEnvironmentVariable('VARIABLE_NAME', '')` and bind them to secure Bicep parameters. Empty fallbacks allow compilation without secret input when deployment is disabled; enabled deployments must reject them before execution.
- Never put literal secret values in source, parameter files, CLI arguments, handoff files, outputs or logs. Environment-variable references in parameter files are allowed. Do not persist or print compiled parameter JSON containing resolved values, enable payload/debug logging, or publish secret-bearing build artifacts. Log only names. For checks without secret input, compile using empty fallbacks; pass the source `.bicepparam` directly to Azure CLI for the actual deployment.
- After successful explicit secret deployment, the operator script follows [secret input integrity verification](#source-core-secrets-md--secret-input-integrity-verification): compare the accepted input with authorized readback through the versionless reference, keep values and hashes in memory, and warn in red on a mismatch or unavailable verification while allowing subsequent steps to continue. This check does not enable template reads, add another secret writer or require secret reads when `deploySecrets=false`.
- Ordinary GitHub workflows never pass `-DeploySecrets` and keep `deploySecrets=false`. `-NoGhContext` does not change these defaults or secret handling. Keep the script linear and use the existing syntax/lint and Bicep validation approach; no new deployment framework or bespoke test suite.
- For project-managed vaults under this pattern, keep `enabledForTemplateDeployment=false`. Do not retrieve existing secret values through `getSecret` or enable template access merely to create/update secrets. Preserve explicitly established settings in existing projects; report conflicts rather than silently migrating deployed vaults.
- Use the existing authorized deployment identity with the required `Microsoft.KeyVault/vaults/secrets/write` management-plane permission on the explicit target. Do not automatically grant data-plane roles, change access policies, or elevate permissions. The switch is an operational control, not a write-only security boundary; broad Contributor rights can also manage vault configuration.

<a id="source-technologies-bicep-md--initial-provisioning-and-subsequent-deployments"></a>
#### Initial provisioning and subsequent deployments

- The first Bicep deployment is an explicit operator action with `deployRbac = true`. For delegated customer deployments, assume the existing Lighthouse setup supplies Contributor for resource provisioning and limited User Access Administrator authorization for the required built-in assignments to customer managed identities. Do not require Owner or unrestricted UAA. User Access Administrator alone cannot provision the application resources. Any resource-group creation also needs permission at the parent scope.
- Declare the infrastructure and code deployment identities as two user-assigned managed identities in Bicep, together with their GitHub federated identity credential child resources. The first operator deployment creates them and their required scoped role assignments; do not require manual identity creation or a Graph script for these Azure resources.
- Prefer immutable GitHub OIDC identifiers (repository ID and, where supported, environment ID) in the exact subject of both federated credentials. Before provisioning identities, inspect the repository IDs and effective OIDC subject customization using the already authenticated `gh` CLI, and verify that GitHub actually emits the subject configured in Bicep. A repository ID claim alone does not alter the default GitHub `sub`; an immutable subject requires compatible GitHub subject customization and Azure federated credential support. Never guess a subject format or silently modify organization OIDC policy. If unsupported or unverifiable, document the reason and fall back to exact `repo:<owner>/<repository>:environment:<environment>` (default `production`). Keep issuer `https://token.actions.githubusercontent.com` and audience `api://AzureADTokenExchange`. Accept the resolved subject as an explicit Bicep input and return the identities' client IDs as non-secret outputs for GitHub environment variables. Separate application App Registrations, when needed, still follow the Azure architecture guidance.
- Keep the managed identities and their declared federated credentials in the infrastructure when `deployRbac = false`; that flag controls role-assignment writes, not identity/federation resource management. Routine deployments may maintain those declared resources idempotently within their authorized scope without creating role assignments or granting additional access.
- Subsequent GitHub infrastructure deployments use a separate OIDC identity with Contributor on the application resource group and `deployRbac = false`. Keep deployments within that group's ownership boundary; external resource groups and access remain separately provisioned dependencies.
- Later RBAC changes are performed by an authorized operator with `deployRbac = true`, followed by routine deployments with the flag off. Do not add User Access Administrator or Owner to the GitHub identities, automatically activate privileged roles, or silently retry with more privileges.
- The code identity and its resource-scoped Website Contributor and additional SWA permissions follow [GitHub Actions](#source-technologies-github-actions-md--deployment-permissions).

<a id="source-technologies-bicep-md--deployment-identity-naming"></a>
#### Deployment identity naming

- Use `deploy-infra` for the infrastructure identity and `publish-code` for the code-publication identity in new projects. Match Bicep outputs and GitHub environment variables (`DEPLOY_INFRA_CLIENT_ID` and `PUBLISH_CODE_CLIENT_ID`). Do not automatically rename existing identities.

<a id="source-technologies-bicep-md--fullstack-profile-infrastructure"></a>
#### Fullstack profile infrastructure

- Manage the profile's Azure infrastructure and security configuration through Bicep so deployments are reproducible from the repository.
- Include the SWA resource, UI Function App, optional Integration Function App, SWA backend linking, Function configuration, EasyAuth/providers, `excludedPaths`, application settings, managed identities and applicable access restrictions. Add Key Vault integration only when the solution has secrets, such as an App Registration client secret or a third-party API key.
- Apply access restrictions compatible with the selected platform integration; do not prescribe network restrictions that break SWA backend linking.
- Do not rely on undocumented manual Portal configuration. If a setting cannot reasonably be deployed through Bicep, document the exact manual exception, its reason and the steps needed to reproduce it. An App Registration that Bicep cannot create is prepared and finalized by the separate two-phase Microsoft Graph operator script described in the Azure architecture module. Its non-sensitive IDs feed Bicep from `infra/instances/<instance>/`, and Bicep's non-sensitive output IDs/URLs feed the post-deployment Entra phase. No secrets or tokens may be written to these files, parameter files, deployment outputs or logs. Supply unavoidable secret values only through named environment variables; prefer managed identities and federation.
- Use the existing module and validation conventions; these instructions do not themselves generate or deploy infrastructure.

<a id="source-technologies-bicep-md--operator-bicep-scripts-and-handoff"></a>
#### Operator Bicep scripts and handoff

- For new projects, name the infrastructure directory `infra/`; keep the Bicep operator script separate from the one-time Entra script under `infra/scripts/`. Do not rename existing projects without an explicit request.
- Make operator scripts linear, step-by-step commented and readable by experienced Azure specialists. Check PowerShell syntax and PSScriptAnalyzer plus Bicep build/lint; do not generate a full Pester suite for simple provisioning scripts.
- Generate only non-sensitive per-instance Bicep outputs under `infra/instances/<instance>/` for the Entra PostDeploy phase. Avoid secrets, tokens and credentials in generated files or printed output.

<a id="source-technologies-bicep-md--shared-operator-deployment-context"></a>
#### Shared operator deployment context

- Design the same human-readable `infra/scripts/deploy.ps1` Bicep deployment entrypoint to work both in a devcontainer with an existing Azure CLI login and in GitHub Actions with an existing OIDC Azure CLI session. The script never calls `az login`, `az account set` or other interactive authentication.
- `tenant_id`, `subscription_id` and `client_id` are never mandatory parameters to the deployment script. GitHub Actions handles OIDC login and selects the Azure context before invoking it; in a devcontainer the operator has already selected the context with `az login`/Azure CLI. Resolve the effective tenant and subscription from `az account show` in both modes. Accept explicit IDs only as optional assertions; when supplied they must match the active context. The client ID is not needed by the deployment script to authenticate and must not trigger a second login.
- Support `-NoGhContext` to bypass **only GitHub-specific context checks** when running outside Actions. Do not require GitHub repository, environment, OIDC or workflow variables in this mode. Neither mode requires the three identity IDs as script inputs.
- In either mode, fail if no valid Azure CLI context exists. Validate and display the resolved tenant ID, subscription ID and explicitly supplied resource group before deployment. If optional tenant/subscription assertions are provided, fail on mismatch instead of silently changing accounts. Never infer a resource group from the active subscription or provision a replacement target.
- Keep non-sensitive `infra/instances/<instance>/` handoff files committed to Git and available in both local and GitHub Actions runs. Do not exclude generated handoffs with `.gitignore` rules, even indirectly by ignoring their parent directory; keep secrets entirely out of them. When the deployment requires Entra PreDeploy registration IDs, `deploy.ps1` MUST read and validate the selected instance's tracked handoff against the resolved Azure tenant and pass the required non-secret IDs to the same Bicep deployment, preferably as named `--parameters` overrides following `<instance>/main.bicepparam`. Define matching required Bicep parameters; do not duplicate the IDs as independently maintained defaults, modify `.bicepparam` files, obtain an unrelated token or rerun the Entra phase. Missing or inconsistent handoff data MUST fail before deployment, including in GitHub Actions. `-NoGhContext` does not weaken authentication, authorization, `deployRbac=false`, required deployment inputs or secret-handling rules.
- Do not add separate local and GitHub deployment implementations merely to support this switch. Keep the entrypoint linear and clearly commented, with syntax/lint checks rather than mandatory Pester.

<a id="source-technologies-bicep-md--azure-lighthouse-deployments"></a>
#### Azure Lighthouse deployments

When deploying to a delegated customer scope through Azure Lighthouse (deployments into own subscriptions follow the general RBAC rules):

- Follow the constraints in `architecture/azure.md`.
- Do not deploy `Microsoft.Authorization/roleDefinitions` resources.
- Use only supported built-in role definition IDs.
- Accept only supported built-in role definition IDs as explicit module inputs or resolve them from a centrally maintained mapping; custom role IDs are not an alternative.
- Use the provided Lighthouse delegation and its allowed built-in role IDs without adding delegation-onboarding, repair or recurring preflight machinery. Target customer-tenant managed identities only; do not replace them with users, groups or ordinary application service principals.
- As an operational constraint for this environment, create role assignments only for managed identities.
- Accept the managed identity resource ID or principal ID as an explicit input when the identity is owned outside the module, and reference the identity as an existing resource when appropriate.
- For Lighthouse assignments, set `principalType` to `ServicePrincipal` for the managed identity and supply `delegatedManagedIdentityResourceId` with its customer resource ID as required by the role-assignment API. Preserve stable assignment names.
- Do not silently omit a required role assignment. Fail validation or deployment with a clear error.

<a id="source-technologies-css-md"></a>
## technologies/css.md

Source: `technologies/css.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `b55c90dc0b09cf07a9da568bff467d204a954fedfa09b6e31b46d379e6072afc`.
Applies because: The Vue UI includes responsive forms, results and progress displays.

<a id="source-technologies-css-md--css"></a>
### CSS

- Reuse the project's design tokens for color, spacing, typography, borders, and elevation.
- Prefer component-scoped classes with predictable names; avoid styling by DOM depth.
- Avoid `!important` unless overriding an external constraint that is documented beside the rule.
- Design mobile-first and test narrow and wide layouts.
- Preserve visible focus, keyboard usability, sufficient contrast, and reduced-motion preferences.
- Use modern layout primitives such as Grid and Flexbox before fixed positioning.
- Do not introduce a new styling framework or competing convention without explicit agreement.

<a id="source-technologies-devcontainers-md"></a>
## technologies/devcontainers.md

Source: `technologies/devcontainers.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `7bd1e869c547c6cb785c23cee8f8a632ae25328e89ea3a6b922fbe766e195e3a`.
Applies because: A checked-in development container supplies the shared project toolchain.

<a id="source-technologies-devcontainers-md--dev-containers"></a>
### Dev Containers

- Keep `.devcontainer/devcontainer.json` readable and place substantial setup logic in versioned scripts.
- Pin base-image versions and feature versions deliberately.
- Run as a non-root user unless the workload requires otherwise.
- Make setup scripts idempotent so rebuilds and repeated starts are safe.
- Use lifecycle hooks according to intent: build-time installation in the image, repository setup after creation, lightweight environment setup on start.
- Do not bake credentials into images or mount host credentials unless explicitly required and documented.
- Preserve cross-platform operation and use container paths inside container configuration.
- Add repository-specific shell environment through a checked-in profile script rather than duplicating personal dotfiles.
- Document required host features, forwarded ports, volumes, and rebuild steps.
- If required tools, OS packages, or PowerShell modules are missing, tell the user and propose the reproducible addition in `devcontainer.json`, its image, or its versioned setup scripts. Record a deferred addition only when project tracking requires it.
- Put a setup script in the devcontainer that can be included in the postcreatecommand of the devcontainer.json. This setupscript is to prepare the environment so that the project can run in the container. eg to install missing modules, install local environment files etc.

<a id="source-technologies-github-actions-md"></a>
## technologies/github-actions.md

Source: `technologies/github-actions.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `941941afd69195568e10236fc9de53671a169a2b2d2afd5958afc683c571de84`.
Applies because: Functions and SWA publication inherit the local package defaults. CI-specific instructions apply when the project adopts a workflow.

<a id="source-technologies-github-actions-md--github-actions"></a>
### GitHub Actions

- Grant the workflow and each job the minimum required `permissions`.
- Prefer OIDC federation over long-lived cloud credentials.
- Pin third-party actions to an immutable commit SHA for deployment and other sensitive workflows and record the release version in a comment.
- Separate validation from deployment and use protected environments for privileged targets.
- Do not expose secrets through command lines, logs, artifacts, outputs, or pull-request workflows from untrusted forks.
- Set timeouts for jobs that can hang and use concurrency controls where duplicate deployments would conflict.
- Keep reusable logic in scripts or reusable workflows instead of large inline shell blocks.
- Make branch-to-environment mapping explicit and testable.

<a id="source-technologies-github-actions-md--standard-azure-deployment-pattern"></a>
#### Standard Azure Deployment Pattern

This repository is the authoritative source for this deployment pattern. It is self-contained: agents MUST NOT depend on, inspect, clone, or copy another example repository to implement it unless the project explicitly requests that. The pattern is defined by the rules below and related Bicep, Azure and fullstack modules.

<a id="source-technologies-github-actions-md--azure-deployment-defaults"></a>
#### Azure deployment defaults

- Use the Standard Azure Deployment Pattern: a push to `main` after a merge starts deployment for changed components. Pull-request validation must not deploy production. Offer `workflow_dispatch` for an explicit rerun on `main`.
- For projects with multiple deployable components, use one coordinator with path filters, calling small component workflows in infrastructure, backend, optional integration API, then frontend order. Skip unchanged components; a skipped component must not block the next selected one, but failure or cancellation must block dependent publication. For a single component, keep one workflow unless separation is needed.
- Only the coordinator owns the production concurrency group; serialize production runs without cancelling an active deployment. Do not reproduce GitHub's scheduler or path-filter engine in custom scripts.
- The workflow configures tenant, subscription and client IDs for `azure/login` OIDC authentication; it does not pass `tenant_id`, `subscription_id` or `client_id` as required arguments to the deployment script. After login the script reads the active tenant/subscription via `az account show`, with optional ID assertions only. Read resource group, target app names and the complete Bicep parameter-file content from the deployment environment. Keep the file transfer literal, without shell evaluation. Fail clearly on missing required values; do not discover or provision replacement targets.
- Keep infrastructure and code publication separate and use their distinct Bicep-managed user-assigned managed identities. Their identities, production-environment federated credentials and initial role assignments are established by the operator's first Bicep deployment. Ordinary jobs use the provisioned identities without granting additional permissions; separate application Entra registrations remain explicit prerequisites.
- Deploy infrastructure with Bicep build/lint, applicable Azure validation/what-if, then an incremental resource-group deployment. The Bicep operator script passes `deployRbac=false` as a final CLI parameter override by default; GitHub never supplies `-DeployRbac`, and instance `.bicepparam` files do not contain this operational switch. Do not turn a non-interactive what-if log into a claim of human approval. Follow `technologies/bicep.md` for the RBAC switch.
- Publish Functions with `Azure/functions-action` using the target app name, the application package and runtime-appropriate build options. Set `respect-funcignore: true` when applying `.funcignore`; do not exclude required application content or dependencies. Do not add Core Tools to CI/CD or deployment slots without a requirement.
- For both Python and PowerShell on Flex Consumption, prepare a complete, ready-to-run application package before publication and use `remote-build: false`. Do not set `scm-do-build-during-deployment` or `enable-oryx-build` for Flex. Keep dependency preparation runtime-specific within the existing workflow; no additional deployment framework is required.
- For Python, prepare dependencies on Ubuntu using the same Python version as the target Function App. Install from `requirements.txt` into `.python_packages/lib/site-packages` at the application root, for example with `python -m pip install --target=".python_packages/lib/site-packages" -r requirements.txt`. Include that directory in the published package and ensure native dependencies match the target Linux runtime. Do not publish packages prepared on Windows by default.
- For PowerShell, prepare all required Linux-compatible modules in the application's root `Modules/` directory and include them in the published package. Oryx does not support PowerShell builds, and Flex does not provide PowerShell managed dependencies.
- Ordinary infrastructure workflows also keep `deploySecrets=false` and never pass `-DeploySecrets`. Explicit operator secret updates use the same Bicep entrypoint and the [Key Vault secret deployment rules](#source-technologies-bicep-md--key-vault-secret-deployment); no secret values are required by routine CI/CD.
- Build the frontend and its environment-specific SWA configuration, then publish the built output with `Azure/static-web-apps-deploy`, skipping a second build and leaving `api_location` empty for a separately linked API. Obtain and mask the deployment token at runtime using the code identity; do not add a permanent publish secret by default.
- A local `deploy.ps1` is the Bicep operator entrypoint, separate from `infra/scripts/publish.ps1` for devcontainer code publication. GitHub CI/CD continues using the official Azure publishing actions and does not invoke `publish.ps1` by default. When provided, the same Bicep entrypoint must support GitHub context by default and `-NoGhContext` for an existing devcontainer Azure CLI login, without creating a second deployment implementation. Reuse small necessary helpers without creating a second orchestration framework.
- Keep deployed authentication/ingress acceptance separate from routine code uploads unless the project explicitly requires an automated gate. Preserve the infrastructure's security configuration and document the acceptance checks; publication success alone is not platform acceptance.
- Apply `core/general.md` proportional validation. Do not add workflow contract tests or exhaustive selection matrices solely because a workflow was introduced.

<a id="source-technologies-github-actions-md--deployment-context-selection"></a>
#### Deployment context selection

- GitHub workflows authenticate using `azure/login` with OIDC before any Bicep deployment. The deployment script itself never signs in or switches Azure CLI accounts.
- In normal mode, the script may validate GitHub-specific context, but never requires `tenant_id`, `subscription_id` or `client_id` as script parameters: the workflow already authenticated through `azure/login`. In `-NoGhContext` mode it skips GitHub-specific context checks. In both modes it reads the already selected tenant/subscription from `az account show`; optional ID parameters serve only as consistency assertions. Both modes validate the Azure CLI session and explicit target resource group; neither mode relaxes `deployRbac=false` or secrets policy.
- The switch controls context resolution only, not whether a deployment is permitted or whether a target may be silently discovered.

<a id="source-technologies-github-actions-md--one-time-operator-setup"></a>
#### One-time operator setup

- Entra App Registrations that Bicep cannot create are prepared and finalized outside routine CI/CD by a separate, readable PowerShell script with PreDeploy and PostDeploy phases. The script requires an existing `Get-MgContext` with the correct tenant and phase-specific scopes; it must never sign in automatically.
- Use only non-sensitive IDs and URLs in `infra/instances/<instance>/` to pass Entra PreDeploy results into Bicep and Bicep outputs into Entra PostDeploy. Never store or print secrets, credentials or tokens. Supply unavoidable secret inputs through explicitly named environment variables, never their values in logs. Prefer managed identities.
- Keep the Bicep operator deployment script separate from the Entra script. Both are documented, linear, commented for experienced operators and verified with syntax/linter checks (and Bicep build/lint), without mandatory Pester suites. Do not run one-time Entra setup on ordinary merges.

<a id="source-technologies-github-actions-md--identity-naming"></a>
#### Identity naming

- Name the separate GitHub code-publication identity and related variables `publish-code` / `PUBLISH_CODE_CLIENT_ID`, not `deploy-code` / `PUBLISH_CODE_CLIENT_ID`. Keep the infrastructure identity named `deploy-infra`. Apply this naming to new resources, Bicep outputs, workflow references and documentation; do not automatically rename existing deployed identities.

<a id="source-technologies-github-actions-md--github-environment-configuration-script"></a>
#### GitHub environment configuration script

- New projects with GitHub deployment workflows SHALL provide a separate, readable, step-by-step commented `infra/scripts/configure-github-environment.ps1` operator script. Assume GitHub CLI (`gh`) is available and already authenticated in development sessions; never call `gh auth login` or perform authentication. Determine the repository from the current Git checkout using `gh repo view --json nameWithOwner`, not from a hard-coded owner/repository.
- Require an explicit `-Environment <name>` argument. Verify that the named GitHub environment already exists in that repository and fail with a clear message if it does not. Never create the GitHub environment implicitly; the optional placeholder mode concerns **environment variables**, not the environment itself.
- Populate only the **minimum non-sensitive GitHub environment variables actually referenced by the generated workflows** to run a normal infrastructure/code deployment with `deployRbac=false` and secret deployment disabled. Typically these include the Azure tenant/subscription IDs, the relevant deployment identity client IDs, the resource group and actual component target names, but include each only if the workflow needs it. Derive the required set from the workflows rather than imposing a fixed universal list. Read real values from explicit inputs or non-sensitive `infra/instances/<instance>/` outputs; use `gh variable set <name> --env <environment>` scoped to the current repository. Do not guess missing real values.
- Do not create optional integration settings, RBAC-bootstrap switches, secret-deployment inputs, unused component variables or speculative future settings by default. Routine GitHub deployment must not require secret values or RBAC privileges. Optional capabilities can have their variables configured separately when actually enabled.
- Offer an explicit `-CreatePlaceholders` switch **only for missing variables in that minimum required set**: create **descriptive, visibly nonfunctional placeholder strings** stating what real value belongs there (for example `REPLACE_WITH_AZURE_SUBSCRIPTION_ID`). A placeholder is not a usable deployment value; the deployment workflow must fail clearly if one remains. Never fabricate IDs or credentials. Default mode shall fail clearly on missing required real values instead of writing placeholders. Do not overwrite an existing nonempty GitHub environment variable with a placeholder, and avoid overwriting existing values unless the operator explicitly requests an update.
- Never create placeholder **secrets**, tokens, API keys or passwords. If a secret is required, show only the expected environment-variable name and explain that it must be supplied securely outside this script. Never print sensitive values or include them in instance files, logs or GitHub Actions outputs. Prefer OIDC/managed identities.
- Document the minimal required variable names and purpose for each enabled workflow; validate `gh` availability, repository identity, environment existence and command errors before reporting success. Do not change environment protection rules or branch restrictions implicitly; report missing protections for operator configuration.
- Validate this operator script with PowerShell parser/syntax and PSScriptAnalyzer only; no mandatory Pester suite.

<a id="source-technologies-github-actions-md--deployment-permissions"></a>
#### Deployment permissions

| Phase | Identity | Azure permissions | RBAC parameter |
| --- | --- | --- | --- |
| First Bicep provisioning | Authorized operator | Contributor plus the provided limited Lighthouse User Access Administrator authorization | `deployRbac = true` |
| Subsequent infrastructure deployment | Infrastructure OIDC identity | Contributor on the application resource group | `deployRbac = false` |
| Function code publication | Separate code OIDC identity | Website Contributor on the target Function Apps | No role-assignment writes |
| SWA frontend publication, when present | Code OIDC identity | Built-in Contributor scoped only to the target Static Web App, for target lookup and token retrieval | No role-assignment writes |

- Website Contributor covers `Microsoft.Web/sites/*`, not Static Web Apps (`Microsoft.Web/staticSites/*`). For runtime token retrieval, use the built-in Contributor role scoped to the target SWA resource rather than a custom read/listsecrets role. This deliberately grants more than the individual token operations at that one resource, while preserving compatibility and avoiding resource-group-wide Contributor for the code identity. Use the explicit subscription/resource group/app name instead of broad resource discovery.
- Keep the infrastructure and code identities separate. Neither receives User Access Administrator or Owner, creates role assignments, or grants itself missing permissions during a workflow. Missing access fails with a clear diagnostic and is corrected by an authorized operator.
- Bootstrap and later privileged RBAC changes follow [Bicep](#source-technologies-bicep-md--initial-provisioning-and-subsequent-deployments). These roles describe control-plane deployment access, not runtime access to Key Vault or Storage data; provision the latter separately for the application identities.
- Prefer GitHub **immutable OIDC identifiers** for federation (notably repository ID, and environment ID where supported) over mutable `owner/repository` names. Before creating identities or federated credentials, use the already authenticated `gh` CLI to inspect the current repository's immutable IDs and its effective OIDC subject customization/template; verify that the exact subject GitHub actually issues can be matched by the Azure federated credential. Configure the required GitHub OIDC subject template when authorized and supported, or document the exact manual prerequisite. Do not assume that merely knowing `repository_id` changes GitHub's default `sub` claim. Never invent a subject format or silently change an existing organization's OIDC policy.
- If immutable-identifier federation is unavailable or cannot be verified, explicitly document why and fall back to the exact environment-scoped GitHub subject `repo:<owner>/<repository>:environment:<environment>` (default `production`), not a branch subject or wildcard. In either case issuer is `https://token.actions.githubusercontent.com` and audience is `api://AzureADTokenExchange`; Azure-login jobs reference the selected environment and request `id-token: write`. The coordinator's detection-only job need not use the environment.
- Configure the GitHub `production` environment with the Bicep-output client IDs (`DEPLOY_INFRA_CLIENT_ID` and `PUBLISH_CODE_CLIENT_ID`), tenant/subscription and deployment settings. The environment itself and its deployment-branch rules are GitHub configuration, not Azure Bicep resources. Retain the main-only workflow guard and configure the environment to allow production deployment from main; an environment-scoped subject alone does not enforce the branch.

- All deployment and runtime assignments use supported built-in roles; no custom role definitions or custom role-ID inputs. Assume Lighthouse, including its limited UAA authorization and allowed assignment roles, is already configured correctly. The workflow must not repair the delegation, require Owner, or add privilege activation and delegation probes by default.

<a id="source-technologies-powershell-md"></a>
## technologies/powershell.md

Source: `technologies/powershell.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `714ec710f985f60a8fd5f651f1c7ddcdf1083456410c44ba72b6bfe10d6aa651`.
Applies because: PowerShell entrypoints handle administrator setup, deployment and publication. Pester covers the contracts.

<a id="source-technologies-powershell-md--powershell"></a>
### PowerShell

- Target PowerShell 7 unless the project explicitly supports Windows PowerShell.
- Use approved verbs, clear parameter names, and `[CmdletBinding()]` for reusable commands.
- Prefer terminating errors for operations that cannot safely continue; add context when rethrowing.
- Check `$LASTEXITCODE` after native commands when failure matters.
- Use `Join-Path` and platform APIs instead of assuming Windows path separators or document folders.
- Return objects from reusable functions; format output only at the presentation boundary.
- Avoid aliases and positional parameters in committed scripts.
- Keep scripts ASCII-only unless the repository explicitly guarantees UTF-8 handling across every target system.
- Keep Azure CLI examples PowerShell-compatible; use backticks only when a readable multiline command is needed.
- Treat supplied text and secrets as literal data. Prefer literal string operations such as `.Replace()` and structured serializers; do not construct executable command text or interpolate values into source code.
- When regular expressions are necessary, escape literal pattern input with `[regex]::Escape()` and handle replacement values separately with a literal-safe evaluator or script block. Pattern escaping alone does not make a replacement string safe.
- Follow [secret input integrity verification](#source-core-secrets-md--secret-input-integrity-verification) for masked and environment-supplied deployment secrets. Present mismatch and unavailable-verification warnings with `Write-Host -ForegroundColor Red` and a `WARNING` prefix, without making those verification outcomes terminating.
- Add Pester coverage when meaningful project-owned branching or transformation needs automated verification. Straight command wrappers do not require mocks or Pester tests by default; follow the proportional validation rules in `core/general.md`.

<a id="source-technologies-python-md"></a>
## technologies/python.md

Source: `technologies/python.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `738066ff1d0a4d06dbbd0d440220ef6f963e715ae4e05139ac64fa4334a83593`.
Applies because: Python implements identity, inventory, migration and job processing.

<a id="source-technologies-python-md--python"></a>
### Python

- Use a supported Python 3 version declared by the project.
- Declare direct runtime dependencies with compatible version constraints and commit a lock file with the resolved versions where the project's tooling supports one.
- Prefer `pyproject.toml` for tool configuration in new projects.
- Add type hints to public functions and data boundaries where they improve correctness.
- Keep I/O and platform integration at the edges; keep business logic independently testable.
- Use the standard logging module rather than print statements for application diagnostics.
- Never catch `Exception` without either handling it meaningfully or re-raising with useful context.
- Use pytest when the project has no established test framework.

<a id="source-technologies-vue-md"></a>
## technologies/vue.md

Source: `technologies/vue.md` — all sections.
Revision: `d9e78be74ae719aa27a1ae57cd5bb00e7d9742c6`; state: committed.
Source SHA-256: `91d9cc7740f735cd6e6b96a01e56047b3352408d860ee08d1250ffed81067879`.
Applies because: Vue 3, TypeScript, Router, Vite and PrimeVue serve the operator page.

<a id="source-technologies-vue-md--vue-frontend"></a>
### Vue frontend

<a id="source-technologies-vue-md--default-stack"></a>
#### Default stack

- For the default fullstack profile, use Vue 3, TypeScript, Vite, Vue Router and PrimeVue unless explicit project requirements specify otherwise.
- Use the Composition API with `<script setup lang="ts">`.
- Do not introduce React, Angular, Svelte, jQuery or another frontend framework without an explicit project requirement. Do not convert an established implementation merely to satisfy this default.
- Prefer simple, readable implementations. Maintainers may not be JavaScript specialists; avoid clever JavaScript or TypeScript constructs when a simpler version works.

<a id="source-technologies-vue-md--state-and-dependencies"></a>
#### State and dependencies

- Prefer Vue's built-in reactivity and composables for local and feature-level state.
- Do not introduce Pinia or another global state framework unless shared application state makes it genuinely useful. Do not create global state merely for convenience.
- Ask before adding a dependency or state-management framework when its need is materially unclear.

<a id="source-technologies-vue-md--ui-components"></a>
#### UI components

- Start new frontends from the Sakai template (https://sakai.primevue.org/) and replace its sidebar navigation with the top-bar layout described under UI design.
- Prefer existing PrimeVue components over implementing equivalent controls from scratch.
- If the project has not chosen a different library, ask before selecting an alternative; lack of an explicit PrimeVue mention does not authorize another library.
- Vue Router guards, hidden controls and conditional rendering are usability features, not security enforcement. Follow the project's authoritative server-side authorization rules.

<a id="source-technologies-vue-md--ui-design"></a>
#### UI design

Sakai is the starter template, not a fixed application specification. Replace its sidebar with the top-bar navigation below, remove demo pages the application does not need, and reuse PrimeVue components where appropriate. Clarify the required navigation items, the placement of context selection and user actions, and the responsive behavior. For context-dependent data, filter by the selected context and enforce access at the API boundary.

Example for an admin dashboard.

```
+--------------------------------------------------------------+
| Logo | Item 1 | Item 2 | Item y | (context) (notif) (user)   |
+--------------------------------------------------------------+
|                                                              |
|                    RouterView (active page)                  |
|                                                              |
+--------------------------------------------------------------+
```
<a id="source-technologies-vue-md--layout-behaviour"></a>
##### Layout behaviour
- Put the primary page navigation in the top bar; use dropdowns for grouped navigation items where appropriate.
- Place a global context selector on the right side of the top bar when the application has a selectable context. Keep it separate from the user profile menu.
- Provide the standard user profile menu described below.
- Keep the currently selected context visible when the selector is closed. Its dropdown should list the contexts available to the signed-in user.
- When the selected context changes, refresh context-dependent views and scope subsequent data operations to that context. Enforce context access in the API; a UI selection or filter is not an authorization boundary.
- Ask which context is the primary application-wide context when that is unclear. Do not add a selector when there is no meaningful context to switch.
- Keep the context selector and user menu usable at narrow viewport widths.
- RouterView fills remaining viewport height.

<a id="source-technologies-vue-md--user-profile-menu"></a>
##### User profile menu

- For authenticated applications, provide a profile trigger at the far right
  of the top bar. Keep it separate from the application context selector.
- Use an avatar or initials, with the user's display name when space permits.
  Fall back to the available account identifier when no full name is provided.
- Open a right-aligned account panel using PrimeVue components.
- Include:
  - Application or organization name and Sign out at the top.
  - Avatar and current account details.
  - View account, linking to the identity provider's account-management page
    when available.
  - App settings, opening personal settings for this application. If settings
    are not implemented yet, show a clearly labelled placeholder dialog.
  - Sign in with a different account as a distinct action at the bottom.
- Only show organization names, logos, photos and additional accounts when
  those details are available from an appropriate source. Do not fabricate them.
- App settings are user-specific application preferences, separate from
  identity-provider account settings and application administration.
- Keep the panel usable on narrow screens and with long account identifiers.
  Support keyboard operation, Escape dismissal and appropriate focus handling.
- Follow the hosting platform's authentication rules for sign-in, sign-out
  and account switching.

<a id="source-technologies-vue-md--record-management-screens"></a>
##### Record management screens

Follow the shared [frontend table defaults](#source-architecture-frontend-tables-md) for record lists and management screens. Prefer PrimeVue DataTable, pagination, selection and form/dialog components to implement those behaviors. Use Sakai's CRUD page as a component and layout reference; its demo interactions do not replace the shared defaults or project requirements.

<a id="source-technologies-vue-md--questions-to-be-asked"></a>
##### Questions to be asked
- Ask which navigation items belong in the top bar and how they are grouped.

<!-- snapshot-sha256: 24c1d5e5179118e506ea3bf652078a9758d8a4c688dc7ba12f4407f5b9ac6657 -->
