[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+\.0$')][string]$Version = '1.2.0.0',
    [ValidatePattern('^[0-9a-fA-F]{40}$')][string]$CertificateThumbprint,
    [uri]$UpdateFolder,
    [uri]$TimestampUrl,
    [switch]$RequirePackage,
    [switch]$ReturnPackage,
    [switch]$Launch
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or ![Environment]::Is64BitOperatingSystem) {
    throw 'Run on x64 Windows with .NET Framework 4.8.'
}
if ($UpdateFolder -and (!$CertificateThumbprint -or !$UpdateFolder.IsAbsoluteUri -or
    $UpdateFolder.Scheme -ne 'https' -or $UpdateFolder.UserInfo -or $UpdateFolder.Query -or
    $UpdateFolder.Fragment -or !$UpdateFolder.AbsolutePath.EndsWith('/'))) {
    throw 'An update feed requires a signer and a clean HTTPS directory URL ending in /.'
}
if ($CertificateThumbprint -and (!$TimestampUrl -or $TimestampUrl.Scheme -ne 'https')) {
    throw 'Provide the signing provider HTTPS timestamp service.'
}
$dir = Join-Path $PSScriptRoot ('out\' + $Version + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$stage = Join-Path $dir 'package'
$assets = Join-Path $stage 'Assets'
$null = New-Item -ItemType Directory -Path $assets -Force
$exe = Join-Path $stage 'ArgusAttended.exe'
$report = [ordered]@{ version=$Version; build='pending'; selfTest='pending'; package='pending'; signing='pending'; feed='pending'; installedTest='pending' }
function Invoke-CheckedTool([string]$Tool, [string[]]$Parameters) {
    & $Tool @Parameters
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed ($LASTEXITCODE)." }
}
function Sign-Release([string]$File) {
    Invoke-CheckedTool $signtool @('sign','/fd','SHA256','/sha1',$CertificateThumbprint,'/tr',$TimestampUrl.AbsoluteUri,'/td','SHA256',$File)
    Invoke-CheckedTool $signtool @('verify','/pa','/v',$File)
}
try {
    . (Join-Path $PSScriptRoot 'Icon.ps1')
    $icon = Join-Path $dir 'Argus.ico'
    New-ArgusAppIcon $icon
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $sourceFile = Join-Path $dir 'Window.cs'
    (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Window.cs') -Raw).Replace('AssemblyVersion("1.0.0.0")', ('AssemblyVersion("' + $Version + '")')) |
        Set-Content -LiteralPath $sourceFile -Encoding UTF8
    $sources = @('Activity.cs','WindowLayout.cs','TestWindow.cs','Desktop.cs','Transport.cs','Checks.cs') | ForEach-Object { Join-Path $PSScriptRoot $_ }
    $sources += $sourceFile
    $params = @('/nologo','/target:winexe','/platform:x64','/optimize+','/warnaserror+',
        '/r:System.Security.dll','/r:System.Management.dll','/r:System.Net.Http.dll','/r:System.Web.Extensions.dll','/r:System.Drawing.dll',
        '/r:System.Windows.Forms.dll',"/win32icon:$icon","/out:$exe") + $sources
    foreach ($file in 'manifest.json','check.html','check.js','worker.js','bridge.js','local.mjs','guard.mjs') {
        $resource = Join-Path $PSScriptRoot ("..\sheets\" + $file)
        $params += "/resource:$resource,$file"
    }
    Invoke-CheckedTool $compiler $params
    $report.build = 'passed'
    @'
<configuration>
  <startup><supportedRuntime version="v4.0" sku=".NETFramework,Version=v4.8"/></startup>
  <runtime><AppContextSwitchOverrides value="Switch.System.Net.DontEnableSchUseStrongCrypto=false;Switch.System.Net.DontEnableSystemDefaultTlsVersions=false"/></runtime>
</configuration>
'@ | Set-Content -LiteralPath "$exe.config" -Encoding UTF8
    $check = Start-Process -FilePath $exe -ArgumentList '--self-test' -PassThru
    if (!$check.WaitForExit(30000)) { $check.Kill(); throw 'Self-test timed out.' }
    if ($check.ExitCode -ne 0) { throw "Self-test failed ($($check.ExitCode))." }
    # Verify the exact single-file download with no sidecar configuration.
    $portable = Join-Path $dir 'Standalone.exe'
    Copy-Item -LiteralPath $exe -Destination $portable
    $single = Start-Process -FilePath $portable -ArgumentList '--self-test' -PassThru
    if (!$single.WaitForExit(30000)) { $single.Kill(); throw 'Standalone self-test timed out.' }
    if ($single.ExitCode -ne 0) { throw 'Standalone self-test failed.' }
    $report.selfTest = 'passed'
    $kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    $sdk = Get-ChildItem -Path "$kits\10.*\x64\makeappx.exe" -ErrorAction SilentlyContinue |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
    if (!$sdk) {
        $report.package = 'Windows SDK unavailable'
        if ($CertificateThumbprint -or $RequirePackage) { throw $report.package }
    } else {
        $signtool = Join-Path $sdk.Directory.FullName 'signtool.exe'
        [xml]$manifest = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'AppxManifest.xml')
        $manifest.Package.Identity.Version = $Version
        if ($CertificateThumbprint) {
            $cert = Get-Item "Cert:\CurrentUser\My\$CertificateThumbprint"
            if (!$cert.HasPrivateKey -or $cert.NotAfter -lt (Get-Date)) { throw 'A valid signing certificate is required.' }
            $manifest.Package.Identity.Publisher = $cert.Subject
            Sign-Release $exe
        }
        $manifest.Save((Join-Path $stage 'AppxManifest.xml'))
        Add-Type -AssemblyName System.Drawing
        foreach ($asset in @{Store=50;Large=150;Small=44}.GetEnumerator()) {
            $size = $asset.Value
            $bitmap = [Drawing.Bitmap]::new($size,$size)
            $graphics = [Drawing.Graphics]::FromImage($bitmap)
            $font = [Drawing.Font]::new('Segoe UI',[single]($size*0.72),[Drawing.FontStyle]::Bold,[Drawing.GraphicsUnit]::Pixel)
            try {
                $graphics.Clear([Drawing.Color]::FromArgb(0,106,94))
                $graphics.TextRenderingHint = [Drawing.Text.TextRenderingHint]::AntiAliasGridFit
                $measure = $graphics.MeasureString('A',$font)
                $graphics.DrawString('A',$font,[Drawing.Brushes]::White,[single](($size-$measure.Width)/2),[single](($size-$measure.Height)/2))
                $bitmap.Save((Join-Path $assets ($asset.Key+'.png')),[Drawing.Imaging.ImageFormat]::Png)
            } finally { $font.Dispose(); $graphics.Dispose(); $bitmap.Dispose() }
        }
        $file = "ArgusAttended-$Version.msix"
        $package = Join-Path $dir $file
        Invoke-CheckedTool $sdk.FullName @('pack','/d',$stage,'/p',$package,'/h','SHA256')
        $report.package = 'built, unsigned'
        if ($CertificateThumbprint) {
            Sign-Release $package
            $report.package = 'signed'
            $report.signing = 'verified'
            if ($UpdateFolder) {
                $feed = 'ArgusAttended.appinstaller'
                [xml]$xml = @'
<AppInstaller xmlns="http://schemas.microsoft.com/appx/appinstaller/2018" Version="1.0.0.0" Uri="">
  <MainPackage Name="Nexity.ArgusAttended" Publisher="" Version="1.0.0.0" ProcessorArchitecture="x64" Uri=""/>
  <UpdateSettings><OnLaunch HoursBetweenUpdateChecks="0" ShowPrompt="true" UpdateBlocksActivation="false"/></UpdateSettings>
</AppInstaller>
'@
                $xml.AppInstaller.Version = $Version
                $xml.AppInstaller.Uri = [uri]::new($UpdateFolder,$feed).AbsoluteUri
                $xml.AppInstaller.MainPackage.Publisher = $cert.Subject
                $xml.AppInstaller.MainPackage.Version = $Version
                $xml.AppInstaller.MainPackage.Uri = [uri]::new($UpdateFolder,$file).AbsoluteUri
                $xml.Save((Join-Path $dir $feed))
                $report.feed = 'generated, unpublished'
            }
        }
    }
    Write-Host "Build directory: $dir"
    if ($ReturnPackage -and $sdk) { Get-Item -LiteralPath $package }
    if ($Launch) { Start-Process -FilePath $exe }
} finally {
    $report | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $dir 'result.json')
    Write-Host 'ARGUS WINDOWS RESULT'
    $report | ConvertTo-Json -Compress
}
