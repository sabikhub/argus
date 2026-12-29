[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Watch','Status','BlockWrites','UndoBlock','SelfTest')]
    [string]$Mode = 'Watch'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-ArgusUsbClass($Device) {
    if ($Device.Service -in 'USBSTOR','UASPStor' -or $Device.PNPClass -eq 'DiskDrive') { return 'storage' }
    switch ($Device.PNPClass) {
        { $_ -in 'Keyboard','Mouse','HIDClass' } { return 'input' }
        'WPD' { return 'phone' }
        'Net' { return 'network' }
        { $_ -in 'Printer','PrintQueue' } { return 'printer' }
    }
    if ($Device.Service -like 'USBHUB*') { return 'hub' }
    return 'other'
}

function Get-ArgusUsbSnapshot {
    $devices = @{}
    $rows = Get-CimInstance -ClassName Win32_PnPEntity -Filter "Present = TRUE AND PNPDeviceID LIKE 'USB\\VID_%'"
    foreach ($row in $rows) {
        # Match local nodes in memory only. Composite devices can have several functions.
        $devices[$row.PNPDeviceID] = Get-ArgusUsbClass $row
    }
    return $devices
}

function Compare-ArgusUsb($Previous, $Current) {
    foreach ($key in $Current.Keys) {
        if ($null -eq $Previous -or !$Previous.ContainsKey($key)) {
            $action = if ($null -eq $Previous) { 'usb_present' } else { 'usb_connected' }
            @{ id = [guid]::NewGuid().ToString(); action = $action; source = $Current[$key]; recipients = @() }
        }
    }
    if ($null -ne $Previous) {
        foreach ($key in $Previous.Keys) {
            if (!$Current.ContainsKey($key)) {
                @{ id = [guid]::NewGuid().ToString(); action = 'usb_removed'; source = $Previous[$key]; recipients = @() }
            }
        }
    }
}

function Invoke-ArgusReport($Body) {
    $params = @{
        Uri = 'https://argus.nexityservices.com/api/pilot/protection'
        Method = 'Post'
        ContentType = 'application/json'
        Body = ($Body | ConvertTo-Json -Compress)
        Headers = @{ Authorization = "Bearer $code" }
        MaximumRedirection = 0
        TimeoutSec = 6
    }
    Invoke-RestMethod @params
}

if ($Mode -eq 'SelfTest') {
    $before = @{ 'private-id' = 'storage' }
    $after = @{ 'second-id' = 'phone' }
    $events = @(Compare-ArgusUsb $before $after)
    if ($events.Count -ne 2 -or $events[0].action -ne 'usb_connected' -or $events[1].action -ne 'usb_removed' -or
        ($events | ConvertTo-Json) -match 'private-id|second-id' -or
        @(Compare-ArgusUsb $before $before).Count -ne 0 -or
        (Compare-ArgusUsb $null $before).action -ne 'usb_present' -or
        (Get-ArgusUsbClass @{ Service='UASPStor'; PNPClass='USB' }) -ne 'storage') { throw 'USB test failed' }
    Write-Host 'USB classification, baseline, arrival, removal and privacy checks passed.'
    return
}
if ($env:OS -ne 'Windows_NT') { throw 'Use Windows PowerShell on the authorized PC.' }

# Windows removable disks policy. Never replace an existing managed setting.
$path = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices\{53f5630d-b6bf-11d0-94f2-00a0c91efb8b}'
$marker = 'ArgusPilotCreatedDenyWrite'
$policy = $null
$owned = $false
if (Test-Path -LiteralPath $path) {
    $key = Get-Item -LiteralPath $path
    $policy = $key.GetValue('Deny_Write')
    $owned = $key.GetValue($marker) -eq 1
}
if ($policy -eq 1) { Write-Host 'Windows removable disk write denial configured. Verify on a real disk.' }
else { Write-Host 'No machine-level removable disk write denial detected here.' }
if ($Mode -eq 'Status') { return }
if ($Mode -in 'BlockWrites','UndoBlock') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (!([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'An administrator is needed to change machine policy.'
    }
    if ($Mode -eq 'BlockWrites') {
        if ($null -ne $policy -or $owned) { throw 'An existing policy or marker was found. Review with IT.' }
        if ($PSCmdlet.ShouldProcess('This PC, all users','Deny writes to removable disks')) {
            if (!(Test-Path -LiteralPath $path)) { New-Item -Path $path -Force | Out-Null }
            New-ItemProperty -LiteralPath $path -Name Deny_Write -PropertyType DWord -Value 1 | Out-Null
            New-ItemProperty -LiteralPath $path -Name $marker -PropertyType DWord -Value 1 | Out-Null
        }
    } else {
        if (!$owned -or $policy -ne 1) { throw 'No unchanged Argus setting to undo.' }
        if ($PSCmdlet.ShouldProcess('This PC, all users','Remove Argus removable disk write denial')) {
            Remove-ItemProperty -LiteralPath $path -Name Deny_Write
            Remove-ItemProperty -LiteralPath $path -Name $marker
        }
    }
    Write-Host 'Reconnect the drive or restart Windows and verify the effective policy.'
    return
}

Write-Host 'Argus USB check. For the protection code duration (up to eight hours) the admin receives USB categories and connection changes.'
Write-Host 'No device IDs, filenames or file contents are sent. Press Q to stop. Enter a PC code to participate.'
$secret = Read-Host 'Private PC code' -AsSecureString
$code = [System.Net.NetworkCredential]::new('', $secret).Password.Trim()
try {
    if ($code -notmatch '^[A-Za-z0-9_-]{43}$') { throw 'Invalid code format.' }
    $session = Invoke-ArgusReport @{ action = 'usb_status' }
    $until = [DateTime]::UtcNow.AddSeconds([Math]::Min(28800,[int]$session.seconds))
    Write-Host "Checking $($session.label) until $($until.ToLocalTime().ToString('t')). Press Q to finish."
    if ($session.seconds -gt 1800 -and (Read-Host 'Extended USB check. Type START to continue') -cne 'START') { return }
    $previous = $null
    $pending = [Collections.Queue]::new()
    $heartbeat = [DateTime]::UtcNow.AddSeconds(30)
    while ([DateTime]::UtcNow -lt $until) {
        if ([Console]::KeyAvailable -and [Console]::ReadKey($true).Key -eq 'Q') { break }
        $current = Get-ArgusUsbSnapshot
        foreach ($item in @(Compare-ArgusUsb $previous $current)) {
            Write-Host "$(Get-Date -Format T) $($item.action) $($item.source)"
            if ($pending.Count -ge 1000) {
                Write-Warning 'USB retry limit reached. Oldest pending change discarded.'
                $null = $pending.Dequeue()
            }
            $pending.Enqueue($item)
        }
        $previous = $current
        try {
            if ([DateTime]::UtcNow -ge $heartbeat) {
                $null = Invoke-ArgusReport @{ action = 'usb_status' }
                $heartbeat = [DateTime]::UtcNow.AddSeconds(30)
            }
            while ($pending.Count -gt 0) {
                $null = Invoke-ArgusReport $pending.Peek()
                $null = $pending.Dequeue()
            }
        } catch {
            if ($_.Exception.PSObject.Properties['Response'] -and $_.Exception.Response -and
                [int]$_.Exception.Response.StatusCode -in 400,403,409,429) { throw 'Reporting rejected. Check the PC code or report limit.' }
            Write-Warning 'Reporting interrupted. Retrying in this session.'
        }
        Start-Sleep -Seconds 2
    }
} finally {
    $code = $null
    $secret.Dispose()
    if ((Get-Variable pending -ErrorAction SilentlyContinue) -and $pending.Count) {
        Write-Warning "$($pending.Count) unsent events discarded."
    }
    Write-Host 'USB check stopped.'
}
