# Attended protection check

Use one company-owned Windows PC with a participating user. Sign in to the
Argus pilot dashboard as an administrator and open **Protection**. Use a
distinct PC label. Enter real authorized Sheet URLs or IDs, plus individual
approved email addresses. Matching ignores case and otherwise uses the exact
address. An empty approval list flags all observed recipients. Leaving the
Sheet list blank gives a USB-only check. Review the copy setting with the
participant. Create one private code per PC and use it for both checks.

Anyone with the code can submit reports for that label and read the policy
until expiry or revocation. This is an assigned label, not identity verification.
Codes expire after the chosen interval (30 minutes to eight hours). Lists are snapshots. Revoke and start a new
check to change them. Keep the code out of messages, screenshots and logs.

## One Windows run

From the repository root in Windows PowerShell run

    .\pilot\Protect-Usb.ps1 -Mode SelfTest
    .\pilot\Protect-Usb.ps1

Enter the code at the masked prompt. Leave the window open. Reload the
existing unpacked extension under chrome://extensions or edge://extensions.
If installing for the first time, load the pilot/sheets directory unpacked.
Review the Argus server permission. Open a protected Sheet, click the extension,
enter the same code and agree to start. Check that the protection banner appears.

* Open Share and cancel. Use **Check and report** in the popup with authorized
  addresses, including a real address outside the approved list, without sending
  an invitation. Only test Send when the owner has approved the actual share.
* With copy blocking enabled try Ctrl+C on a non-sensitive cell. Confirm the
  banner and review record. Do not paste sensitive information anywhere.
* Connect and disconnect an authorized USB drive. Check the admin's Protection
  count, which polls every 15 seconds. Refresh the activity table, verify the
  PC label, actions and review queue, then select a decision and save the review. Reopen to return it to the queue.
* Stop the banner, press Q in PowerShell and revoke the code. Reports already
  received remain visible. No automatic deletion is configured in this pilot.

## Removable disk writes

Watching USB leaves policy unchanged. On standalone PCs only, an authorized
IT administrator can use an elevated Windows PowerShell session to configure
the Windows **Removable Disks – Deny write access** machine policy for all users.
Use the organization's policy manager instead on centrally managed systems.
The setting persists after the attended check. Check with IT before undoing
if management policy has changed.

    .\pilot\Protect-Usb.ps1 -Mode Status
    .\pilot\Protect-Usb.ps1 -Mode BlockWrites -Confirm

Reconnect the disk or restart Windows. Verify read access and denial of a
non-confidential write on a spare authorized drive. Check effective behavior
on each target Windows edition and device type. To remove an Argus-created
setting only, run

    .\pilot\Protect-Usb.ps1 -Mode UndoBlock -Confirm

## Coverage

The USB check polls visible USB Plug and Play nodes about every two seconds.
Short connections can be missed, particularly during network delays. Composite
devices may produce several records. Categories are estimates. No serials,
filenames, file contents or transfer evidence are collected. The write policy
covers Windows removable disks. Phones, fixed disks and other USB classes may
remain writable.

The extension only guards the activated tab until stop, navigation, reload,
revocation or expiry. It checks English top-level dialog controls and visible
address attributes for two minutes after Share. Embedded dialogs, menus,
other languages and keyboard submission may be missed. Reported recipients
may include existing collaborators or be incomplete. A Share click, Send
attempt or manual check cannot prove a Google permission change. The local
60-second click test remains available separately.

Copy protection intercepts standard copy/cut events and shortcuts at the
protected source. It covers the entire Sheet, including ordinary selections.
It cannot control other tabs, downloads, screenshots, embedded frames, custom
clipboard APIs or existing clipboard data. It does not inspect the clipboard
or destination. Reports retry in memory with a maximum of 100 queued browser
events and 1,000 accepted events per session. Pending events can be lost on
stop or navigation. The extension does not call Google APIs. [Selected Sheet checks](google/README.md) are separate. There is no WhatsApp inspection or email delivery.
