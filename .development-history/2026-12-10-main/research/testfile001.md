# Source trial inventory

The source application read this file from the Documenten library on devtestspmove on 2026-12-10 using client credentials. Inventory checked the source item ETag before and after the content reads. The file stayed stable. The Graph author ID was the same for every revision. No document bytes or access URLs are retained here.

| Revision | Modified UTC | Bytes | SHA-256 |
| --- | --- | ---: | --- |
| 1.0 | 2026-12-10 20:59:35 | 304 | 5da1cbd18c7e574fa7a36ca5243cd05f6ebe43a38824b8f429a459bf40a25e73 |
| 2.0 | 2026-12-10 20:59:58 | 304 | 5da1cbd18c7e574fa7a36ca5243cd05f6ebe43a38824b8f429a459bf40a25e73 |
| 3.0 | 2026-12-10 21:00:14 | 303 | f09530943a571ca6b7540de92d79fc062f9d75533a88765004c08ba395141951 |
| 4.0 | 2026-12-10 21:00:32 | 316 | 485902fa420f34b0ab805de31dabfcbd3454afc3fddd8396088b008486e64944 |

The first two revisions have equal bytes but separate labels and modification instants. Preserve both. The specified minor-version and two-author acceptance cases require an additional fixture or additional operator-provided evidence.

## First live import

The published process_trial Function used its destination user-assigned managed identity to provision SharePoint staging containers, upload encrypted snapshots and submit CreateMigrationJobEncrypted. The private control record received import ID afb6d108-27a1-4640-af89-b2adcce58426 for trial 6efd61f4-25fa-4245-a712-593b8c5d3171. The target was a fresh folder under Documenten on testmove. No identity federation was added. This ID confirms dispatch, not version fidelity.

The first job finished with zero files. SharePoint reported missing MD5 for SystemData.xml; encryption and snapshots alone were insufficient. The package now sets the blob Content-MD5 over the uploaded ciphertext before snapshot creation, emits a requirements manifest, and associates a distinct list item with the versioned file. A fresh trial was submitted under operator job 3151f6f5-0eef-4105-aa72-295b500f6040.

Later trial 134af154-5d9a-439a-b830-b920842acbc9 reached the user manifest and failed with zero files because the service requested UserGroup.xml. The worker now uses that filename and includes dependent object mappings. Trial 487279d2-d8e9-4cb5-b780-d18209e7d993 started after the publication health check confirmed the replacement host.

SharePoint ended import a5124062-b45c-4712-b015-4a5ebf10ad74 with zero files because the user entry lacked the required SystemId attribute. An independent Graph request for testfile001.md in that trial folder returned itemNotFound. The worker now obtains the resolved user's NameId from SharePoint and writes it into UserGroup.xml.

Trial 02d1b0e7-96b1-41cf-b74d-236042dd0626 obtained the destination user's PUID. Its import c26427f9-c77e-452c-8c58-f978e6ae2393 passed the previous SystemId check and ended with a server-side null reference and zero files. The expected destination path returned itemNotFound. The next package describes the isolated trial folder explicitly and uses a web-relative path for its file and list item.

PreDeploy now rereads an existing registration by the application object ID in the tenant-bound handoff and checks its client ID. This also supports an operator-created registration. Pester verified wrong-tenant rejection and two consecutive provisioning runs with the same IDs and no additional write or credential operation on the second run. The repeat-run verification used mocked Graph calls.

## First destination readback

Trial bda38b15-3d90-4ce0-b8b0-08a2ae54d2e1, import 50e85d73-f7bb-4b07-8efc-fe66a307605c, produced a file in its isolated target folder. The worker compared every destination revision with the inventory and counted four differences. A separate Graph metadata request confirmed four distinct timestamp discrepancies. The count, labels, byte sizes, SHA-256 digests and destination submitter therefore matched on all four versions.

| Label | Bytes | Source UTC | Destination UTC |
| --- | ---: | --- | --- |
| 1.0 | 304 | 20:59:35 | 13:00:32 |
| 2.0 | 304 | 20:59:58 | 13:00:32 |
| 3.0 | 303 | 21:00:14 | 13:00:32 |
| 4.0 | 316 | 21:00:32 | 13:00:32 |

All times above are on 2026-12-10. An operator metadata-only scan recursively examined all three visible files in Documenten. No file combined three or more versions, a minor revision and two distinct authors.

## Verified copy

Trial 2948477e-ee8f-49af-993b-ddae5a1af566 imported testfile001.md under the corresponding fresh folder in the destination Documenten library. SharePoint import ID 3a205c74-136f-4f19-b75a-f48931154bb0. The worker verified all four labels, sizes, SHA-256 digests, UTC timestamps and resolved user IDs with zero differences. An independent Graph request confirmed the exact source timestamps listed above and the submitting user's ID on each destination revision. The working package includes the version history of both the file and its list item and writes the Modified field for each list item version. The authenticated operator test exercised the timer worker. UI submission, interrupted-transfer recovery, minor-version and mapped-author acceptance remain open.
