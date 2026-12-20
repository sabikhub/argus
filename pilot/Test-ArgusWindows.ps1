# Read-only service check and offline tests. Does not run the built binaries.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$windowsHost = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$report = [ordered]@{
    platform = $(if ($windowsHost) { 'Windows' } else { 'portable' })
    revision = 'unknown'
    pilot = 'pending'
    service = 'not checked'
    agentTests = 'pending'
    testsPassed = 0
    liveIntegration = 'pending'
}
Push-Location -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'agent')
try {
    if (Get-Command git -ErrorAction SilentlyContinue) {
        $rev = git rev-parse --short=12 HEAD
        if ($LASTEXITCODE -eq 0) { $report.revision = $rev }
    }
    try {
        & (Join-Path $PSScriptRoot 'Start-ArgusPilot.ps1') -SelfTest
        $report.pilot = 'passed'
    } catch { $report.pilot = 'failed' }

    if ($windowsHost) {
        try {
            $service = Get-Service -Name 'argus-svc' -ErrorAction Stop
            $report.service = [string]$service.Status
        } catch {
            $report.service = if ($_.FullyQualifiedErrorId -like 'NoServiceFoundForGivenName*') {
                'not installed'
            } else { 'unavailable' }
        }
    }

    if (Get-Command cargo -ErrorAction SilentlyContinue) {
        Write-Host 'Testing the checked-out agent with cached dependencies. This can take a few minutes.'
        try {
            $output = @(cargo test --locked --offline --workspace --quiet)
            $code = $LASTEXITCODE
            foreach ($line in $output) {
                if ($line -match '^test result: (?:ok|FAILED)\. (\d+) passed;') {
                    $report.testsPassed += [int]$Matches[1]
                }
            }
            if ($code -ne 0) { $report.agentTests = 'failed or build blocked' }
            elseif ($report.testsPassed -gt 0) { $report.agentTests = 'passed' }
            else { $report.agentTests = 'no test results' }
        } catch { $report.agentTests = 'could not run' }
    } else { $report.agentTests = 'cargo unavailable' }
} finally {
    Pop-Location
    Write-Host 'ARGUS RESULT'
    $report | ConvertTo-Json -Compress
}
if ($report.pilot -ne 'passed' -or $report.agentTests -ne 'passed') {
    throw 'Offline checks incomplete. See the result above.'
}
