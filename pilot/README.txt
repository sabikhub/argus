Argus V1 | Attended Windows pilot

From the pilot folder in the Git checkout, open Sign-off.html locally in Edge or Chrome. Record your
observations and export the JSON before closing the page. No results are sent
automatically. Share only the results JSON, never tokens or device keys.

Use an authorized test PC and a visible, interactive PowerShell console in
this folder. No administrator privileges are required. Respect script signing
policy. If execution is blocked, record Blocked and ask IT for a signed copy.

Run these separately.

.\Start-ArgusPilot.ps1 -SelfTest
.\Start-ArgusPilot.ps1 -Preview -Minutes 3

The first checks message formatting and timing logic. The preview uses only
time since input on this PC. Type START, wait 75 seconds, move the mouse,
wait 12 seconds, then press Q with the console focused.

Optional live test
Use a trusted HTTPS staging server running the current Argus changes.
Use a dedicated test company with an available seat and a test employee.
Choose an idle threshold shorter than the run, ideally 60 seconds. In Settings
create a single-use enrolment token after confirming participant notice.
Replace the example origin below with your own. Never paste a token into
the command line.

.\Start-ArgusPilot.ps1 -Server https://staging.example.org -Minutes 10

Type START and enter the token at the masked prompt. Map the displayed
PILOT account under Windows accounts to your test employee. Refresh Overview
after each transition. Use another device for the dashboard during idle.
The script sends a random label, version, UTC times, fixed app label and
estimated active/idle intervals every ten seconds. Ordinary server access
logs may record the network address. A network error ends the test. No
offline retries or persistent credentials are provided by this timer.
Press Q to close the session. Revoke the pilot PC under Settings even if the
test failed. Revocation leaves the historical test records on the server.
This kit is unsigned and does not install the Windows agent or an extension.
