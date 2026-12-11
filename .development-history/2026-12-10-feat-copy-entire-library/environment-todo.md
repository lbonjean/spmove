# Environment tools

PSScriptAnalyzer is unavailable in this devcontainer. Native PowerShell parsing, the available Pester checks and Bicep compilation are used for the Entra and secret-deployment changes; PSScriptAnalyzer lint remains unavailable. For reproducible linting, add PSScriptAnalyzer alongside ImportExcel in the existing devcontainer PowerShell-modules feature at the next environment update. No module installation or devcontainer change was made during this operator handoff.
