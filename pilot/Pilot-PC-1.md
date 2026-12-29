# Argus • Pilot PC 1

[Open the dashboard](https://argus.nexityservices.com/app/) · [Open Protection](https://argus.nexityservices.com/app/protection)

Allow 15 minutes with one administrator and one participating Windows user.
Use a company PC, Windows PowerShell, Git and a company-approved Chrome or Edge profile.
The administrator can follow along on a second screen. Checks default to 30 minutes. For an extended test select up to eight hours.
No background installation or disk policy change is required.

## Prepare the PC before creating codes

For a **new PC**, open Windows PowerShell and run this once. It checks out only the pilot folder and top-level files.

```powershell
Set-Location $HOME
git clone --depth 1 --filter=blob:none --sparse --branch master https://github.com/sabikhub/argus.git ArgusPilot
Set-Location .\ArgusPilot
git sparse-checkout set pilot
```

For an **existing checkout**, open Windows PowerShell in the repository root and run
`git pull --ff-only origin master` instead.

Run `.\pilot\Start-PilotPC1.ps1 -SelfTest` and note the printed Sheets folder.
If script execution or browser developer mode is restricted, have your IT administrator review the files and authorize the pilot.
In `chrome://extensions` or `edge://extensions`, use **Load unpacked** in developer mode and choose that Sheets folder.
If already loaded, reload Argus and refresh the Sheet. Sign in to the dashboard with the client administrator account and complete two-factor setup.

## Administrator checklist

Explain the data below to the participant. Confirm they agree and decide how long to keep the reports before starting. The pilot keeps received records after a session and has no scheduled deletion. Use an approved, non-sensitive Sheet. Never send passwords or codes in feedback.

1. [Add the participating employee](https://argus.nexityservices.com/app/settings/employees). Confirm [PCs](https://argus.nexityservices.com/app/settings/devices) shows an available seat.
2. [Create an enrolment token](https://argus.nexityservices.com/app/settings/tokens) after confirming notice. Keep the page open. This token works once for the activity timer.
3. In another tab open [Protection](https://argus.nexityservices.com/app/protection). Label the PC **Pilot PC 1**, enter the approved Sheet URL and exact approved emails, enable copy blocking and create a private code. Use this same code for USB and Sheets. It grants access to the approved list and Sheet IDs until expiry or revocation.

4. If [Google project setup](google/README.md) is complete, save the code privately, select **Connect Google and select a Sheet** and choose that same Sheet before starting the extension. Confirm whether the dashboard shows events or snapshots only. The Google check can run while the dashboard is closed. Revoking the code ends it.

## Run one combined check

```powershell
.\pilot\Start-PilotPC1.ps1
```

For an extended test select **8 hours** when issuing the protection code and run
`.\pilot\Start-PilotPC1.ps1 -Minutes 480` instead. Allow the same duration for both parts.
The protection code starts counting down when issued. The activity timer starts at enrolment.
The USB window and extension prompt separately for extended checks.

Type **OPEN**. Enter the protection code in the new USB window. Return to the original window, type **START** and enter the enrolment token. Once the timer reports, map its random **PILOT-** label to the participant under [Windows accounts](https://argus.nexityservices.com/app/settings/windows-accounts). On the protected Sheet, click Argus, enter the protection code and select **Agree and start protection**. Look for the banner. In Protection, check the Sheets and USB indicators after 15 seconds.
Both should show **Connected** with the new scripts and extension 1.3.0. A gap over 90 seconds
changes the affected indicator to **No recent contact**. This can happen when a tab sleeps
or a check stops. A heartbeat alone cannot prove the extension is installed on every profile.

| Check | Action | Expected result |
|---|---|---|
| Activity | Leave the PC untouched for 75 seconds, then move the mouse and wait 15 seconds. | Active, idle and active again. Refresh Overview and check the employee timeline. |
| Sharing | Open Share and cancel. In Argus use **Check and report** with a listed address and a real unlisted address approved for this check. No invitation is needed. | Protection logs the Share click and manual check. The unlisted address needs review. |
| Copy | Try Ctrl+C on a non-sensitive cell in the protected tab. | The banner warns and the attempt appears in Protection. |
| USB | Insert an approved USB drive, wait 10 seconds, safely eject it and unplug it. | Protection shows device category, connection and removal. |
| Google access | With owner authorization, share the selected non-sensitive Sheet with a permitted test account outside the list, confirm the new record, then remove access within ten minutes. | Google permissions shows the new access and removal. Verify the source says event if testing Pub/Sub. Snapshots alone can miss short changes. |
| Recovery | During a longer session disconnect networking for five minutes, stay at the PC, then reconnect while the timer is running. | Pending activity drains without duplicate intervals. Check that both protection indicators recover. |
| Review | Filter by PC, Sheet, day or action. Save a decision on a pending item. | The pending count drops. Reopen the item to return it to the queue. |

**During an interruption** the activity timer keeps up to 360 batches for one hour in memory. Keep the console open to retry. Stopping discards any outstanding batches.

**Quick removal** flags a send attempt followed by a removal attempt received within ten minutes for the same PC code and Sheet. This is based on arrival times. Network delays can affect the result and the recipients may differ. Review the evidence before choosing Permission check, Authorized or Unauthorized.

**What the records mean.** The timer estimates activity from time since input. The protection label is assigned by the administrator. Argus records Sheet IDs, visible recipient emails, sharing and copy attempts and USB categories. It does not collect clipboard contents, USB serial numbers or files. Google dialogs can hide recipients. A click or manual check cannot prove access changed. Protection covers standard copy and cut actions in the activated tab until navigation, reload or stop. USB events cannot prove file transfers. WhatsApp is outside this pilot. Google permission verification requires the separate company setup below.

## Finish and report

Press **Q** in each console and stop the Sheet banner. Revoke the code under Protection and the timer PC under Settings → PCs to free the seat. Sign out on shared computers. Remove the unpacked extension when testing ends. The optional [disk write restriction](Protection.md) is a separate IT decision that affects all users and persists after the test.

Send the pass or fail result for each row, the time and the browser used. Include only redacted error text. Keep names, Sheet links, addresses and codes private.
