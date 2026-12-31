# Visible, attended pilot. No installation, registry writes or saved credentials.
[CmdletBinding()]
param([switch]$SelfTest, [ValidateRange(2,480)][int]$Minutes = 30)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$timer = Join-Path $PSScriptRoot 'Start-ArgusPilot.ps1'
$usb = Join-Path $PSScriptRoot 'Protect-Usb.ps1'
$sheets = Join-Path $PSScriptRoot 'sheets'
$manifest = Get-Content -Raw -LiteralPath (Join-Path $sheets 'manifest.json') | ConvertFrom-Json
foreach ($file in @('status.js','guard.js','auto.js','bridge.js',$manifest.action.default_popup,$manifest.background.service_worker)) {
    if (!(Test-Path -LiteralPath (Join-Path $sheets $file) -PathType Leaf)) { throw "Missing extension file: $file" }
}
& $timer -SelfTest
& $usb -Mode SelfTest
Write-Host "Sheets extension $($manifest.version) at $sheets"
if ($SelfTest) { return }
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or [Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {
    throw 'Use an interactive Windows PowerShell console.'
}
$server = 'https://argus.nexityservices.com'
$login = Invoke-WebRequest -UseBasicParsing -Uri "$server/app/login" -TimeoutSec 12 -MaximumRedirection 0
if ($login.StatusCode -ne 200) { throw 'Dashboard login unavailable. Try again later.' }
Write-Host "Pilot PC 1 | Timer up to $Minutes minutes | USB and Sheets follow the protection code"
Write-Host 'Activity uses a one-use enrolment token. USB and Sheets use the separate Protection code.'
Write-Host 'USB reports device categories and connection changes. Activity reports active and idle time.'
Write-Host 'The optional Sheets extension reports Sheet ID, visible recipient addresses, sharing and copy attempts.'
Write-Host 'Press Q in each console to finish. Stop Sheets separately using its banner.'
if ((Read-Host 'Type OPEN to open the USB check and activity timer') -cne 'OPEN') { return }
$windowsShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
Start-Process -FilePath $windowsShell -ArgumentList @('-NoLogo','-NoProfile','-NoExit','-File',('"' + $usb + '"'),'-Mode','Watch')
Write-Host 'ACTIVITY | Return here to enter START and the enrolment token.'
try {
    & $timer -Server $server -Minutes $Minutes
} finally {
    Write-Host 'Finish the USB check with Q in its own window. Stop the Sheet banner and revoke both sessions.'
}
