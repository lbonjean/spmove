# Compare SharePoint links separately from identifiers

- Date 2026-12-16
- Status active
- Applies to SharePoint site and library resolution
- Trigger `SiteMismatch` or a missing library after Graph resolves a URL with different capitalization
- Related paths `api-ui/site_access.py`, `api-ui/operator_api.py`, `api-ui/destination_setup.py` and `api-ui/document_import.py`

## Finding

A case-sensitive path comparison rejected a valid link when Graph returned the same site under its stored spelling.

## Verified solution

Compare the validated host and decoded, lowercased path with `sharepoint_url_key`. Keep the resolved spelling for service requests and preserve the original site and drive identifiers.

## Verification

Site and operator tests cover mixed case, consecutive encoded spaces and rejection of other sites, drives and ambiguous library matches.

## Avoid

Never collapse spaces, lowercase opaque IDs or apply the comparison to signed URLs.
