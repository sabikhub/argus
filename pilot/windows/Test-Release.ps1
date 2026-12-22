# Run under an isolated Windows test account with no installed copy of Argus Attended.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$CertificateThumbprint,
    [Parameter(Mandatory)][uri]$TimestampUrl
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$name = 'Nexity.ArgusAttended'
if (Get-AppxPackage -Name $name) { throw 'An installed copy exists. Use a clean Windows test account.' }
$cert = Get-Item "Cert:\CurrentUser\My\$CertificateThumbprint"
$results = [ordered]@{install='pending'; upgrade='pending'; uninstall='pending'}
$owned = $false
try {
    foreach ($version in @('1.0.0.0','1.0.1.0')) {
        $build = & "$PSScriptRoot\Build.ps1" -Version $version -CertificateThumbprint $CertificateThumbprint -TimestampUrl $TimestampUrl -RequirePackage -ReturnPackage
        $file = @($build | Where-Object { $_ -is [System.IO.FileInfo] })
        if ($file.Count -ne 1) { throw 'Expected exactly one signed MSIX.' }
        $signature = Get-AuthenticodeSignature -LiteralPath $file[0].FullName
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $CertificateThumbprint) {
            throw 'Unexpected or untrusted package signature.'
        }
        Add-AppxPackage -Path $file[0].FullName
        $owned = $true
        $app = Get-AppxPackage -Name $name
        if (!$app -or $app.Publisher -ne $cert.Subject -or [version]$app.Version -ne [version]$version) {
            throw 'Installed package identity mismatch.'
        }
        $exe = Join-Path $app.InstallLocation 'ArgusAttended.exe'
        $test = Start-Process -FilePath $exe -ArgumentList '--self-test' -PassThru
        if (!$test.WaitForExit(30000)) { $test.Kill(); throw 'Installed test timed out.' }
        if ($test.ExitCode -ne 0) { throw 'Installed self-test failed.' }
        if ($version -eq '1.0.0.0') { $results.install = 'passed' } else { $results.upgrade = 'passed' }
    }
} finally {
    try {
        if ($owned) {
            $current = Get-AppxPackage -Name $name
            if ($current -and $current.Publisher -eq $cert.Subject -and
                @('1.0.0.0','1.0.1.0') -contains $current.Version.ToString()) {
                Remove-AppxPackage -Package $current.PackageFullName
            }
            if (Get-AppxPackage -Name $name) { throw 'Test package still installed.' }
            $results.uninstall = 'passed'
        }
    } finally {
        Write-Host 'ARGUS SIGNED PACKAGE TEST'
        $results | ConvertTo-Json -Compress
    }
}
