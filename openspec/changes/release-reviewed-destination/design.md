# Design

## Context

The destination folder command and new copies share a tenant and drive reservation. An archived review can retain pipeline admissions after SharePoint recorded a matching end event. Queue depth and the age of a job cannot establish that writes have stopped.

## Goals / Non-Goals

Allow an owner to relinquish that specific destination after processing ends. Preserve all uncertain outcomes. Exclude active, paused, recovering, legacy and unacknowledged imports. Do not retry, move, remove or adopt any files.

## Decisions

- Keep archive reversible. A separate owner action in **Mijn opdrachten** respects the existing administrator boundary for other people's jobs. Use the existing authenticated operator route and job revision checks.
- Recheck under the parent lease. Require one saved assignment per retained admission, with distinct ended imports, matching scope and no placement attempt. A stale overview cannot authorize release. Old deliveries also require an active parent, an open decision and matching reservation.
- Persist the irreversible decision and the original reservation identity under the decision ETag. Use the existing audit outbox to complete conditional release of that exact reservation. Repeating an accepted request or recovering an interrupted write must never remove a later reservation. Keep the original result, evidence and admissions for review.
- Refresh old review summaries via the normal dispatcher. Opening the overview needs no SharePoint reads.

## Risks / Trade-offs

- A missing or inconsistent checkpoint blocks release. This prevents a second writer from racing an unknown first one.
- Storage failure can interrupt the decision. Persist the decision before removing a reservation and report completion only after storage confirms it.
- Publish the Worker before the UI. Older consumers must continue to reject the closed review. Never recreate a released reservation on rollback.
