# Proposal

## Why

A finished SharePoint import can leave the copy under manual review before any final placement. Archiving hides that review. The library reservation still prevents a new folder or copy, even when no work can reach SharePoint.

## What Changes

- Give the submitting owner a separate, confirmed **Reservering vrijgeven** action on an eligible archived review.
- Verify that all retained imports ended, no placement is underway and the reservation still belongs to the reviewed job. Permanently close that job to further copying.
- Retain the review, history, counts and files. Explain how to find the action when the destination is reserved.

## Capabilities

### New Capabilities

- `destination-release` covers the explicit release of library reservations after a reviewed import has ended.

### Modified Capabilities

None. Archive and restore continue to change only visibility.

## Impact

The Worker uses existing control, audit and reservation storage. The SWA adds confirmation and feedback. No SharePoint changes, identity changes, permissions, new infrastructure or automatic recovery are required.
