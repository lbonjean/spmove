# Tasks

## 1. Initialize the two registrations

- [x] 1.1 Add explicit source and destination initialization with tenant checks, recovery of the previous reader, existing client selection, service principal verification and safe handoff writes. Cover successful and interrupted runs with mocked Graph requests.
- [x] 1.2 Prepare safe per-instance Bicep parameters and reject incomplete setup before deployment. Test the deployment boundary, secret isolation and repeat setup with operator customizations.

## 2. Verify and hand off

- [x] 2.1 Document the two administrators' commands, the release order and site access boundaries. Check the combined branch with PowerShell, Bicep, application tests and strict OpenSpec validation.
