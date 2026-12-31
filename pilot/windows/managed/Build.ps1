[CmdletBinding()]
param([switch]$TestInstall)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($TestInstall -and ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted')) {
    throw 'Automatic installation tests require a disposable GitHub-hosted runner.'
}
function Invoke-ArgusTool([string]$Path, [string[]]$Options) {
    & $Path @Options
    if ($LASTEXITCODE -ne 0) { throw "$Path failed ($LASTEXITCODE)." }
}
function Test-PilotProcess([string]$Path, [string]$Mode) {
    $proc = Start-Process -FilePath $Path -ArgumentList $Mode -PassThru
    if (!$proc.WaitForExit(30000)) { $proc.Kill(); throw "$Mode timed out." }
    if ($proc.ExitCode -ne 0) { throw "$Mode failed ($($proc.ExitCode))." }
}
function Invoke-ArgusInstaller([string]$Operation) {
    $log = Join-Path $out "installer-$Operation.log"
    $proc = Start-Process msiexec.exe -ArgumentList "/$Operation `"$msi`" /qn /norestart /l*v `"$log`"" -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        Select-String -Path $log -Pattern 'Error [0-9]{4}|Return value 3|requires x64' -Context 4,1
        throw "Windows Installer failed ($($proc.ExitCode))."
    }
}
Push-Location $PSScriptRoot
try {
    $out = Join-Path $PSScriptRoot 'out'
    $null = New-Item -Type Directory -Path $out -Force
    . ..\Icon.ps1
    New-ArgusAppIcon (Join-Path $out 'Argus.ico')
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $exe = Join-Path $out 'ArgusPilot.exe'
    $msi = Join-Path $out 'ArgusPilot.msi'
    Invoke-ArgusTool $compiler @('/nologo','/target:winexe','/platform:x64','/optimize+','/warnaserror+',
        '/r:System.Security.dll','/r:System.Management.dll','/r:System.Net.Http.dll','/r:System.Web.Extensions.dll',
        ('/r:' + (Join-Path (Split-Path $compiler) 'WPF\UIAutomationClient.dll')),
        ('/r:' + (Join-Path (Split-Path $compiler) 'WPF\UIAutomationTypes.dll')),
        ('/r:' + (Join-Path (Split-Path $compiler) 'WPF\WindowsBase.dll')),
        '/r:System.Drawing.dll','/r:System.Windows.Forms.dll','/r:System.ServiceProcess.dll',
        '/win32icon:out\Argus.ico', "/out:$exe", '..\Activity.cs','..\Desktop.cs','..\Transport.cs',
        'Pilot.cs','WorkSummary.cs','AutoLog.cs','Service.cs','Panel.cs','Checks.cs')
    Test-PilotProcess $exe '--self-test'
    $wix = Get-ChildItem -Path "${env:ProgramFiles(x86)}\WiX Toolset v3*\bin\candle.exe" |
        Sort-Object FullName -Descending | Select-Object -First 1
    if (!$wix) { throw 'WiX Toolset 3.14 is required.' }
    Invoke-ArgusTool $wix.FullName @('-nologo','-arch','x64','-out','out\Pilot.wixobj','Pilot.wxs')
    Invoke-ArgusTool (Join-Path $wix.Directory.FullName 'light.exe') @('-nologo','-ext','WixUIExtension','-out',$msi,'out\Pilot.wixobj')
    Get-FileHash $msi
    if ($TestInstall) {
        $base = Join-Path $env:ProgramData '{6ADA0D1C-3393-4807-B174-DB2A896D0819}\Pilot'
        $installed = Join-Path $base 'ArgusPilot.exe'
        $shortcut = Join-Path ([Environment]::GetFolderPath('CommonStartup')) 'Argus Pilot.lnk'
        if ((Get-Service ArgusPilot -ErrorAction SilentlyContinue) -or (Test-Path $base)) { throw 'Expected a clean test VM.' }
        Invoke-ArgusInstaller 'i'
        try {
            $service = Get-CimInstance Win32_Service -Filter "Name='ArgusPilot'"
            if ($service.State -ne 'Running' -or $service.StartMode -ne 'Auto' -or $service.StartName -ne 'NT AUTHORITY\LocalService') { throw 'Service configuration failed.' }
            if (!(Test-Path $shortcut) -or !(Test-Path "$base\Sheets\manifest.json")) { throw 'Startup shortcut or Sheets files missing.' }
            Test-PilotProcess $installed '--probe'
            Restart-Service ArgusPilot
            Test-PilotProcess $installed '--probe'
            Write-Host 'Installed, startup registered, local service reachable before and after restart.'
        } finally { Invoke-ArgusInstaller 'x' }
        if ((Get-Service ArgusPilot -ErrorAction SilentlyContinue) -or (Test-Path $installed) -or (Test-Path $shortcut)) { throw 'Incomplete uninstall.' }
        Write-Host 'Clean uninstall passed.'
    }
} finally { Pop-Location }
