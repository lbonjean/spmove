# Source PreDeploy

## User request (verbatim)

[$openspec-apply-change](/home/vscode/.agents/skills/openspec-apply-change/SKILL.md)

## Work

Implemented the source phase in `infra/scripts/entra.ps1` and exercised tenant validation and repeated setup in `infra/tests/entra.Tests.ps1`. The trial still requires tenant IDs, a source site URL and an authorized operator Graph context. The OpenSpec task remains open pending live evidence.

## Continuation request (verbatim)

ga maar verder, jij hebt de leiding. je stopt te vaak, hoe komt dat?

testfile001.md, werkt dat?

## Provisioning and trial

Implemented and validated the destination infrastructure, operator scripts and source fixture inventory. Applied the tenant-bound handoff to the operator-designated resource group. The first app-only inventory identified four major revisions from one author. The trial still needs a minor revision and two authors for full acceptance.

## Worker trial request (verbatim)

ok doe verder en stop alleen als je niet verder kan

## Worker implementation

Published the Python 3.12 trial worker. It stages private revision blobs and manifests, uploads AES-encrypted SharePoint packages, checkpoints import intent and compares destination history. Corrected missing blob Content-MD5 and the service-required UserGroup.xml filename using actual SharePoint job events. The trial uses the existing managed identity and an authenticated operator submission.

The operator requested continuation until blocked and authorized a metadata-only search of Documenten for a minor-version, two-author fixture. Continue using the selected document for the live import test.

The operator supplied meerdere wijzigers.md and authorized mapping source login lbonjean.tech to the explicitly identified Luc account in the destination tenant. The operator Graph session verified the destination UPN and object ID. The worker matched source version identity metadata and used the destination site to resolve the requested user before dispatch.

The operator selected built-in SWA sign-in and accepted the invitation for the destination account. A screenshot showed major-only source library settings. The operator subsequently reported a document with 3.0 and 3.1. Both satisfy the major/minor test. An isolated destination library was provisioned rather than changing Documenten.

The operator submitted the six-version file in the browser, reported an access message alongside the accepted job, and then confirmed from the reopened app that the job showed six verified versions, zero differences, and the expected author-resolution groups.
