# Argus agent — safety boundary

Argus is legitimate, employer-deployed Windows monitoring software, built and
operated as a normal managed application. It is **not** covert malware. This file
travels with the code; every crate here (`argus-core` now; `argus-svc`,
`argus-session`, and the MSI installer later) must honor it.

Argus deliberately takes the *quieter-product* position of a commercial
monitoring suite (the "standard agent" tier of products such as Teramind): the
tray icon and daily UI are suppressed by company setting, and the install location
and binary names are neutral. It stops there. It does not make itself unremovable,
it does not hide from the OS or the machine's administrator, and it does not
weaken endpoint protection.

## The agent MUST NOT, and MUST NOT lay groundwork to:
- **Hide with file-system trickery.** No hidden or system attributes, no
  randomized per-machine folder names, no radar-evading obfuscation. The install
  folder is a fixed GUID-style directory (the same value in every build, like a
  product ID), so the path is uninformative but not concealed and not unique per
  machine.
- **Masquerade.** Neutral or innocuous binary and service *names* are allowed
  (`svc.exe`, `wdmh.exe`, etc.). Impersonating a specific Windows component is
  not: no `dwm.exe`, `svchost.exe`, `lsass.exe`, `winlogon.exe`, or similar names
  that claim to be part of Windows. Whatever the file names, the service
  **display name and description** identify the product and the deploying
  organization.
- **Resist the device's own local Administrator.** Standard service permissions
  apply. No service DACL and no other mechanism may deny stop/disable/delete to a
  local Administrator. A local Administrator can always stop, disable, and
  uninstall Argus with normal Windows tools.
- **Suppress OS screen-capture indicators** or any other OS signal that monitoring
  is active.
- **Evade or disable antivirus/EDR.** Argus ships no AV-exclusion commands and no
  code that touches Defender or any third-party endpoint protection. Exclusions
  are the deploying organization's decision, applied by *their* IT through their
  own management console from documentation Argus publishes; the agent never adds
  them. The agent is Authenticode-signed (see `docs/AV-EXCLUSIONS.md` once written).

## The agent IS:
- Installed to a fixed, non-hidden GUID-style directory under `ProgramData` (for
  example `C:\ProgramData\{ARGUS-INSTALL-GUID}\`), the same directory for every
  customer, selected at build time. It is **not** given hidden or system
  attributes, and the MSI appears in "Apps & features" / Programs and Features
  under the product and publisher name like any managed application.
- Deployed only through legitimate enterprise channels (MSI via Group Policy /
  Intune / MDM, or an authenticated admin install) on organization-owned or
  organization-enrolled devices. No drive-by, bundled, or disguised install.
- Free of a tray icon and interactive pop-ups when the company's `stealth` setting
  is on. That setting reduces day-to-day UI; it does not conceal the software's
  presence, and it can be switched off to show the normal UI.
- Gated for *non-privileged* uninstall by the dashboard uninstall password only;
  a local Administrator never needs it.

## Reliability and monitoring behavior that IS in scope (legitimate):
Enrollment, durable offline queue, batched uploads, activity/idle tracking,
crash-recovery restart signalling, and graceful-shutdown signalling.

## Disclosure
Providing the legally required notice and obtaining consent from monitored staff
is the **deploying customer's** responsibility. Nexity gates confirmation of this
during onboarding. `stealth` reduces day-to-day UI only; it is not concealment.
