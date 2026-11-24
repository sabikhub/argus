# Argus agent — safety boundary

Argus is legitimate, employer-deployed Windows monitoring software, built and
operated as a normal managed application. It is **not** covert malware. This file
travels with the code; every crate here (`argus-core` now; `argus-svc`,
`argus-session`, and the MSI installer later) must honor it.

## The agent MUST NOT, and MUST NOT lay groundwork to:
- Conceal its presence. No hidden/system file attributes, no randomized or
  disguised service or process names. The service name, display name, and
  description are fixed and identify the product and the deploying organization.
- Resist the device's own local Administrator. No service DACL (or any other
  mechanism) that denies stop/disable/delete to an administrator. A local
  Administrator can always stop, disable, and uninstall Argus with normal Windows
  tools.
- Suppress OS screen-capture indicators or any other OS signal that monitoring is
  active.
- Evade or disable antivirus/EDR. Argus ships no AV-exclusion commands and no code
  that weakens endpoint protection. It is Authenticode-signed and installed to a
  normal location so it passes reputation checks honestly.

## The agent IS:
- Installed to a normal, non-hidden path (`C:\Program Files\Argus\` or an
  org-chosen path) and listed in "Apps & features" like any managed application.
- Deployed only through legitimate enterprise channels (MSI via Group Policy /
  Intune / MDM, or an authenticated admin install) on organization-owned or
  organization-enrolled devices. No drive-by, bundled, or disguised install.
- Gated for *non-privileged* uninstall by the dashboard uninstall password only;
  a local Administrator never needs it.

## Reliability and monitoring behavior that IS in scope (legitimate):
Enrollment, durable offline queue, batched uploads, activity/idle tracking,
crash-recovery restart signalling, and graceful-shutdown signalling.

## Disclosure
Providing the legally required notice and obtaining consent from monitored staff
is the **deploying customer's** responsibility. Nexity gates confirmation of this
during onboarding. `stealth` reduces day-to-day UI only; it is not concealment.
