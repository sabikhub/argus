# Argus Attended for Windows

The x64 Windows 10 (build 19041 or newer) and Windows 11 app uses .NET
Framework 4.8. The standalone app runs visibly while the participant agrees.
It installs no service or startup entry. Use the checked ArgusAttended.exe
on an internal pilot PC. The unsigned build is for internal evaluation.

1. Click **Connect to Argus**. On this PC, sign in as administrator with 2FA.
   Verify the matching value, select an employee, review USB and Sheets settings
   and approve. If the single pilot seat is occupied, review PCs and revoke only
   an obsolete test device. Sign out of the dashboard on a shared PC.
2. Check the assignment in the app, choose a duration, consent and start.
   The app saves the device credential under the current Windows user's DPAPI
   protection. Later sessions use this pairing. Forget removes it locally.
   Revoke the PC in the dashboard to end server access.
3. Optional browser setup once per profile. Click **Sheets extension folder**.
   Use Load unpacked on the Chrome or Edge extensions page in developer mode
   with that folder, if permitted by IT. Disable any older duplicate Argus
   extension. Click **Connect Sheets** in the app using that default browser.
   The one-use handoff expires after 60 seconds. On the selected Sheet, open
   the extension, check the company and PC and agree to start for that tab.
4. **Run all checks** tests local timer and USB access plus server connectivity
   when paired. Exercise actual USB insertion/removal, sharing and copy on an
   approved test Sheet separately. Review Protection in the dashboard.
   Google permission checks still require separate Google authorization.
5. Stop in the app and in the Sheet banner. Reopen the app to start again.
   If closure failed, end the check in Protection before starting again.

## Internal Windows check

From the Git checkout, use Windows PowerShell with a policy that permits
these reviewed scripts.

    .\pilot\windows\Build.ps1 -Launch

This compiles from source and runs local checks before opening the app.
The self-test uses a simulated HTTP handler and reads the Windows idle timer
once. It does not enroll. The SDK is optional for this local build. A missing
SDK skips packaging. Build outputs go in a new subdirectory of out.
Do not distribute unsigned outputs to customers.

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
