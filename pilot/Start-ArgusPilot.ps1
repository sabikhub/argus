# A short, attended demo. No installation, persistence, screenshots or input hooks.
[CmdletBinding()]
param(
    [Uri]$Server,
    [ValidateRange(2,480)][int]$Minutes = 10,
    [switch]$Preview,
    [switch]$SelfTest
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function ConvertTo-ArgusHex([byte[]]$Value) {
    return [BitConverter]::ToString($Value).Replace('-', '').ToLowerInvariant()
}

function Get-ArgusSignature([string]$Key, [string]$Timestamp, [byte[]]$Body) {
    $digest = [Security.Cryptography.SHA256]::Create()
    $mac = [Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($Key))
    try {
        $hash = ConvertTo-ArgusHex $digest.ComputeHash($Body)
        $canonical = [string]::Join([char]10, [string[]]@('POST','/api/agent/events',$Timestamp,$hash))
        return ConvertTo-ArgusHex $mac.ComputeHash([Text.Encoding]::UTF8.GetBytes($canonical))
    } finally {
        $mac.Dispose()
        $digest.Dispose()
    }
}

function New-ArgusInterval([datetime]$Start, [datetime]$End, [int]$IdleSeconds, [int]$Threshold) {
    $length = ($End - $Start).TotalSeconds
    # Skip ambiguous intervals after sleep, suspend or a clock change.
    if ($length -le 0 -or $length -gt 30) { return }
    $idleStart = $End.AddSeconds(-[Math]::Max(0, ($IdleSeconds - $Threshold)))
    if ($idleStart -lt $Start) { $idleStart = $Start }
    foreach ($idle in @($false,$true)) {
        $a = if ($idle) { $idleStart } else { $Start }
        $b = if ($idle) { $End } else { $idleStart }
        if ($b -gt $a) {
            @{
                type='activity'; event_id=[guid]::NewGuid().ToString()
                start=$a.ToString('o'); end=$b.ToString('o')
                app='Argus pilot timer'; idle=$idle
            }
        }
    }
}

function Send-ArgusBatch([object[]]$Intervals) {
    $payload = @{session=$session; events=$Intervals} | ConvertTo-Json -Depth 5 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($payload)
    $stamp = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds().ToString()
    $signature = Get-ArgusSignature $identity.device_key $stamp $bytes
    $headers = @{'X-Timestamp'=$stamp; Authorization=('Device ' + $identity.device_id + ':' + $signature)}
    $null = Invoke-RestMethod -Uri "$origin/api/agent/events" -Method Post -Body $bytes -Headers $headers -ContentType 'application/json' -MaximumRedirection 0 -TimeoutSec 8
}

# Bound replay to this console session and stay inside the server's 65-minute replay window.
function Add-PilotBatch([Collections.Queue]$Queue, [datetime]$At, [object[]]$Items) {
    $removed = 0
    while ($Queue.Count -and ($Queue.Count -ge 360 -or ($At - $Queue.Peek().At).TotalSeconds -gt 3600)) {
        $null = $Queue.Dequeue()
        $removed++
    }
    $Queue.Enqueue(@{ At=$At; Items=$Items })
    return $removed
}

function Send-PilotPending([Collections.Queue]$Queue) {
    # Limit catch-up work between samples and leave time to respond to Q.
    $budget = [Diagnostics.Stopwatch]::StartNew()
    for ($i = 0; $i -lt 6 -and $Queue.Count -and $budget.Elapsed.TotalSeconds -lt 2; $i++) {
        try {
            Send-ArgusBatch $Queue.Peek().Items
        } catch {
            $failure = $_.Exception
            if (!$failure.PSObject.Properties['Response']) { throw }
            if ($failure.Response) {
                $status = [int]$failure.Response.StatusCode
                if ($status -lt 500 -and $status -notin 408,429) {
                    throw "Pilot reporting stopped (HTTP $status). Check the pilot seat and session."
                }
            }
            return
        }
        $null = $Queue.Dequeue()
    }
}

if ($SelfTest) {
    $start = [datetime]::UtcNow
    $end = $start.AddSeconds(10)
    $events = @(New-ArgusInterval $start $end 63 60)
    if ($events.Count -ne 2 -or $events[0].idle -or !$events[1].idle -or $events[0].end -ne $events[1].start) { throw 'Interval split failed' }
    if (@(New-ArgusInterval $start $start.AddHours(1) 0 60).Count -ne 0) { throw 'Suspend check failed' }
    if ((New-ArgusInterval $start $end 0 60).idle -or !(New-ArgusInterval $start $end 90 60).idle) { throw 'Idle check failed' }
    $sample = Get-ArgusSignature 'pilot-test' '1700000000' ([Text.Encoding]::UTF8.GetBytes('{}'))
    if ($sample -ne '161865ea96d38ecdb5b7ef791884bef5d279a81b6400f93eaf04c8fea8bf9d3b') { throw 'Request format mismatch' }
    $identity = @{device_id='sample'; device_key='pilot-test'}
    $session = @{sid='sample'}
    $origin = 'https://example.invalid'
    $simulateOutage = $false
    $attempts = [Collections.ArrayList]::new()
    function Invoke-RestMethod {
        param($Uri,$Method,$Body,$Headers,$ContentType,$MaximumRedirection,$TimeoutSec)
        $parsed = [Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
        if ($parsed.events -isnot [array] -or $parsed.events.Count -ne $expected -or $parsed.session.sid -ne 'sample') {
            throw 'Invalid events payload'
        }
        if ($parsed.events.Count) { $null = $attempts.Add($parsed.events[0].event_id) }
        if ($simulateOutage) { throw [Net.WebException]::new('Offline test') }
    }
    $expected = 0
    Send-ArgusBatch @()
    $expected = 2
    Send-ArgusBatch $events
    $queue = [Collections.Queue]::new()
    $null = Add-PilotBatch $queue $start $events
    $simulateOutage = $true
    Send-PilotPending $queue
    if ($queue.Count -ne 1) { throw 'Lost pending interval' }
    $simulateOutage = $false
    Send-PilotPending $queue
    if ($queue.Count -or $attempts.Count -ne 3 -or $attempts[1] -ne $attempts[2]) { throw 'Retry failed' }
    for ($i = 0; $i -lt 361; $i++) { $removed = Add-PilotBatch $queue $start $events }
    if ($queue.Count -ne 360 -or $removed -ne 1) { throw 'Queue capacity' }
    if ((Add-PilotBatch $queue $start.AddSeconds(3601) $events) -ne 360) { throw 'Queue expiry' }
    Write-Host 'Offline pilot checks passed. No live reporting or Windows APIs were used.'
    return
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or [Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {
    throw 'Use an interactive Windows PowerShell console.'
}
if ($Preview) {
    if ($Server) { throw 'Use either -Preview or -Server.' }
    Write-Host "ARGUS OFFLINE PREVIEW | Up to $Minutes minutes | No network or enrolment"
    Write-Host 'Estimates activity from time since last input. Leave the PC untouched for 70 seconds, then move the mouse.'
    Write-Host 'Press Q in this console to finish.'
} else {
    if (!$Server -or !$Server.IsAbsoluteUri -or $Server.Scheme -ne 'https' -or $Server.UserInfo -or $Server.Query -or $Server.Fragment -or $Server.AbsolutePath -ne '/') {
        throw 'Supply the HTTPS origin of the pilot server.'
    }
    $origin = $Server.GetLeftPart([UriPartial]::Authority)
    Write-Host "ARGUS PILOT | $origin | Up to $Minutes minutes"
    Write-Host 'This sends a random pilot PC label, version, times and estimated active/idle intervals to your organization.'
    Write-Host 'No screen contents, input text, real account names, URLs or application names are sent.'
    Write-Host 'If offline, up to one hour of activity will retry in memory until you stop.'
    Write-Host 'One temporary enrolment seat is used. Keep this console open and visible. Press Q to finish.'
}
if ((Read-Host 'Type START to participate') -cne 'START') { return }

if (-not ('ArgusPilotIdle' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ArgusPilotIdle {
    [StructLayout(LayoutKind.Sequential)]
    private struct LastInput { public uint size; public uint tick; }
    [DllImport("user32.dll")]
    private static extern bool GetLastInputInfo(ref LastInput input);
    public static int Seconds() {
        var input = new LastInput { size = (uint)Marshal.SizeOf(typeof(LastInput)) };
        if (!GetLastInputInfo(ref input)) throw new InvalidOperationException("Idle time unavailable");
        return (int)(unchecked((uint)Environment.TickCount - input.tick) / 1000U);
    }
}
'@
}
$null = [ArgusPilotIdle]::Seconds()
if ($Preview) {
    $threshold = 60
    $label = 'LOCAL'
} else {
    $label = 'PILOT-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    $token = Read-Host 'One-use pilot enrolment token' -AsSecureString
    $secret = [System.Net.NetworkCredential]::new('', $token).Password
    $token.Dispose()
    $body = @{token=$secret; hostname=$label; os_version='Windows pilot'; agent_version='0.1.0-pilot'} | ConvertTo-Json -Compress
    $secret = $null
    try {
        $identity = Invoke-RestMethod -Uri "$origin/api/agent/enroll" -Method Post -Body $body -ContentType 'application/json' -MaximumRedirection 0 -TimeoutSec 8
    } finally { $body = $null }
    Write-Host "Pilot label: $label. Map this account in Settings and revoke this PC after the demo."
    $threshold = [int]$identity.config.idle_threshold_s
    if ($threshold -lt 60 -or $threshold -gt 1800) { throw 'Invalid idle threshold. Revoke the pilot PC.' }
}
$last = [datetime]::UtcNow
$session = @{client_session_id=[guid]::NewGuid().ToString(); sid=$label; username=$label; domain='PILOT'; started_at=$last.ToString('o')}
$timer = [Diagnostics.Stopwatch]::StartNew()
try {
    if (!$Preview) {
        $queue = [Collections.Queue]::new()
        $null = Add-PilotBatch $queue $last @()
        Send-PilotPending $queue
        if ($queue.Count) { Write-Warning 'Waiting to connect. Keep this console open.' }
    }
    Write-Host "Sampling every 10 seconds. Idle threshold: $threshold seconds. Press Q to stop."
    while ($timer.Elapsed.TotalMinutes -lt $Minutes) {
        if ([Console]::KeyAvailable -and [Console]::ReadKey($true).Key -eq 'Q') { break }
        Start-Sleep -Milliseconds 250
        $now = [datetime]::UtcNow
        if (($now - $last).TotalSeconds -lt 10) { continue }
        $events = @(New-ArgusInterval $last $now ([ArgusPilotIdle]::Seconds()) $threshold)
        $last = $now
        if (!$events.Count) { Write-Host 'Clock or sleep gap skipped.'; continue }
        if (!$Preview) {
            $removed = Add-PilotBatch $queue $now $events
            if ($removed) { Write-Warning "$removed expired activity batches discarded." }
            $previous = $queue.Count
            Send-PilotPending $queue
            if ($queue.Count) { Write-Warning "$($queue.Count) batches waiting. Retrying while open." }
            elseif ($previous -gt 1) { Write-Host 'Activity reporting caught up.' }
        }
        $state = if ($events[-1].idle) { 'idle' } else { 'active' }
        Write-Host "$label | $state | sampled at $($now.ToString('HH:mm:ss')) UTC | Q to stop"
    }
} finally {
    if ($Preview) {
        Write-Host 'Offline preview stopped.'
    } else {
        if ($queue.Count) { Write-Warning "$($queue.Count) unsent batches discarded on stop." }
        $queue.Clear()
        $session.ended_at = [datetime]::UtcNow.ToString('o')
        try { Send-ArgusBatch @() } catch { Write-Warning 'Could not confirm session closure.' }
        $identity = $null
        Write-Host "Reporting stopped. Revoke $label in Settings > PCs."
    }
}
