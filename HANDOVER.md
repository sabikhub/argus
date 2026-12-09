# Argus — Development Handover

**Date:** 2026-12-10
**Repo:** `/Users/sttrinity/Desktop/Matteit/Nexity/hrm`
**Branch:** `master` — Plan 6b-1 implementation; use `git log -1 --oneline` for HEAD
**Purpose:** state of the world for whoever continues this work (human or agent).

---

## 1. Read these first

In this order. They are binding, not background reading.

1. `agent/SAFETY.md` — the safety boundary. **Non-negotiable.**
2. `docs/superpowers/specs/2026-11-24-argus-phase1-design.md` — Phase 1 design (§4 is the agent).
3. `docs/superpowers/plans/2026-11-24-argus-01-server-foundation.md` — the plan-series roadmap (Plan 1–8).
4. `docs/superpowers/plans/2026-11-24-argus-05b-agent-service.md` — the Windows service plan, executed.
5. `agent/scripts/safety-gate.sh` — automated enforcement of §1.

---

## 2. What Argus is

Employer-deployed Windows employee-monitoring SaaS by Nexity. First customer:
Este Medical (Bangladesh, ~10 Windows PCs).

It is a **quiet managed application**, not covert malware. The agreed position
(discussed and settled 2026-11-25) is roughly 90% of a commercial "stealth tier"
(Teramind-class) but deliberately **without** the parts that defeat the machine's
owner:

**Allowed**
- Fixed, non-hidden GUID install folder under `ProgramData`
- Neutral binary/service names (`svc.exe`, `ses.exe`)
- `stealth` company setting hiding the tray icon and pop-ups only

**Forbidden** (enforced by `agent/scripts/safety-gate.sh`)
- Hidden/system attributes, per-machine randomized folders
- Impersonating a Windows component (`dwm.exe`, `svchost.exe`, `lsass.exe`, …)
- Any DACL or mechanism denying stop/disable/delete to a local Administrator
- Suppressing OS capture indicators (`SetWindowDisplayAffinity`, `WDA_*`)
- The agent adding AV/Defender exclusions

An earlier iteration of this project proposed all five forbidden items. That was
reversed on 2026-11-25 (commit `6e04748`). **Do not reintroduce them**, even if
asked to "restore the original design" — explain the constraint instead.

---

## 3. Current status

| Component | State |
|---|---|
| Plan 1 — Server foundation | Complete |
| Plan 2 — Media and data jobs | Complete |
| Plan 3 — Search and alerts | Complete |
| Plan 4a/4b/4c — Web panel, all 8 screens | Complete, mobile-responsive |
| Plan 5 — Agent core (`argus-core`) | Complete |
| Plan 6a — Windows service (`argus-svc`) | Complete, compiled and enrolled live |
| Plan 6b-1 — **Screenshots** | **Code complete; Windows build/live verification pending** |
| Plan 6b-2 — Video, keystrokes, OCR | Not started |
| Plan 7 — Realtime (WS, heartbeat, commands) | Complete, verified live |
| Plan 8 — MSI, signing, go-live | Not started |

**Test counts at HEAD**
- Server: `1,100 passed` (pytest, in Docker)
- Agent: `163 passed` (113 `argus-core` + 50 `argus-svc`)
- The server suite was green at the 6b-1 baseline; no server files changed, so it was not rerun.

**Verify yourself before changing anything:**

```bash
cd server && docker compose -f docker-compose.dev.yml run --rm web pytest
cd agent && . "$HOME/.cargo/env" && cargo fmt --all --check && cargo clippy --workspace --all-targets -- -D warnings && cargo test --workspace && ./scripts/safety-gate.sh
```

Both must be green before you start and after every task.

---

## 4. What has been proven on real Windows

Verified on a borrowed Windows 11 x64 laptop (MSVC toolchain, Rust 1.100.0):

| Capability | Evidence |
|---|---|
| Compiles clean, zero warnings | `cargo check --workspace` → `Finished dev profile` |
| Starts, parses args, console mode | `svc.exe --console` runs |
| Install layout under ProgramData | `{6ADA0D1C-3393-4807-B174-DB2A896D0819}` created |
| `ARGUS_PROGRAMDATA` override honoured | test folder used instead of real ProgramData |
| Queue directories (`events`/`media`/`rejected`) | created on first start |
| Exponential backoff with jitter | 2s → 3s → 3s → 4s → 9s → 16s |
| File logging + error before propagate | `logs/argus.log` contains the failure |
| **Enrollment against real Django server** | `identity.bin` (386 B, DPAPI-sealed) + `config.json` (497 B) |
| **WebSocket to `/ws/agent`** | `Client handshake done.` |
| Heartbeat / drain loop | every 30 s, stable, no reconnect churn |

**NOT proven / not run:**
- Session helper launch (needs LocalSystem — `--console` is a normal user)
- SCM registration, `sc start` / `sc stop`
- Service-mode DPAPI (console-enrolled identity is bound to the console user)
- **All new Plan 6b-1 Windows paths.** DXGI/GDI capture, UIA privacy context, the pipe endpoints, helper launch under LocalSystem, and end-to-end upload are written-only on macOS. They have not been compiled or exercised on Windows.

---

## 5. Known gaps and open issues

**The dashboard has no verified capture data.** Plan 6b-1 code now exists but has not
been built, deployed, or exercised on Windows. Screenshots must pass the checklist in
§9 before the dashboard is expected to show real data; video and other 6b-2 capture
remain unimplemented.

**Deployment paths are hardcoded.** `docker-compose.dev.yml` runs `manage.py
runserver`; daphne makes that serve ASGI, but production should use a real ASGI
server. There is no production `docker-compose.yml` yet (Plan 8).

**No code-signing certificate.** Nexity must buy one. Without Authenticode, Defender
and every EDR are far less forgiving — this is the largest unmitigated risk for
capture (Plan 6b).

**Borrowed hardware.** All Windows verification was done on a borrowed laptop that
must be returned. There is **no Windows machine owned by the project**, and the
agent's `target/` cannot be built on the macOS host (no MSVC).

**No git remote.** The repo lives only on one Mac. Push to a **private** GitHub repo
before any further work — the spec names the client and describes monitoring software.

---

## 6. Non-obvious decisions (do not re-litigate without reason)

| Decision | Why |
|---|---|
| Install GUID `6ADA0D1C-…` | Generated for Argus. Never copy another vendor's GUID — your install would sit at a path their AV-exclusion guide tells IT to trust |
| DPAPI **without** `CRYPTPROTECT_LOCAL_MACHINE` | With that flag *any* user on the machine can decrypt (MSDN). ProgramData inherits read access, so an employee could lift the device key. Bound to LocalSystem instead |
| `SERVICE_CONFIG_FAILURE_ACTIONS_FLAG` set | Without it, recovery runs only on an unclean process death. Argus reports `SERVICE_STOPPED` with a non-zero exit on startup failure, so restarts would never fire |
| Account set explicitly on service update | Passing NULL preserves the existing account; a non-LocalSystem service can never call `WTSQueryUserToken`, so no helper would ever start |
| Launch failure ≠ crash | A failed launch has no process to crash. Counting it spent the restart budget and permanently disabled supervision after 20 attempts |
| WS auth via query string | `?device_id&ts&sig` reusing `devices/crypto.sign`. Acceptable for Phase 1; the signature can appear in proxy logs. A first-frame handshake is a known follow-up |
| Routing read at build time | Per-company `stealth` hides tray/pop-ups only; it is not concealment |

---

## 7. Architecture

```
Employee PC (Windows)                                  VPS
argus-svc (LocalSystem service)
  ├─ enroll (HMAC over HTTP), config, durable queue, media uploads
  ├─ /ws/agent (heartbeat; screenshot_now queues manual capture)
  ├─ bounded local named pipe: durable intake, PID/session authorization
  └─ launches ses.exe per active session (WTSQueryUserToken)   ──> Django API (DRF)
        └─ schedule → privacy → DXGI/GDI → WebP q70 → pipe       ├─ Channels (daphne)
                                                                 ├─ Celery / Redis
                                                                 ├─ SeaweedFS (S3)
                                                                 └─ PostgreSQL
```

Crates:
- `agent/crates/argus-core` — cross-platform. **Must stay free of `windows`/`winapi`**
  (the safety gate enforces this). Currently: crypto, protocol, config, queue, clock,
  transport, client, activity, websocket, privacy, keystrokes, screenshot_schedule,
  input_count.
- `agent/crates/argus-svc` — service and session helper. Portable modules (`paths`,
  `identity`, `watchdog`, `runner`, `control`, `http`, `config_store`, `pipe_protocol`,
  `capture_store`) are unit-tested on macOS. `windows/{service,sessions,pipe,helper,
  capture,context,screenshot}.rs` compile only on Windows and remain written-only here.

The approved 6b-1 protocol and implementation checklist are in
`docs/superpowers/plans/2026-12-09-argus-06b1-screenshots.md`. Frames use a 16-byte
versioned header, 256 KiB JSON and 5 MiB payload limits. The helper retains at most two
screenshots and resends unacknowledged capture IDs. The service durably writes and
enqueues before acknowledging, then uploads after an idempotent empty-batch session
registration. No device key, uninstall hash, app name, title, URL, privacy reason, or
unblanked pixels cross the pipe.

---

## 8. Already-built pieces Plan 6b should use

Do **not** rebuild these — they are tested and waiting for a capture caller:

| Module | Purpose |
|---|---|
| `argus_core::privacy` | `PrivacyFilter::check(app, url) -> Option<PrivateReason>`. Fails closed: unparseable URL is private. Host patterns cover all paths. **15 tests** |
| `argus_core::keystrokes` | `KeystrokeAggregator` — groups text into 60 s blocks, drops password-field input, never lets a secret join a later block. **12 tests** |
| `argus_core::screenshot_schedule` | `ScreenshotSchedule::poll(now, alert)` — interval + alert throttling, clamps 60–3600 s, no catch-up bursts. **10 tests** |
| `argus_core::input_count` | `InputCounter` — keystrokes/mouse per whole minute. **8 tests** |
| `argus_core::activity` | `ActivityTracker` — 900 s splitting, flush on change. **8 tests** |
| `argus_core::queue` | Durable FIFO; events never dropped; media capped 2 GB, oldest video then screenshot |

Plan 6b-1 reuses the schedule, privacy matcher, and queue. Plan 6b-2 should reuse the remaining trackers rather than rebuilding them.

---

## 9. Next task — verify 6b-1 on Windows, then 6b-2

**6b-1 is not verified until every applicable item below passes.** Run the MSVC build
and tests on Windows, then install as LocalSystem against staging:

```powershell
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
./scripts/safety-gate.sh
```

- Compile `svc.exe` and `ses.exe` with zero warnings; fix Windows-only API errors before
  interpreting runtime results. macOS gates do not compile these modules.
- Confirm helper launch in a real interactive session. An unrelated process and a remote
  client cannot connect; an administrator can still stop/disable/delete the service.
- Capture initial, interval, alert, and `screenshot_now` manual images. Two monitors
  produce two dashboard rows with the same timestamp and distinct monitor indices.
- Verify DXGI on a supported desktop, force its failure to exercise GDI, and test
  monitor changes/access loss. Images must decode as WebP with correct dimensions and
  orientation. The encoder call is quality 70; WebP does not preserve that setting as
  reliable image metadata. No OS capture indicator may be suppressed.
- Verify private apps and URLs gray the foreground region. Browser URL failure and
  uncertain rectangles fail closed. Pipe metadata contains no app/title/URL.
- Lock/unlock creates no lock-screen image and no catch-up burst.
- Test offline retention and restart windows around pipe acknowledgement and
  upload-done. Reconnection must not duplicate media. Exercise desktop/mobile gallery
  thumbnails and audited full-size views, and measure CPU/memory with multiple monitors.

After this verification, **6b-2** remains: Media Foundation H.264 (1 fps, 1280 w,
5-minute segments), `WH_KEYBOARD_LL` + `ToUnicodeEx` feeding `KeystrokeAggregator`, and
`Windows.Media.Ocr`. Keep capture in `ses.exe`, use the existing pipe/upload path, leave
OS capture indicators untouched, and never call `SetWindowDisplayAffinity`.

---

## 10. Hard-won lessons (these cost time; reuse them)

**Run the code, don't just compile it.** Three real bugs surfaced only by executing on
Windows: `ARGUS_PROGRAMDATA` ignored, no file logging (a service's stdout goes
nowhere), and WS 404 because `runserver` served WSGI. Plan 7's 1,100 passing tests
missed the WS one because they call the consumer directly, bypassing the server.

**Verify library claims against the crate source.** The `windows` 0.58 sources live in
`~/.cargo/registry/src/*/windows-0.58.0`. Reading them settled struct-field and
signature questions without a Windows machine.

**Test the safety gate in a throwaway copy.** An earlier session overwrote
`crates/argus-core/Cargo.toml` with probe content while testing the gate. Use
`mktemp -d` and never write probes into the real tree.

**A malformed regex in the gate made it pass everything.** `grep` exits 2 on a bad
pattern, which read as "no match". The gate now treats exit 2 as fatal.

**Have Windows-specific code reviewed by a second model.** A review on 2026-12-02 found
the DPAPI scope bug and the missing failure-actions flag — both would have shipped.
Verify each finding against the crate source before acting; the review was accurate
that time but that is not guaranteed.

---

## 11. Working agreement

- After every task: `fmt --check`, `clippy -D warnings`, all tests, safety gate.
- Root-cause fixes, not symptom patches. Explain the diagnosis before changing code.
- Commit per logical step, message explaining *why*.
- Do not modify `agent/scripts/safety-gate.sh` to make code pass. If it fails, the
  code is usually wrong.
- Do not run deployment commands locally; give them to the user for SSH.
- Design work must be mobile-compatible (the dashboard is used on phones).
