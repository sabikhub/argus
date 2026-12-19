# Argus Plan 6b-1 — Screenshot capture

**Date:** 2026-12-09  
**Baseline:** `master` at `78bec01`; 1,100 server tests and 140 agent tests pass; agent formatting, Clippy, and safety gate pass.  
**Approval gate:** Tasks 2–6 must not start until the named-pipe protocol in §2 is explicitly approved. **Approved by the user on 2026-12-09.**

## 1. Goal and boundaries

Produce one WebP quality-70 image per connected monitor on the existing screenshot schedule, apply the existing privacy filter, and upload through `/api/agent/upload-url` → presigned PUT → `/api/agent/upload-done`.

- `ses.exe` captures in the interactive session. `svc.exe` owns durable storage and all network uploads.
- Reuse `argus_core::screenshot_schedule`, `argus_core::privacy`, `argus_core::queue`, and the existing client/server upload contract. Do not replace them.
- `argus-core` remains cross-platform and free of Windows APIs. Win32, DXGI, GDI, UIA, and WebP encoding code lives in `argus-svc` behind `cfg(windows)`.
- No video, H.264, keystrokes, or OCR.
- Leave OS capture indicators untouched. No display-affinity calls, hidden attributes, anti-admin ACLs, or AV changes.
- Windows-only source is written and API-checked on macOS but must be compiled and exercised by the user on Windows. macOS gates are not evidence that Windows code compiles or captures correctly.

## 2. Named-pipe protocol (approval required)

### 2.1 Transport and identity

The fixed name remains `paths::pipe_name()`. The service creates byte-mode, duplex pipe instances and rejects remote clients. Both ends use `FILE_FLAG_OVERLAPPED` with a completion event per operation: Windows serializes concurrent operations on a synchronous pipe file object, so separate reader/writer threads alone would deadlock. `GetOverlappedResult` waits for completion and `CancelIoEx` remains the shutdown mechanism. An allow-only ACL grants LocalSystem and Administrators full access and the local INTERACTIVE group the access needed to connect. There are no deny ACEs; an administrator retains normal control.

One connection belongs to one helper process and one `client_session_id`. The first frame must be `Hello`. The service uses `GetNamedPipeClientProcessId` and accepts the connection only when that PID is a currently supervised helper and its Windows session matches `Hello.windows_session_id`. This binds frames to the helper the service launched rather than trusting a user-supplied PID or session ID. Any later screenshot naming another session is rejected.

The helper generates one UUIDv7 `client_session_id` for its lifetime and supplies `SessionInfo` (`sid`, `username`, `domain`, `started_at`) in `Hello`. The service persists that session record before sending `Ready`; it does not wait for network access. Before the first media upload it creates the server session with an empty, signed `/api/agent/events` batch. This is required because `/upload-url` returns 409 for an unknown session and a screenshots-only agent has no activity event that would otherwise create it.

### 2.2 Framing

Each frame is a fixed 16-byte header followed by UTF-8 JSON metadata and an optional binary payload. All integers are little-endian.

| Offset | Type | Meaning |
|---|---|---|
| 0 | 4 bytes | Magic `ARGU` |
| 4 | `u16` | Protocol version, initially `1` |
| 6 | `u16` | Message kind |
| 8 | `u32` | Metadata byte length |
| 12 | `u32` | Binary payload byte length |

- Metadata limit: 256 KiB. Payload limit: 5 MiB, matching the server's screenshot limit. Other message kinds have no payload.
- Readers validate magic, version, kind, limits, and expected payload presence before allocating. They then read exact lengths; EOF or invalid JSON is a connection failure, never a partial capture.
- A screenshot payload must be non-empty, have a RIFF/WEBP header, match its declared size and SHA-256, and have `monitor <= 15` (the server contract). No screen pixels are placed in JSON.
- Unknown versions/kinds, frames out of sequence, or malformed metadata receive a bounded `Error` when possible and then close the connection. There is no attempt to resynchronise a corrupt stream.

### 2.3 Messages

| Kind | Direction | Metadata and payload |
|---|---|---|
| `1 Hello` | helper → service | `{session: SessionInfo, windows_session_id}`; no payload |
| `2 Ready` | service → helper | `{capture_config}` after the session record is durable |
| `3 Config` | service → helper | Updated `{capture_config}`; helper rebuilds its existing schedule/filter and rebases the schedule |
| `4 Screenshot` | helper → service | `{capture_id, client_session_id, taken_at, monitor, trigger, width, height, backend, size, sha256}` plus WebP bytes |
| `5 ScreenshotAck` | service → helper | `{capture_id, status: "queued" | "duplicate"}` after durable enqueue |
| `6 CaptureRequest` | service → helper | `{trigger: "alert" | "manual"}`; alert enters `ScreenshotSchedule::poll`, manual requests an immediate extra capture |
| `7 Ping` | service → helper | Empty metadata; liveness check when no screenshot is due |
| `8 Pong` | helper → service | Bounded non-sensitive counters: pipe drops, capture failures, DXGI fallbacks, privacy blanks |
| `9 Error` | either | `{capture_id?, code, retryable, message}`; message is diagnostic only and capped at 512 characters |
| `10 Goodbye` | helper → service | `{ended_at}` on orderly helper shutdown; best effort, never relied on for durability |

`capture_config` contains only `screenshot_interval_s` and `privacy`; the device key and uninstall-password hash are never sent to the helper. App name, window title, URL, privacy reason, and raw unblanked pixels are also never sent through the pipe.

### 2.4 Acknowledgement and idempotency

`capture_id` is UUIDv7 and the local media filename is derived from it. On receipt the service:

1. Validates the complete frame, session binding, dimensions/metadata, declared size, and hash.
2. Writes `<capture_id>.webp.tmp`, flushes it, and renames it to `<capture_id>.webp` in the service-owned queue files directory.
3. Calls the existing `Queue::push_media`, which durably writes the media descriptor and enforces the 2 GB oldest-video-then-screenshot cap.
4. Only then sends `ScreenshotAck(queued)`.

If the same `capture_id` is already pending, the service verifies the existing descriptor and replies `duplicate` without adding another record. A crash after the queue commit but before the acknowledgement therefore causes a harmless retry. A crash between file rename and descriptor commit can leave an orphan; startup removes only files not referenced by pending descriptors, and an identical retry may safely replace/reuse one.

The helper must not consider a screenshot handed off until it receives `queued` or `duplicate`. Upload acknowledgement is deliberately separate: the service removes queue data only after `/upload-done` succeeds or `/upload-url` says `already_uploaded`.

### 2.5 Backpressure and reconnects

- Each helper has one writer and a bounded two-screenshot channel (about 10 MiB of compressed payload maximum). A single writer owns pipe writes, so frames cannot interleave.
- The writer retains an in-flight frame until acknowledged. If the bounded channel is full, the helper drops the newest capture, increments the `pipe_dropped` counter, and continues scheduling; memory never grows without limit.
- On disconnect or a retryable `Error`, the in-flight and queued frames are retained and resent with the same capture IDs after a fresh `Hello`. Reconnect uses capped exponential backoff (1–30 s). A permanent capture rejection drops only that capture.
- The service reads complete bounded frames and never holds the queue mutex during HTTP. Disk backpressure naturally fills the bounded helper channel. Listener and worker handles are closed on service stop so blocked threads wake.
- Ping/Pong carries health but does not reset the screenshot schedule. Locked/inactive sessions do not poll the schedule; resume calls its existing `reset` method, preventing catch-up bursts.

### 2.6 Failure behaviour

| Failure | Required behaviour |
|---|---|
| Service offline or pipe full | Keep bounded pending captures; drop newest on overflow and report the count |
| Helper crash before acknowledgement | Unsent capture may be lost; service preserves everything already queued |
| Service crash after durable enqueue | Helper reconnects and receives `duplicate`; queued media remains |
| Malformed/oversized frame or wrong session/PID | Reject and close; do not allocate beyond protocol limits or write payload |
| Disk error | Retryable error; no acknowledgement and no descriptor acknowledgement |
| Server offline | Media remains in the existing queue; normal service retry/backoff applies |
| PUT succeeds but upload-done fails | Keep the queue item; retry the idempotent flow with the same capture identity |
| Permanent server rejection | Keep the item for diagnosis and back off; never silently delete evidence |
| DXGI timeout/access loss/other failure | Release resources, recreate lost duplication state, use GDI for the current capture |
| Privacy metadata unavailable | Fail closed for configured browser URL rules; blank rather than risk sensitive pixels |

## 3. Capture and privacy behaviour

1. The service starts the pipe after enrollment and shares one mutex-protected queue owner with pipe workers. The queue is never independently opened by two writers.
2. `Ready`/`Config` drives the existing `ScreenshotSchedule` and `PrivacyFilter`; their matching and throttling logic is not reimplemented.
3. At each due trigger, enumerate all monitors and use one `taken_at` for the set. Monitor indices are `0..n-1` within the server's `0..=15` contract.
4. Obtain foreground app/process and window rectangle. For Chrome, Edge, and Firefox obtain the address-bar URL through UIA when URL rules exist. If URL acquisition fails while URL rules exist, treat the browser as private. App rules still apply independently.
5. Capture each monitor using per-output DXGI Desktop Duplication. Copy BGRA frames through a CPU-readable D3D11 staging texture, respecting row pitch and releasing acquired frames on every path. On failure use a per-monitor GDI `BitBlt` (`SRCCOPY | CAPTUREBLT`) into a top-down 32-bit DIB.
6. When privacy matches, gray the foreground-window intersection before encoding. If rectangle mapping is uncertain, blank the whole affected monitor instead of leaking pixels.
7. Convert BGRA/BGRX to RGBA and encode with libwebp through the Rust `webp` crate at quality `70.0`. Compute SHA-256 over the encoded bytes and send one frame per monitor.
8. The service drains media FIFO: ensure the empty-batch session registration, request an upload URL, perform the presigned PUT without device-auth headers, complete with the upload token, then acknowledge the queue item. `already_uploaded` also acknowledges it.

## 4. Execution tasks

After **every** task, run from `agent/`:

```bash
. "$HOME/.cargo/env" && cargo fmt --all --check && \
  cargo clippy --workspace --all-targets -- -D warnings && \
  cargo test --workspace && ./scripts/safety-gate.sh
```

Commit each completed task separately with a message explaining why. Do not change `scripts/safety-gate.sh`.

- [x] **Task 1 — Protocol and plan.** Document this design and obtain explicit approval. Baseline gates are green. Commit the plan only; no capture code.
- [x] **Task 2 — Portable wire codec.** Add bounded frame DTOs and `Read`/`Write` codec functions in `argus-svc`. Test round trips, fragmented I/O, truncation, bad magic/version/kind, metadata/payload limits, and screenshot payload rules. Commit.
- [x] **Task 3 — Durable intake and media uploader.** Add the service-owned session registry and capture intake with capture-ID dedupe/orphan cleanup. Share the queue safely. Add the core client's presigned-PUT operation and `Runner::drain_media`, including empty-batch session registration, already-uploaded handling, and ack-only-after-done. Use fake-transport and temporary-directory tests for retries, duplicates, ordering, and offline retention. Commit.
- [x] **Task 4 — Windows pipe endpoints and helper lifecycle.** Implement the local-only allow-only pipe ACL, PID/session authorisation, listener/shutdown, framed client with bounded retry queue, and the `ses.exe` entry point. Pass only capture config and health counters. Keep all of it behind `cfg(windows)` and API-check against `windows-0.58.0`. Commit as written-only Windows code.
- [x] **Task 5 — DXGI/GDI capture, privacy, and WebP.** Implement monitor enumeration, per-output duplication with staging reads and complete resource cleanup, GDI fallback, foreground app/UIA URL privacy context, gray blanking, RGBA conversion, and quality-70 encoding. Drive `ScreenshotSchedule` and send all monitors. Commit as written-only Windows code.
- [x] **Task 6 — Runtime integration and handover.** Start/stop the pipe with the service, drain media after events, push refreshed config, expose capture health, and add a Windows verification checklist. Update `HANDOVER.md` with actual portable test counts and an explicit written-only/verified split. Run all macOS gates and the server suite if any server file changed. Commit.

## 5. Required Windows verification (user/hardware)

No step below is claimed by macOS verification:

```powershell
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
```

Then run as the installed LocalSystem service against staging and verify:

- `svc.exe` and `ses.exe` compile with MSVC and zero warnings; the helper launches in a real interactive session.
- Pipe rejects an unrelated process and a remote connection; an administrator can still stop/disable/delete the service normally.
- Initial, interval, alert, and manual captures appear in the dashboard; two monitors produce two rows with the same timestamp and distinct monitor indices.
- DXGI is used on a supported desktop; forced DXGI failure exercises GDI. Debug builds accept `ARGUS_FORCE_GDI=1` in the helper environment for this verification; release builds ignore it. Desktop/monitor changes recover from access loss.
- Images decode as WebP quality-70 output, dimensions and orientation are correct, and no OS capture indicator is suppressed.
- Private app and URL cases gray the private region. An unavailable browser URL fails closed. No app/title/URL is present in pipe metadata.
- Lock/unlock produces no lock-screen capture and no catch-up burst.
- Disconnect the network for longer than one upload interval: media remains queued, then uploads after reconnection without duplicates. Repeat with service/helper restarts around pipe acknowledgement and upload-done.
- Thumbnails and full-size audited gallery views work on desktop and mobile layouts.
- Check CPU/memory under the phase budget, including the two-frame pipe bound and multi-monitor raw-frame memory.

## 6. Handover corrections found at baseline

- `HANDOVER.md` line 5 names HEAD `d6e8ea0`; the requested and actual baseline is `78bec01` (the handover commit itself).
- The older phase-design and Plan 6a documents still describe machine-scope DPAPI and a missing WebSocket in historical sections. Current `HANDOVER.md` §6 and the code correctly use service-account DPAPI, and Plan 7/Websocket support exists. Those old plan snippets are not current implementation guidance.
