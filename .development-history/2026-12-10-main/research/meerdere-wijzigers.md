# Two-author copy trial

On 2026-12-10 the worker copied meerdere wijzigers.md from devtestspmove/Documenten to testmove/Documenten in folder spmove-4eace067-9117-42de-a01f-2e5619b9f249. SharePoint import b669ebcd-5d3c-4430-a311-7e7eae41ab84 completed. The worker compared five revisions against the source inventory and recorded zero differences in count, labels, bytes, SHA-256, UTC timestamps and resolved authors. A separate destination Graph version query confirmed the following results.

| Revision | Time (UTC) | Bytes | Destination author |
| --- | --- | ---: | --- |
| 1.0 | 22:14:02 | 304 | Luc (mapped) |
| 2.0 | 22:14:20 | 325 | Luc (mapped) |
| 3.0 | 22:14:53 | 345 | Luc (mapped) |
| 4.0 | 22:16:05 | 359 | Original destination submitter |
| 5.0 | 22:19:58 | 359 | Original destination submitter |

The two destinations were distinct Entra users. The mapping was scoped to this job and recorded in its private author-map.json and resolutions.json. The five visible source revisions were all major revisions. Missing, deleted and transiently unreachable mapping cases were exercised by local tests.
