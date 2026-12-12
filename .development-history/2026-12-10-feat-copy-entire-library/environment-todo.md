# Environment tools

PSScriptAnalyzer is unavailable in this devcontainer. Native PowerShell parsing, the available Pester checks and Bicep compilation are used for the Entra and secret-deployment changes; PSScriptAnalyzer lint remains unavailable. For reproducible linting, add PSScriptAnalyzer alongside ImportExcel in the existing devcontainer PowerShell-modules feature at the next environment update. No module installation or devcontainer change was made during this operator handoff.

## Interactive browser checks

The devcontainer lacks Playwright and its browser binaries. A temporary installation of Playwright 1.66.0 and its matching Chromium under /tmp successfully rendered the deployed sign-in page over the forwarded X display with the Chromium sandbox enabled. For reproducible browser checks, pin Playwright as a development tool and install its matching Chromium build in the devcontainer setup. Keep authentication interactive, use an isolated temporary browser context and avoid traces, screenshots, saved login state and raw URL logging during sign-in.
