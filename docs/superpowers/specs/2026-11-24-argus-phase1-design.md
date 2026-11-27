# Argus — Phase 1 Design (Monitoring Core)

- **Date:** 2026-11-24
- **Product:** Argus, an employee monitoring SaaS by Nexity
- **Domain:** argus.nexityservices.com
- **First customer:** Este Medical, Bangladesh (~10 employees, Windows PCs, one Windows login per person)
- **Roadmap reference:** `/Users/sttrinity/.claude-work/plans/we-want-to-make-smooth-kernighan.md`

## 1. Scope

**Phase 1 is delivered as one release:**
- Windows agent: tracking, screenshots, continuous video, local OCR, keystrokes, tamper protection
- Server: ingest, storage, search, alerts, retention
- Web dashboard: timeline, recordings, screenshots, live view with remote lock/log-off, search, reports, settings
- Three roles: Nexity super-admin, company admin, manager

**Not in Phase 1:**
- macOS/Linux agents
- Browser extension and DLP: Google share detection, upload/AI/email/chat monitoring, USB blocking (Phase 2)
- UEBA, integrations, on-prem (Phase 3)
- HR modules, mobile app, billing (Phase 4)
- WhatsApp/Telegram alerts (Phase 2)

## 2. Decisions

| Topic | Decision |
|---|---|
| Platform | Windows 10/11 only |
| Agent visibility | **Quiet mode**: no tray icon or interactive pop-ups (`stealth=true` per-company, default for Este), so visible mode can be enabled later. This reduces day-to-day UI only — it is **not** concealment: the signed app installs to a fixed, non-hidden GUID-style folder under `ProgramData`, keeps an identifiable service display name and description, shows in Programs and Features, and a local Administrator retains full control. Disclosure to staff is the customer's legal responsibility; Este Medical must add a monitoring clause to its employment/IT policy, and Nexity should require confirmation of notice/consent during onboarding |
| Monitoring window | **Always**: whenever a user is logged in |
| Video | Continuous, 1 fps, 1280 px wide, H.264, 5-min segments, **30-day retention** |
| Other data retention | Screenshots, activity, OCR text, keystrokes: **12 months** |
| Identity | Windows user account (`DOMAIN\user` or local user), mapped to an Employee by the admin |
| Roles | super_admin (Nexity), company_admin, manager (sees only assigned employees) |
| Agent language | Rust |
| Backend | Django 5 + DRF + Channels, PostgreSQL 16, Redis + Celery, SeaweedFS (S3 API), coturn, Caddy, Docker Compose |
| Dashboard | Django templates + HTMX 2 (vendored, no CDN) + hand-written CSS and a little vanilla JS, no Node build. Mobile-responsive on every screen |
| Tenancy | Shared database with a `company_id` foreign key on every table, enforced by a tenant-scoped manager/mixin |

## 3. Architecture

```
Employee PC (Windows)                                 VPS (argus.nexityservices.com)
argus-svc (Windows service, LocalSystem)  --HTTPS-->  Caddy
  watchdog, encrypted queue, uploader      <--WSS-->    ├─ Django API (DRF)  ── PostgreSQL
  config, enrolment, self-update                        ├─ Django Channels (agent + dashboard WS)
      ▲ named pipe                                      ├─ Celery workers + beat ── Redis
argus-session (per user session, hidden)  --WebRTC-->  ├─ SeaweedFS (S3 API) (video, screenshots)
  activity, URL, idle, screenshots,                     └─ coturn (TURN for live view)
  video, OCR, keystrokes
```

**Process model:**
- `argus-svc` runs in session 0 and cannot capture the desktop.
- It launches `argus-session.exe` into every active user session with `WTSQueryUserToken` + `CreateProcessAsUserW`.
- It tracks session changes through `WTSRegisterSessionNotification` / service control `SERVICE_CONTROL_SESSIONCHANGE`.

**Data flow:**
1. The session helper sends captured data to the service over a named pipe. Each message is length-prefixed JSON plus binary blobs.
2. The service writes everything to a local encrypted queue (SQLite + files, AES-256-GCM, key protected with DPAPI machine scope).
3. Uploader:
   - Events go in batches every 30 s to `POST /api/agent/events` (gzip JSON).
   - Each file (screenshot, video segment) uses: `POST /api/agent/upload-url` → PUT to the SeaweedFS (S3 API) presigned URL → `POST /api/agent/upload-done`.
4. A permanent WSS connection `/ws/agent` carries:
   - Heartbeat every 30 s, with a health report
   - Config push
   - Commands: `live_start`, `live_stop`, `lock`, `logoff`, `update`, `screenshot_now`
5. Live view: the dashboard requests it, the server relays WebRTC signalling over WS, and the helper streams H.264 through WebRTC (the `webrtc-rs` crate), with TURN on coturn.

## 4. Agent (Rust)

**Workspace crates:**
- `argus-core`: config, queue, protocol types, crypto
- `argus-svc`: service, watchdog, uploader, WS client, updater
- `argus-session`: capture modules
- `argus-installer`: MSI built with WiX via `cargo-wix`, with the enrolment token embedded

**Capture modules (defaults; all come from server config):**

| Module | Implementation | Default |
|---|---|---|
| Active window | `GetForegroundWindow`, `GetWindowTextW`, process path via `QueryFullProcessImageNameW` | Poll 1 s, emit on change. The agent splits activity events at every batch flush (≤30 s typical) and never sends one longer than 15 min (the server rejects longer ones, `ARGUS_MAX_ACTIVITY_SECONDS = 900`) |
| Browser URL | UI Automation (`IUIAutomation`) reads the address bar of Chrome, Edge, Firefox | On tab or title change |
| Idle | `GetLastInputInfo` | Idle threshold 3 min |
| Input counts | `SetWindowsHookEx` WH_KEYBOARD_LL / WH_MOUSE_LL counts per minute | On |
| Keystrokes | WH_KEYBOARD_LL, translated with `ToUnicodeEx`, grouped by window into blocks (flush on window change or every 60 s). Skipped when the focused control is a password field (UIA `IsPassword`) or the app/URL is on the privacy list | On |
| Screenshots | DXGI Desktop Duplication (shared with the video pipeline), fallback GDI `BitBlt`, chosen for performance and low overhead. Any OS on-screen capture indicator is left in place, not suppressed. All monitors, WebP q70 | Every 5 min + on alert trigger |
| Video | DXGI Desktop Duplication → Media Foundation H.264 encoder (hardware if available), 1 fps, 1280 w, MP4 fragments of 5 min | Continuous |
| OCR | `Windows.Media.Ocr` on each screenshot + 1 video frame / 30 s; only text and bounding boxes are uploaded | On |
| Session events | logon/logoff/lock/unlock/sleep/resume | Always |
| Privacy blanking | Configured app names / URL patterns → grey rectangle over the window in screenshots and video; no OCR or keystrokes there | List empty by default |

**Reliability and integrity** (keep the agent running and detect interference — but the device's own Administrator always stays in control, and the agent does not hide from or fight the OS, its admin, or security software):
- The service runs as LocalSystem with Windows service recovery set to restart on crash (0 s, 5 s, 30 s). Standard service permissions apply; a local Administrator can always stop, disable, or remove it through normal Windows tools.
- The service and its per-session helper watch each other; a helper that crashes is relaunched in under 2 s. This is crash-recovery, not resistance to an administrator stopping it.
- Fixed, identifiable service name, display name, and description that name the product and the deploying organization, so IT can see what it is. The install dir is a fixed, non-hidden GUID-style directory under `ProgramData` (the same for every customer, chosen at build time and not hidden — see `agent/SAFETY.md`), so the path is uninformative without being concealed. Neutral or innocuous binary and service names are allowed, but the agent may not impersonate a Windows component (`dwm.exe`, `svchost.exe`, `lsass.exe`, or similar). No hidden/system attributes, no per-machine randomization.
- Non-privileged uninstall is gated by the dashboard uninstall password (hash in config); a local Administrator can always uninstall without it. This is to stop ordinary users removing a managed app, not to lock out the machine owner.
- The server raises a `device_offline` alert after more than 10 min without a heartbeat. A `graceful_shutdown` message means a normal shutdown; its absence followed by a long gap is surfaced to admins as "possible interference" for follow-up — it is an operational signal, not an automated countermeasure.
- Binaries are Authenticode-signed (certificate to be bought by Nexity).

**Deployment and disclosure** (this is workplace-monitoring software; it must only run where that is lawful and authorized):
- Installed and managed through legitimate enterprise channels the organization controls (MSI via Group Policy / Intune / MDM, or an authenticated admin install), on organization-owned or organization-enrolled devices only. No drive-by, bundled, or disguised installation.
- The MSI identifies the product and publisher and appears in "Apps & features" / Programs and Features like any managed application.
- `stealth` (no tray icon / no interactive notice) is a per-company setting for reducing day-to-day UI, not a mechanism to hide the software's presence; it is the deploying organization's responsibility to provide the legally required notice/consent to monitored staff. The design assumes the customer has obtained that consent; Nexity should gate this in onboarding.

**Updates:**
- The server pushes `update{version,url,sha256,signature}`.
- The service downloads, verifies the Ed25519 signature, and swaps the files through a staged directory.
- It restarts and rolls back if the heartbeat fails within 2 min.

**Budget:**
- CPU under 3% average, memory under 150 MB combined.
- Local queue capped at 2 GB. When full, the oldest video segments are dropped first, then the oldest screenshots. Events are never dropped.

**Antivirus:** the agent does not attempt to evade or disable antivirus or EDR. Because it is Authenticode-signed and installed to a normal location, it should pass reputation checks; if an organization's own security policy requires it, their IT can allow-list the signed binary through their management tooling. Argus does not ship a command to weaken endpoint protection.

## 5. Server

### 5.1 Django apps
- `accounts`: User, roles, 2FA through `django-otp`
- `companies`: Company and its settings
- `devices`: Device, EnrollmentToken, agent auth, agent WS consumer, commands
- `monitoring`: Employee, WindowsAccount, Session, ActivityEvent, Screenshot, VideoSegment, ScreenText, KeystrokeBlock, ProductivityRule, DailySummary
- `alerts`: AlertRule, Alert, notifications (email in Phase 1)
- `live`: WebRTC signalling consumer
- `audit`: AuditLog middleware and helpers
- `dashboard`: views, templates, HTMX partials
- `superadmin`: Nexity console (built inside the `dashboard` app under `/app/superadmin/`, super admins only, no company needed)

### 5.2 Data model (key fields)
- **Company:**
  - `name`, `timezone` (default `Asia/Dhaka`), `plan`, `seat_limit`
  - `stealth` (bool)
  - `video_retention_days=30`, `data_retention_days=365`
  - `capture_config` (JSON)
  - `uninstall_password_hash`
- **User:** email login, `role` ∈ {super_admin, company_admin, manager}, `company` (null for super_admin), `managed_departments` (M2M), `otp_enabled`
- **Department:** `company`, `name`
- **Employee:** `company`, `name`, `department`, `manager` (User), `active`
- **WindowsAccount:** `company`, `sid`, `username`, `domain`, `employee` (nullable until mapped)
- **Device:**
  - `company`, `hostname`, `os_version`, `agent_version`
  - `key_hash`, `last_seen`, `status`, `health` (JSON), `revoked`
- **EnrollmentToken:** `company`, `token_hash`, `expires_at`, `max_uses`, `uses`, `revoked`
- **Session:** `device`, `windows_account`, `started_at`, `ended_at`
- **ActivityEvent:**
  - `session`, `employee`, `start`, `end`, `app`, `title`, `url`, `domain`, `idle` (bool)
  - (no partitioning: unique event_id must stay global; retention uses batched deletes)
  - Index on (`employee`, `start`) and (`company`, `start`)
  - At most 15 min long (`ARGUS_MAX_ACTIVITY_SECONDS`), so every "overlaps [A, B)" query also bounds `start >= A − 15 min`
- **Screenshot:** `session`, `employee`, `taken_at`, `monitor`, `object_key`, `size`, `trigger`, `thumb_key` (320 px WebP for the gallery, blank until made)
- **VideoSegment:** `session`, `employee`, `start`, `end`, `monitor`, `object_key`, `size`, `thumb_key`
- **ScreenText:**
  - `employee`, `captured_at`, `source` (screenshot / video frame), `ref_id`, `text`
  - `tsv` (tsvector, `simple` config so Bangla and English both tokenise), GIN index
- **KeystrokeBlock:** `employee`, `start`, `end`, `app`, `title`, `url`, `text`, `tsv`, GIN index
- **TamperEvent:** `employee`, `at`, `kind` (service_stop_attempt / helper_killed / uninstall_attempt / clock_changed / capture_blocked / config_tampered / other), `details`, `received_at`. Sent by the agent as event type "tamper"; `at` must be within the backlog and clock-skew window, and retention purges by `received_at`.
- **ProductivityRule:** `company`, `department` (nullable), `match_type` (app / domain), `pattern`, `category` (productive / unproductive / neutral)
- **DailySummary:** `employee`, `date`, `productive_s`, `unproductive_s`, `neutral_s`, `idle_s`, `first_activity`, `last_activity`, `top_apps` (JSON)
- **AlertRule:**
  - `company`, `type` ∈ {device_offline, tamper, unproductive_over, keyword_screen, keyword_keys}
  - `params` (JSON), `severity`, `notify_emails`, `active`
- **Alert:**
  - `company`, `rule`, `employee`, `device`, `session` (source Windows session, so remapping a Windows account re-attributes `employee`), `created_at`, `occurred_at`, `details`, `evidence_screenshot`, `acknowledged_by`, `acknowledged_at`
  - `dedupe_key`, unique per company, names the condition, not the row: keyword and tamper alerts once per rule, session (and tamper kind) and 15-minute bucket; offline once per outage; unproductive once per employee per day. Re-evaluation never duplicates.
  - `notified_at`, `notify_attempts` (email retried up to 10 attempts within 24 h)
- **AuditLog:** `company`, `user`, `action`, `target`, `ip`, `at`, `extra` (JSON). Append-only (read-only admin); `company` and `user` are SET_NULL so the trail survives deletions

**Tenant isolation:**
- Every tenant model inherits `TenantModel` with a `company` FK.
- Its default manager `TenantManager.for_user(user)` scopes the query.
- Managers are further scoped to employees in their departments.
- DRF permission classes and view mixins enforce this.
- A test suite asserts cross-tenant access returns 404.

### 5.3 API
**Agent** (auth header `Authorization: Device <device_id>:<hex HMAC-SHA256(device_key, METHOD\nPATH\nTIMESTAMP\nhex SHA256(body))>` + `X-Timestamp` unix seconds, ±5 min skew; `device_key = HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id)`, derived not stored; batches are plain JSON, gzip deferred):

| Endpoint | Purpose |
|---|---|
| `POST /api/agent/enroll` | `{token, hostname, os}` → `{device_id, device_key, config}` |
| `POST /api/agent/events` | Batch of activity / session / keystroke / ocr / tamper / health events. Idempotent by client `event_id` (UUIDv7). Optional `health` object (≤ 16 KB) stored on the Device. Agent requirement: the agent splits activity events at every batch flush (≤30 s typical) and never sends one longer than 15 min; a longer one rejects the batch (400) |
| `POST /api/agent/upload-url` | `{kind, start, end, size, sha256}` → presigned PUT (10 min) |
| `POST /api/agent/upload-done` | Creates the Screenshot/VideoSegment row. Idempotent per capture (session, start time, monitor) |
| `GET /api/agent/config` | Current config: the defaults with the company's `capture_config` changes on top, plus `stealth`, `timezone` and `uninstall_password_hash` (Django `pbkdf2_sha256$<iterations>$<salt>$<hash>`, blank when unset) so the agent can check an uninstall password offline |
| `WS /ws/agent` | Heartbeat, config push, commands, WebRTC signalling |

`S3_PUBLIC_ENDPOINT_URL` must be reachable by agents, and any reverse proxy in front of the S3 gateway must preserve the Host header and path, because presigned SigV4 signatures cover them.

**Dashboard:**
- Session auth plus CSRF, with HTMX endpoints under `/app/…`.
- JSON under `/app/api/v1/…` (session auth, same scoping as the pages): `employees/<id>/recording-events?segment=<pk>` gives the player's event track. Live view comes later.
- `WS /ws/dashboard` for presence and alert push.

### 5.4 Background jobs (Celery beat)
- `rollup_recent` every 10 min: recompute today and yesterday (company-local days) for employees with activity.
- `retention_purge` nightly: delete expired SeaweedFS (S3 API) objects and rows in batches
- `make_video_thumbs` on upload-done (ffmpeg grabs the first frame)
- `make_screenshot_thumb` on upload-done (ffmpeg, 320 px wide WebP at `<key>.thumb.webp`); `sweep_missing_thumbs` hourly re-queues missing video and screenshot thumbnails
- `evaluate_ingested` queued after each ingest commit (keyword and tamper rules), plus `evaluate_recent` every 10 min as a safety net
- `check_offline` every 2 min: only while a session is open, by default, one alert per outage
- `check_unproductive` every 5 min
- `sweep_unsent_notifications` every 10 min
- `storage_watch` hourly: alert super-admin when the disk is over 85%

### 5.5 Storage estimate (10 employees, always-on)
- Video ≈ 200–300 MB per employee per 8 h, so ≈ 0.4–0.6 GB per employee per day always-on.
- 10 employees × 30 days ≈ 120–160 GB.
- Screenshots, OCR and keystrokes ≈ 5 GB per year.
- **VPS:** 4 vCPU / 8 GB RAM / 250 GB disk, running Ubuntu 24.04.

## 6. Dashboard screens
All screens are mobile-responsive: tables collapse to cards and the sidebar becomes an off-canvas menu.

1. **Overview:** online-now tiles (current app, status), today's productive/idle totals, top apps and domains, recent alerts. Status is online or idle from the newest activity event that ended in the last 5 min, **away** when the device is connected (open session, device online) but no event ended in that time, and offline otherwise. The live part refreshes every 30 s while the tab is visible.
2. **Employees:** list with department filter, status, hours today, productivity %.
3. **Employee detail tabs:**
   - Timeline: day bar coloured by category; a click opens Recordings at that moment (`employees/<id>/seek?at=<unix s>` uses the activity event's session and `video_at`, else the employee's segment covering the moment)
   - Recordings: MP4 segment player (native `<video>`, source `/app/media/video/<pk>`: audited, `no-store`, 300 s presigned URL; first-frame thumbnails at `/app/media/video/<pk>/thumb`, not audited). Event track under the video (click to seek), 1–16× speed, multi-monitor switch at the same moment, prev/next and auto-advance on the same monitor, deep links `?segment=<pk>&t=<s>`. A day's segments are those that start in it
   - Screenshots: gallery of 320 px thumbnails (`?size=thumb`, falls back to the full image until the thumbnail exists) and a full-size lightbox (`?open=1`, audited, `no-store`)
   - Activity: apps and domains with time
   - Keystrokes: blocks grouped into consecutive runs of the same window (app + title + url), with the Search page's query syntax; text shown escaped and wrapped; one audit row per view (date, query)
   - Live: WebRTC view, Lock PC and Log off buttons
4. **Search:** full-text across ScreenText and KeystrokeBlock in the current company, filtered by kind, employee and company-local dates. The newest 50 hits; each shows a thumbnail, the snippet with escaped highlights and a jump-to-video link. One audit row per search.
5. **Reports:** productivity (from DailySummary), apps & websites (ActivityEvent time clipped to the range, summed in SQL) and attendance (first/last activity, active time per day), grouped by employee or department, over a company-local range of up to 92 days (default the last 7). CSV export streamed as UTF-8 with a BOM, every text cell protected against formula injection; PDF export with WeasyPrint (A4 landscape, Noto Sans and Noto Sans Bengali, no external fetches). Each export writes a `report_export` audit row. Admins and managers, scoped as everywhere else.
6. **Alerts:** list (filters, 50 per page, bulk acknowledge), detail (evidence screenshot, recording at the moment, acknowledge) and a rules editor for company admins (fields per rule type from `alerts/params.py`). The sidebar shows the number of open alerts in the viewer's scope.
7. **Settings** (company admins, and super admins working in a company; a manager gets a 404):
   - Productivity rules, company-wide or per department. A change marks every (employee, day) with a summary in the last 31 local days dirty, so `rollup_recent` recalculates them within 10 minutes; older days keep their old classification.
   - Capture & privacy: screenshot interval 60–3600 s, idle threshold 60–1800 s, video on/off, 1–5 fps, width 640–1920, OCR, keystrokes, private apps and URL patterns (one per line, at most 100), stealth. Only keys that differ from `DEFAULT_CAPTURE_CONFIG` are stored; the page shows the effective config.
   - Retention: video 7–90 days, everything else 30–730, video never longer than the rest. Shortening deletes data at the next nightly purge, and the page says so.
   - Uninstall password: at least 10 characters, entered twice, common passwords refused, stored as a PBKDF2 hash and never shown. Every PC holds the hash, so the password must be strong.
   - PCs: hostname, Windows version, agent version, status, last seen, a short health summary; revoke and restore (restore needs a free seat).
   - Enrolment tokens: 1–30 days, 1–200 uses, the raw token shown once with a copy button; list with uses, expiry and state; revoke.
   - Windows-account → employee mapping (unmapped first) through `map_windows_account`.
   - Employees (name, department, manager, active; switching off Active stands in for deleting) and departments (a department with employees cannot be deleted).
   - Users and roles: invite by email link (valid 3 days), company admin or manager with departments, deactivate and reactivate, reset 2FA (removes TOTP and backup-code devices). Nobody demotes, deactivates or resets their own account, and the last active company admin cannot be demoted or deactivated.
   - Audit log: filters (action, user, dates), 50 per page, audited CSV export.
   - Installer download is Plan 8.
8. **Super-admin** (`/app/superadmin/`, super admins only, works with no company chosen): companies (name, time zone from zoneinfo with Asia/Dhaka as default, plan, seat limit, stealth) with seats used (devices not revoked), the first company admin by invite, and server health (media storage and ratio, database size, row counts with planner estimates for big tables, last rollup, PCs online, alert emails unsent after 10 minutes). Agent versions and staged rollout are Plan 7.

UI language is English; strings are wrapped for i18n so Bangla can be added later.

## 7. Security
- TLS everywhere through Caddy and Let's Encrypt. HSTS.
- SeaweedFS stores volume data encrypted (-filer.encryptVolumeData); the bucket is private and objects are served only through 5-min presigned URLs.
- Device keys are derived from a server secret (never stored); revocation via Device.revoked. Enrolment tokens expire (7 days default) and can be revoked.
- 2FA (TOTP) is required for company_admin and super_admin.
- Login rate limit with `django-axes`. Secure, HttpOnly, SameSite=Lax cookies.
- Every view of recordings, live view, keystrokes, search and screenshots is written to the audit log, as are sign-in, sign-out, 2FA setup, rejected 2FA codes and super-admin company switches. `login` is written only when sign-in is complete (after the second factor, or after the password for a manager without one); `password_ok` records a password accepted while the second factor is still pending. Each full-size screenshot open is audited; gallery thumbnails are covered by the one audit row per viewed day.
- Audit actions for the data screens: `video_view` (each playback; one row per viewer and segment per minute, because browsers can fetch one video URL more than once), `keystrokes_view` (each page view, with date and query), `search` (query, filters, result count), `alert_ack` (one row per alert acknowledged), `alert_rule_change` (create, update, toggle, delete, with the new values).
- Audit actions for the admin screens: `report_export` (reports and the audit log, with format, filters and row count), `settings_change` (with a `section`: productivity_rules, capture, retention, uninstall_password, employees, departments; before and after values, never the uninstall password), `user_invite`, `user_change`, `otp_reset`, `device_revoke`, `token_issue` and `token_revoke` (never the raw token), `windows_account_map` (before and after employee), `password_change`, `password_reset_request`, `password_set`, `company_change`.
- Passwords: invitations and "forgot your password?" use Django's `PasswordResetTokenGenerator` (valid 3 days, once, links built from `ARGUS_PUBLIC_BASE_URL`). The forgot form is limited to 5 requests per hour per IP and 5 per hour per email (django-axes does not cover it) and answers the same way whether or not the email exists.
- The uninstall password hash reaches every PC so it can be checked offline. An attacker with admin rights on a PC can try passwords against it offline; PBKDF2 makes each guess slow, so the dashboard requires 10+ characters and refuses common passwords.
- Sign-in emails are case-insensitive (stored lower case, unique on `lower(email)`, lockouts keyed on the lower-cased email).
- Dashboard responses under `/app/` are sent `Cache-Control: no-cache, no-store, must-revalidate, private` (the media redirect sets its own), and htmx's history cache is off.
- Client IPs (audit and login throttling) come from REMOTE_ADDR; X-Forwarded-For is trusted only from `ARGUS_TRUSTED_PROXIES` (Caddy). The list is parsed at startup; a malformed entry stops the process with `ImproperlyConfigured`.
- The Django admin requires the same verified second factor as the dashboard (`OTPAdminSite`).
- Nightly `pg_dump` to off-server object storage (Backblaze B2), using a script the user runs on the VPS.

## 8. Error handling
- **Agent offline:** data is queued locally, with exponential back-off retry (1 s → 5 min cap).
- **Queue full:** drop the oldest video, then screenshots. Never drop events.
- **Capture or encoder failure:** log it to health, fall back to screenshot-only, retry the encoder every 10 min.
- **Helper crash:** relaunched by the service. Crash count goes in health.
- **Duplicate uploads:** the server de-duplicates media by capture identity (session, start time, monitor) and events by event_id.
- **Server side:** Celery retries (3×, back-off). Storage over 85% raises a super-admin alert. Failed live-view connections fall back to TURN-only.

## 9. Testing
- **Agent:**
  - Unit tests for queue, batching, protocol, config and crypto (`cargo test`)
  - Integration tests on Windows for each capture module (produces output, respects the privacy list)
  - Manual matrix on Windows 10 and 11 VMs:
    - install, reboot, multi-user switch
    - kill the helper, try to stop the service as a normal user
    - network cut for 1 h
    - uninstall with and without the password
    - CPU and memory over 8 h
- **Server:** pytest + pytest-django:
  - API auth (HMAC, timestamp skew)
  - tenant isolation
  - manager scoping
  - upload flow against SeaweedFS (S3 API) in Docker
  - rollups, retention, alerts, search
- **End-to-end:** a Windows VM enrolled against a staging VPS for 24 h. Verify timeline, video playback, search hit, live view, lock, offline alert and the email alert.

## 10. Deliverables and prerequisites
**Deliverables:**
- `server/`: Django project, `docker-compose.yml`, `Caddyfile`, `.env.example`, deploy and backup scripts
- `agent/`: Rust workspace and MSI build script

**Prerequisites from Nexity:**
- VPS (Ubuntu 24.04, 4 vCPU / 8 GB / 250 GB)
- DNS A record for `argus.nexityservices.com`
- Authenticode code-signing certificate
- SMTP credentials (e.g. Brevo)
- Backblaze B2 bucket for backups
