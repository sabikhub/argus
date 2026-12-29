# Argus Attended for Windows

The x64 Windows 10 (build 19041 or newer) and Windows 11 app uses .NET
Framework 4.8. It opens a visible timer and begins only after consent,
a single-use token and Start. No service, scheduled task or startup entry is
installed. The server receives a random session label, timestamps and
estimated active/idle intervals. An administrator can map the label to a person.
The app never reads screen contents, typed text, app names or URLs.

## Internal Windows check

From the Git checkout, use Windows PowerShell with a policy that permits
these reviewed scripts.

    .\pilot\windows\Build.ps1 -Launch

This compiles from source and runs local checks before opening the app.
The self-test uses a simulated HTTP handler and reads the Windows idle timer
once. It does not enroll. The SDK is optional for this local build. A missing
SDK skips packaging. Build outputs go in a new subdirectory of out.
Do not distribute unsigned outputs to customers.

Use the same attended dashboard as the PowerShell timer. Revoke an old pilot
label first to release its seat. Confirm notice and create a fresh token in
Settings. Paste it only into the app. Map the displayed label under Windows
accounts. No previous token or credentials are stored. The server accepts
the pilot protocol identifier 0.1.0-pilot. The title bar shows the app build.

After 60 seconds without input the next ten-second sample shows idle.
A network failure keeps up to 360 batches for one hour in memory.
Reconnect within this window to retry with the original event IDs. Enrollment
itself is never automatically repeated. Stop halts sampling and attempts
one closing message. An in-flight request may finish. Unsent batches and
the partial final ten-second interval are not sent after stopping.
If closure is unconfirmed, revoke the label on the dashboard. The timer
defaults to 30 minutes and ends at the selected duration (up to eight hours). Revoke after every session.

## Signed release and updates

Use the Windows SDK and a trusted code-signing certificate with its private
key available through the signing provider in CurrentUser\\My. Keep all
private keys outside this repository. Use the provider's HTTPS RFC 3161
timestamp URL. In an isolated test account with no prior installation run

    .\pilot\windows\Test-Release.ps1 -CertificateThumbprint $thumbprint -TimestampUrl $timestamp

This signs two builds, verifies the signer, installs the first, upgrades to
the second, runs offline checks on each installed binary and removes the
test app. It does not test a hosted update feed.

Build a production release with a higher version and the approved publisher.

    .\pilot\windows\Build.ps1 -Version 1.1.0.0 -RequirePackage -CertificateThumbprint $thumbprint -TimestampUrl $timestamp -UpdateFolder $httpsDirectory

Supply an HTTPS directory ending in a slash. Publish the signed versioned
MSIX first, then ArgusAttended.appinstaller in that directory. Use the
.appinstaller file for installation so Windows checks the feed on launch
and prompts before updating. Keep the same package name and publisher.
Verify a signed version increase from a staging feed before rollout.
Windows Settings > Apps > Installed apps > Argus Attended > Uninstall
removes the app. Removing a package does not delete the dashboard history.
