# Argus Plan 5 — Agent Core (`argus-core`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the cross-platform Rust core of the Argus monitoring agent (`argus-core`) — crypto, wire protocol, config, durable queue, backoff, HTTP transport seam, enrollment/upload client, and a pure activity tracker — all buildable and unit-testable on macOS with no Windows APIs, no capture, and no GUI.

**Architecture:** A single Cargo workspace crate `argus-core` exposing clean trait seams (`HttpTransport`, `MessageSink`, `Clock`, `Sleeper`, `WindowSource`) so that the later Windows service (`argus-svc`, part of Plan 6), capture helper (`argus-session`, Plan 6), and MSI installer (Plan 8) plug in without modification. The core speaks the exact wire protocol the Django server (Plans 1–4) already implements: HMAC device auth, enroll, events batch, upload-url/upload-done, and config. Networking is hidden behind `HttpTransport` so every unit test runs with a fake transport and a mock clock — no real network, no sleeping.

**Tech Stack:** Rust (stable, pinned via `rust-toolchain.toml`); `serde`/`serde_json`, `hmac`/`sha2`/`hex`, `uuid` (v7), `chrono`, `thiserror`, `reqwest` (blocking, rustls) behind the transport trait; `tempfile` for tests.

---

## SAFETY BOUNDARY (non-negotiable — read before writing any code)

This plan builds **Argus**, legitimate employer-deployed Windows monitoring software, as a normal managed application. It is **not** covert malware. The design reference is `docs/superpowers/specs/2026-11-24-argus-phase1-design.md` §4 as it stands after the 2026-11-24 edit.

Nothing in this plan, and nothing the implementer adds, may include or lay groundwork for:
- concealing the agent's presence (hidden/system file attributes, randomized or disguised service/process names);
- resisting the device's own local Administrator (e.g. a service DACL that denies stop/delete to admins);
- suppressing OS screen-capture indicators to hide monitoring;
- evading or disabling antivirus/EDR (no AV-exclusion commands).

Legitimate reliability and monitoring behavior **is** kept: enrollment, durable offline queue, uploads, activity/idle tracking, crash-recovery restart signalling, graceful-shutdown signalling. The install path is a normal, non-hidden `C:\Program Files\Argus\`; the service has a fixed, identifiable name; a local Administrator can always stop and uninstall it; the uninstall password only gates non-privileged users. `argus-svc`, `argus-session`, and the MSI installer are Plans 6/8 and **must honor this same boundary**. This boundary is restated in `agent/SAFETY.md` (Task 1) so it travels with the code.

---

## Server contract (match these byte-for-byte)

Read and matched from the live server while writing this plan:

- **Auth** (`server/devices/auth.py`, `server/devices/crypto.py`): header `Authorization: Device <device_id>:<hexsig>` plus `X-Timestamp: <unix seconds decimal>`. Clock skew `ARGUS_AGENT_CLOCK_SKEW_SECONDS = 300`.
  - `device_key = hex(HMAC_SHA256(ARGUS_DEVICE_KEY_SECRET, device_id))` — derived on the server, **sent to the agent in the enroll response**; the agent stores it and never needs the secret.
  - `hexsig = hex(HMAC_SHA256(device_key, METHOD "\n" PATH "\n" TIMESTAMP "\n" hex(SHA256(body))))`. **The HMAC key is the ASCII bytes of the hex `device_key` string** (Python does `key.encode()`), not raw 32 bytes. `PATH` is the URL path with no query string. Empty body hashes the empty byte string.
- **Enroll** (`server/devices/views.py`): `POST /api/agent/enroll`, unauthenticated, body `{token, hostname, os_version, agent_version}` → 201 `{device_id, device_key, config}`. (Note: the request field is `os_version`, not `os`.)
- **Config** (`server/devices/config.py`): `GET /api/agent/config` → `DEFAULT_CAPTURE_CONFIG` deep-merged with the company override, plus `stealth`, `timezone`, `uninstall_password_hash`. Defaults: `poll_interval_s=1, idle_threshold_s=180, screenshot_interval_s=300, heartbeat_s=30, video{enabled,fps=1,width=1280,segment_s=300}, ocr{enabled,video_frame_interval_s=30}, keystrokes{enabled}, privacy{apps:[],url_patterns:[]}, upload{batch_interval_s=30}`.
- **Events** (`server/monitoring/serializers.py`, `services.py`): `POST /api/agent/events`, body `{session, events[], health?}`. `session = {client_session_id(uuid), sid, username, domain(default ""), started_at, ended_at?}`. Each event has a `type` discriminator ∈ `{activity, keystrokes, screen_text, tamper}`. Idempotent by `event_id` (UUIDv7). Activity events must be ≤ `ARGUS_MAX_ACTIVITY_SECONDS = 900`. `health` ≤ 16 KB.
- **Uploads** (`server/capture/serializers.py`, `views.py`): `POST /api/agent/upload-url` body `{kind(screenshot|video), client_session_id, start, end?, monitor(0-15,default 0), size, sha256(64 hex), trigger(interval|alert|manual,default interval)}` → `{already_uploaded, url?, method?, headers?, upload_token?}`. Then PUT to `url`, then `POST /api/agent/upload-done` body `{upload_token}` → `{id, created}`.
- **Tamper kinds** (`server/monitoring/models.py`): `service_stop_attempt, helper_killed, uninstall_attempt, clock_changed, capture_blocked, config_tampered, other`.
- **Heartbeat / graceful_shutdown**: per design §3 these ride the `/ws/agent` WebSocket, **not** HTTP. This plan defines their serde types and a `MessageSink` seam only; the real WS client is Plan 6. (Decision flagged because the brief phrased them as "over the trait" — see Task 10.)

---

## File Map

Everything is created under `agent/`. No existing file is modified.

```
agent/
  Cargo.toml                       # workspace manifest (resolver 2, one member)
  rust-toolchain.toml              # pins the exact stable read from `rustc --version`
  .gitignore                       # target/
  SAFETY.md                        # the safety boundary, travelling with the code
  crates/argus-core/
    Cargo.toml                     # argus-core manifest + pinned deps
    src/lib.rs                     # module tree + re-exports
    src/error.rs                   # CoreError (thiserror); transient vs permanent
    src/crypto.rs                  # sha256_hex, derive_device_key, sign (server parity)
    src/protocol.rs                # all serde wire types (enroll/config/batch/upload/ws)
    src/config.rs                  # AgentConfig defaults + deep-merge; DeviceIdentity persist
    src/queue.rs                   # durable on-disk FIFO: events (never dropped) + media (2 GB cap)
    src/clock.rs                   # Clock, Sleeper traits + impls; Backoff (1 s -> 5 min)
    src/transport.rs               # HttpTransport + MessageSink traits; ReqwestTransport
    src/client.rs                  # enroll / events / config / upload / heartbeat / shutdown
    src/activity.rs                # WindowSource trait + ActivityTracker (900 s split, flush)
```

Responsibilities, one per file: `crypto` is pure signing; `protocol` is pure serde DTOs; `config` owns defaults/merge/identity persistence; `queue` owns durable storage and the drop policy; `clock` owns time and backoff; `transport` owns the network seam; `client` orchestrates request flows over the seams; `activity` is pure aggregation logic. Files that change together (a type and its tests) live together via `#[cfg(test)]` modules.

---

### Task 1: Toolchain, workspace, crate skeleton, SAFETY.md

**Files:**
- Create: `agent/Cargo.toml`
- Create: `agent/rust-toolchain.toml`
- Create: `agent/.gitignore`
- Create: `agent/SAFETY.md`
- Create: `agent/crates/argus-core/Cargo.toml`
- Create: `agent/crates/argus-core/src/lib.rs`

- [ ] **Step 1: Install Rust via rustup (host, no Docker)**

Run (one line):

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y && . "$HOME/.cargo/env" && rustc --version && cargo --version
```

Expected: prints a stable version, e.g. `rustc 1.8x.0 (… )` and `cargo 1.8x.0 (…)`. If `rustup` was already present, this is a no-op update. Every later `cargo`/`rustc` command assumes `. "$HOME/.cargo/env"` has been sourced in the shell.

- [ ] **Step 2: Pin the exact installed stable toolchain**

Run (one line — writes the version actually installed, so there is no placeholder):

```bash
mkdir -p agent/crates/argus-core/src && V=$(rustc --version | awk '{print $2}') && printf '[toolchain]\nchannel = "%s"\ncomponents = ["rustfmt", "clippy"]\n' "$V" > agent/rust-toolchain.toml && cat agent/rust-toolchain.toml
```

Expected: `agent/rust-toolchain.toml` contains `channel = "1.8x.0"` with `rustfmt` and `clippy` components. (The exact number is whatever Step 1 installed.)

- [ ] **Step 3: Write the workspace manifest and .gitignore**

`agent/Cargo.toml`:

```toml
[workspace]
resolver = "2"
members = ["crates/argus-core"]

[workspace.package]
edition = "2021"
license = "UNLICENSED"
publish = false
```

`agent/.gitignore`:

```gitignore
/target/
```

- [ ] **Step 4: Write SAFETY.md**

`agent/SAFETY.md`:

```markdown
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
```

- [ ] **Step 5: Write the `argus-core` manifest**

> Versions below are pinned to what the author believes current. **Confirm each with `cargo add <crate>@<version>`** (or `cargo add <crate>` to take the latest and update the number) before relying on them; adjust if resolution fails.

`agent/crates/argus-core/Cargo.toml`:

```toml
[package]
name = "argus-core"
version = "0.1.0"
edition.workspace = true
license.workspace = true
publish.workspace = true

[dependencies]
serde = { version = "1.0.210", features = ["derive"] }
serde_json = "1.0.128"
hmac = "0.12.1"
sha2 = "0.10.8"
hex = "0.4.3"
uuid = { version = "1.11.0", features = ["v7", "serde"] }
chrono = { version = "0.4.38", default-features = false, features = ["clock", "serde", "std"] }
thiserror = "1.0.64"
reqwest = { version = "0.12.8", default-features = false, features = ["blocking", "rustls-tls"] }

[dev-dependencies]
tempfile = "3.13.0"
```

- [ ] **Step 6: Write the module tree**

`agent/crates/argus-core/src/lib.rs`:

```rust
//! Argus agent core: crypto, wire protocol, config, durable queue, transport
//! seams, client orchestration, and the pure activity tracker.
//!
//! This crate is cross-platform and contains no Windows APIs, no screen/keystroke
//! capture, and no GUI. See `agent/SAFETY.md` for the safety boundary all Argus
//! code must honor.

pub mod activity;
pub mod client;
pub mod clock;
pub mod config;
pub mod crypto;
pub mod error;
pub mod protocol;
pub mod queue;
pub mod transport;

pub use error::CoreError;
```

- [ ] **Step 7: Build and test the empty crate**

Run: `cd agent && . "$HOME/.cargo/env" && cargo build`
Expected: FAIL — the modules are declared in `lib.rs` but their files do not exist yet (`file not found for module ...`). This confirms the module tree is wired.

Create empty stubs so the skeleton compiles:

```bash
cd agent/crates/argus-core/src && for m in activity client clock config crypto error protocol queue transport; do [ -f "$m.rs" ] || echo "// $m: implemented in a later task" > "$m.rs"; done
```

Run: `cd agent && . "$HOME/.cargo/env" && cargo test`
Expected: PASS — `Compiling argus-core`, then `test result: ok. 0 passed`.

- [ ] **Step 8: Commit**

```bash
cd agent && git add Cargo.toml rust-toolchain.toml .gitignore SAFETY.md crates && git commit -m "feat(agent): scaffold argus-core workspace, toolchain, SAFETY boundary"
```

---

### Task 2: `error` module — CoreError

**Files:**
- Modify: `agent/crates/argus-core/src/error.rs`

- [ ] **Step 1: Write the failing test**

Append to `agent/crates/argus-core/src/error.rs`:

```rust
use thiserror::Error;

/// All fallible core operations return this.
#[derive(Debug, Error)]
pub enum CoreError {
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    /// Network/connection failure before any HTTP status — always retryable.
    #[error("transport error: {0}")]
    Transport(String),
    /// Retryable HTTP status (429 or 5xx).
    #[error("server temporarily unavailable (status {status})")]
    Transient { status: u16 },
    /// Permanent HTTP error (4xx other than 429): do not retry.
    #[error("server rejected request (status {status}): {body}")]
    Server { status: u16, body: String },
    /// A signed request was attempted before enrollment.
    #[error("agent is not enrolled")]
    NotEnrolled,
}

impl CoreError {
    /// Whether a retry (after backoff) could plausibly succeed.
    pub fn is_retryable(&self) -> bool {
        matches!(self, CoreError::Transport(_) | CoreError::Transient { .. })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn transport_and_transient_are_retryable() {
        assert!(CoreError::Transport("reset".into()).is_retryable());
        assert!(CoreError::Transient { status: 503 }.is_retryable());
    }

    #[test]
    fn server_and_not_enrolled_are_permanent() {
        assert!(!CoreError::Server { status: 400, body: "bad".into() }.is_retryable());
        assert!(!CoreError::NotEnrolled.is_retryable());
    }
}
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core error::`
Expected: this is the implementation + test together, so compilation succeeds and tests pass. If you prefer strict red-first, temporarily change `400` to `500` in the permanent test and confirm `server_and_permanent` FAILS, then change it back.

- [ ] **Step 3: Run tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core error::`
Expected: PASS — `test result: ok. 2 passed`.

- [ ] **Step 4: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/error.rs && git commit -m "feat(agent): CoreError with retryable classification"
```

Expected: `cargo clippy` exits 0.

---

### Task 3: `crypto` module — server-parity signing

**Files:**
- Modify: `agent/crates/argus-core/src/crypto.rs`

- [ ] **Step 1: Write the failing test (with a Python-derived vector)**

The expected hex values below were computed with the same algorithm as `server/devices/crypto.py`:

```
secret      = "argus-dev-secret"
device_id   = "b3f1c2a4-0000-4000-8000-000000000001"
device_key  = 2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06
body        = {"session":{"client_session_id":"11111111-2222-4333-8444-555555555555"},"events":[]}
timestamp   = 1764000000
sign(POST /api/agent/events) = 1221fa1ecd6fbdfa6703bb99a180be3e8f84ffb11da95634e18f70ea2cff1169
sign(GET  /api/agent/config, empty body) = f1361f67c59be397cb7e687bc55eb4f304b706eaa4949fedfecb20fd451172ef
sha256_hex("hello") = 2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824
```

Write `agent/crates/argus-core/src/crypto.rs`:

```rust
//! Agent protocol crypto. MUST match `server/devices/crypto.py` byte-for-byte.
//!
//!   device_key = hex(HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id))
//!   signature  = hex(HMAC-SHA256(device_key, METHOD "\n" PATH "\n" TIMESTAMP "\n" hex(SHA256(body))))
//!
//! The HMAC key for `sign` is the ASCII bytes of the hex `device_key` STRING
//! (the Python server does `key.encode()`), never the raw 32 key bytes.
//! PATH is the URL path with no query string; TIMESTAMP is unix seconds as a
//! decimal string. The agent receives `device_key` from the enroll response and
//! never holds `ARGUS_DEVICE_KEY_SECRET`; `derive_device_key` is kept only to
//! prove parity with the server.

use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;

/// hex(SHA256(bytes)).
pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

/// Server-side key derivation, kept for parity tests. The agent itself never
/// calls this at runtime — it uses the `device_key` returned by enroll.
pub fn derive_device_key(secret: &str, device_id: &str) -> String {
    let mut mac =
        HmacSha256::new_from_slice(secret.as_bytes()).expect("HMAC accepts keys of any length");
    mac.update(device_id.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

/// hex(HMAC-SHA256(device_key_hex_ascii, "METHOD\nPATH\nTIMESTAMP\nhex(SHA256(body))")).
pub fn sign(device_key: &str, method: &str, path: &str, timestamp: &str, body: &[u8]) -> String {
    let message = format!(
        "{}\n{}\n{}\n{}",
        method.to_uppercase(),
        path,
        timestamp,
        sha256_hex(body)
    );
    let mut mac =
        HmacSha256::new_from_slice(device_key.as_bytes()).expect("HMAC accepts keys of any length");
    mac.update(message.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;

    const SECRET: &str = "argus-dev-secret";
    const DEVICE_ID: &str = "b3f1c2a4-0000-4000-8000-000000000001";
    const DEVICE_KEY: &str = "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06";

    #[test]
    fn sha256_hex_matches_known_vector() {
        assert_eq!(
            sha256_hex(b"hello"),
            "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
        );
    }

    #[test]
    fn derive_device_key_matches_server() {
        assert_eq!(derive_device_key(SECRET, DEVICE_ID), DEVICE_KEY);
    }

    #[test]
    fn sign_post_events_matches_server() {
        let body =
            br#"{"session":{"client_session_id":"11111111-2222-4333-8444-555555555555"},"events":[]}"#;
        let sig = sign(DEVICE_KEY, "POST", "/api/agent/events", "1764000000", body);
        assert_eq!(
            sig,
            "1221fa1ecd6fbdfa6703bb99a180be3e8f84ffb11da95634e18f70ea2cff1169"
        );
    }

    #[test]
    fn sign_get_config_empty_body_matches_server() {
        let sig = sign(DEVICE_KEY, "GET", "/api/agent/config", "1764000000", b"");
        assert_eq!(
            sig,
            "f1361f67c59be397cb7e687bc55eb4f304b706eaa4949fedfecb20fd451172ef"
        );
    }

    #[test]
    fn method_is_upcased_like_the_server() {
        let a = sign(DEVICE_KEY, "post", "/api/agent/events", "1764000000", b"x");
        let b = sign(DEVICE_KEY, "POST", "/api/agent/events", "1764000000", b"x");
        assert_eq!(a, b);
    }
}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core crypto::`
Expected: before the dependencies resolve this may error on fetch; run `cargo fetch` first if needed. Once compiling, all five assertions must come from real computation. To prove red-first, temporarily corrupt one expected hex (change the last char) and confirm that test FAILS, then restore it.

- [ ] **Step 3: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core crypto::`
Expected: PASS — `test result: ok. 5 passed`.

- [ ] **Step 4: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/crypto.rs && git commit -m "feat(agent): crypto signing with server-parity test vectors"
```

---

### Task 4: `protocol` module — wire serde types

**Files:**
- Modify: `agent/crates/argus-core/src/protocol.rs`
- Modify: `agent/crates/argus-core/src/config.rs` (add a minimal `AgentConfig` so protocol compiles; fully fleshed out in Task 5)

- [ ] **Step 1: Add a minimal `AgentConfig` the protocol can embed**

`EnrollResponse.config` is an `AgentConfig`. Define it now (defaults/merge come in Task 5). Write `agent/crates/argus-core/src/config.rs`:

```rust
//! Agent configuration and persisted device identity.
//! `AgentConfig` mirrors `server/devices/config.py::build_agent_config`.

use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct VideoConfig {
    pub enabled: bool,
    pub fps: u32,
    pub width: u32,
    pub segment_s: u32,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct OcrConfig {
    pub enabled: bool,
    pub video_frame_interval_s: u32,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct KeystrokesConfig {
    pub enabled: bool,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct PrivacyConfig {
    pub apps: Vec<String>,
    pub url_patterns: Vec<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct UploadConfig {
    pub batch_interval_s: u32,
}

/// The full config the server returns from enroll and `GET /api/agent/config`.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct AgentConfig {
    pub poll_interval_s: u32,
    pub idle_threshold_s: u32,
    pub screenshot_interval_s: u32,
    pub heartbeat_s: u32,
    pub video: VideoConfig,
    pub ocr: OcrConfig,
    pub keystrokes: KeystrokesConfig,
    pub privacy: PrivacyConfig,
    pub upload: UploadConfig,
    pub stealth: bool,
    pub timezone: String,
    pub uninstall_password_hash: String,
}
```

- [ ] **Step 2: Write the failing protocol tests**

Write `agent/crates/argus-core/src/protocol.rs`:

```rust
//! Wire DTOs. Field names and `type`/enum string values match the Django server
//! (`server/devices/views.py`, `server/monitoring/serializers.py`,
//! `server/capture/serializers.py`). Datetimes are RFC 3339 (chrono `DateTime<Utc>`),
//! which DRF's `DateTimeField` accepts.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use uuid::Uuid;

use crate::config::AgentConfig;

// ---- enroll -------------------------------------------------------------

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct EnrollRequest {
    pub token: String,
    pub hostname: String,
    pub os_version: String,
    pub agent_version: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct EnrollResponse {
    pub device_id: String,
    pub device_key: String,
    pub config: AgentConfig,
}

// ---- events batch -------------------------------------------------------

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct SessionInfo {
    pub client_session_id: Uuid,
    pub sid: String,
    pub username: String,
    #[serde(default)]
    pub domain: String,
    pub started_at: DateTime<Utc>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub ended_at: Option<DateTime<Utc>>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct ActivityEvent {
    pub event_id: Uuid,
    pub start: DateTime<Utc>,
    pub end: DateTime<Utc>,
    pub app: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub idle: bool,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct KeystrokeBlock {
    pub event_id: Uuid,
    pub start: DateTime<Utc>,
    pub end: DateTime<Utc>,
    pub app: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub url: String,
    pub text: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ScreenTextSource {
    Screenshot,
    VideoFrame,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct ScreenTextEvent {
    pub event_id: Uuid,
    pub captured_at: DateTime<Utc>,
    pub source: ScreenTextSource,
    #[serde(default)]
    pub ref_id: String,
    pub text: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum TamperKind {
    ServiceStopAttempt,
    HelperKilled,
    UninstallAttempt,
    ClockChanged,
    CaptureBlocked,
    ConfigTampered,
    Other,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct TamperEvent {
    pub event_id: Uuid,
    pub at: DateTime<Utc>,
    pub kind: TamperKind,
    #[serde(default)]
    pub details: Map<String, Value>,
}

/// Internally tagged by `type`, matching the server's `EVENT_SERIALIZERS` keys.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Event {
    Activity(ActivityEvent),
    Keystrokes(KeystrokeBlock),
    ScreenText(ScreenTextEvent),
    Tamper(TamperEvent),
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct EventBatch {
    pub session: SessionInfo,
    pub events: Vec<Event>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub health: Option<Map<String, Value>>,
}

// ---- uploads ------------------------------------------------------------

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum MediaKind {
    Screenshot,
    Video,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum UploadTrigger {
    Interval,
    Alert,
    Manual,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct UploadUrlRequest {
    pub kind: MediaKind,
    pub client_session_id: Uuid,
    pub start: DateTime<Utc>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub end: Option<DateTime<Utc>>,
    pub monitor: u8,
    pub size: u64,
    pub sha256: String,
    pub trigger: UploadTrigger,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct UploadUrlResponse {
    pub already_uploaded: bool,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub method: Option<String>,
    #[serde(default)]
    pub headers: Option<std::collections::HashMap<String, String>>,
    #[serde(default)]
    pub upload_token: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct UploadDoneRequest {
    pub upload_token: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct UploadDoneResponse {
    pub id: i64,
    pub created: bool,
}

// ---- WebSocket frames (wired in Plan 6; serde + MessageSink seam only here) --

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct Heartbeat {
    pub device_id: String,
    pub sent_at: DateTime<Utc>,
    #[serde(default)]
    pub health: Map<String, Value>,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct GracefulShutdown {
    pub device_id: String,
    pub at: DateTime<Utc>,
    #[serde(default)]
    pub reason: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum AgentMessage {
    Heartbeat(Heartbeat),
    GracefulShutdown(GracefulShutdown),
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dt(s: &str) -> DateTime<Utc> {
        s.parse().expect("valid rfc3339")
    }

    #[test]
    fn event_batch_round_trips() {
        let batch = EventBatch {
            session: SessionInfo {
                client_session_id: Uuid::parse_str("11111111-2222-4333-8444-555555555555")
                    .unwrap(),
                sid: "S-1-5-21-1".into(),
                username: "alice".into(),
                domain: "ESTE".into(),
                started_at: dt("2026-11-24T09:00:00Z"),
                ended_at: None,
            },
            events: vec![Event::Activity(ActivityEvent {
                event_id: Uuid::parse_str("0193c7a0-0000-7000-8000-000000000001").unwrap(),
                start: dt("2026-11-24T09:00:00Z"),
                end: dt("2026-11-24T09:00:30Z"),
                app: "chrome.exe".into(),
                title: "Inbox".into(),
                url: "https://mail.example.com".into(),
                idle: false,
            })],
            health: None,
        };
        let json = serde_json::to_string(&batch).unwrap();
        let back: EventBatch = serde_json::from_str(&json).unwrap();
        assert_eq!(batch, back);
    }

    #[test]
    fn serialized_batch_matches_known_good_json() {
        // Field-order-independent comparison against the exact shape the server expects.
        let expected_json = r#"{
            "session":{
                "client_session_id":"11111111-2222-4333-8444-555555555555",
                "sid":"S-1-5-21-1","username":"alice","domain":"ESTE",
                "started_at":"2026-11-24T09:00:00Z"
            },
            "events":[{
                "type":"activity",
                "event_id":"0193c7a0-0000-7000-8000-000000000001",
                "start":"2026-11-24T09:00:00Z","end":"2026-11-24T09:00:30Z",
                "app":"chrome.exe","title":"Inbox","url":"https://mail.example.com","idle":false
            }]
        }"#;
        // Parse into our type, re-serialize to a Value, and compare to the parsed expected.
        // This asserts: field names match, `type` discriminator = "activity", datetimes are
        // canonical RFC3339, and no stray fields (ended_at/health omitted) appear.
        let parsed: EventBatch = serde_json::from_str(expected_json).unwrap();
        let produced: Value = serde_json::to_value(&parsed).unwrap();
        let expected: Value = serde_json::from_str(expected_json).unwrap();
        assert_eq!(produced, expected);
    }

    #[test]
    fn tamper_kind_values_match_server() {
        assert_eq!(
            serde_json::to_value(TamperKind::ServiceStopAttempt).unwrap(),
            Value::String("service_stop_attempt".into())
        );
        assert_eq!(
            serde_json::to_value(TamperKind::ConfigTampered).unwrap(),
            Value::String("config_tampered".into())
        );
    }

    #[test]
    fn screen_text_source_and_media_enums_match_server() {
        assert_eq!(
            serde_json::to_value(ScreenTextSource::VideoFrame).unwrap(),
            Value::String("video_frame".into())
        );
        assert_eq!(
            serde_json::to_value(MediaKind::Screenshot).unwrap(),
            Value::String("screenshot".into())
        );
        assert_eq!(
            serde_json::to_value(UploadTrigger::Interval).unwrap(),
            Value::String("interval".into())
        );
    }

    #[test]
    fn upload_url_response_parses_already_uploaded_short_form() {
        let r: UploadUrlResponse = serde_json::from_str(r#"{"already_uploaded":true}"#).unwrap();
        assert!(r.already_uploaded);
        assert!(r.url.is_none());
        assert!(r.upload_token.is_none());
    }

    #[test]
    fn agent_message_is_type_tagged() {
        let msg = AgentMessage::GracefulShutdown(GracefulShutdown {
            device_id: "d1".into(),
            at: dt("2026-11-24T17:00:00Z"),
            reason: "service stop".into(),
        });
        let v: Value = serde_json::to_value(&msg).unwrap();
        assert_eq!(v["type"], Value::String("graceful_shutdown".into()));
        assert_eq!(v["device_id"], Value::String("d1".into()));
    }
}
```

- [ ] **Step 3: Run the tests to verify they fail/pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core protocol::`
Expected: compiles and PASS — `test result: ok. 6 passed`. If `serialized_batch_matches_known_good_json` fails on datetime formatting, print `produced` to see chrono's exact RFC3339 output and align the `expected_json` string to it (chrono emits `...Z` with no fractional seconds for whole-second UTC times).

- [ ] **Step 4: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/protocol.rs crates/argus-core/src/config.rs && git commit -m "feat(agent): wire protocol serde types matching the server"
```

---

### Task 5: `config` module — defaults, deep-merge, persisted identity

**Files:**
- Modify: `agent/crates/argus-core/src/config.rs`

- [ ] **Step 1: Write the failing tests + implementation**

Append to `agent/crates/argus-core/src/config.rs`:

```rust
use crate::error::CoreError;
use std::path::Path;

impl Default for AgentConfig {
    /// Matches `server/devices/config.py::DEFAULT_CAPTURE_CONFIG` plus the three
    /// top-level keys the server always adds. `stealth`/`timezone`/`uninstall_password_hash`
    /// get neutral local defaults; the server always supplies real values.
    fn default() -> Self {
        AgentConfig {
            poll_interval_s: 1,
            idle_threshold_s: 180,
            screenshot_interval_s: 300,
            heartbeat_s: 30,
            video: VideoConfig { enabled: true, fps: 1, width: 1280, segment_s: 300 },
            ocr: OcrConfig { enabled: true, video_frame_interval_s: 30 },
            keystrokes: KeystrokesConfig { enabled: true },
            privacy: PrivacyConfig { apps: vec![], url_patterns: vec![] },
            upload: UploadConfig { batch_interval_s: 30 },
            stealth: false,
            timezone: String::new(),
            uninstall_password_hash: String::new(),
        }
    }
}

impl AgentConfig {
    /// Lay a partial JSON override over this config, merging nested objects key by
    /// key (same semantics as the server's `deep_merge`). Used when a WS config
    /// push carries only the changed keys. Unknown keys are ignored.
    pub fn apply_overrides(&mut self, overrides: &serde_json::Value) -> Result<(), CoreError> {
        let mut base = serde_json::to_value(&*self)?;
        deep_merge(&mut base, overrides);
        *self = serde_json::from_value(base)?;
        Ok(())
    }
}

fn deep_merge(base: &mut serde_json::Value, override_val: &serde_json::Value) {
    match (base, override_val) {
        (serde_json::Value::Object(b), serde_json::Value::Object(o)) => {
            for (k, v) in o {
                deep_merge(b.entry(k.clone()).or_insert(serde_json::Value::Null), v);
            }
        }
        (b, o) => *b = o.clone(),
    }
}

/// Device identity persisted locally after enrollment. On Windows this file will
/// be DPAPI-encrypted (machine scope) by the service (Plan 6); the core reads and
/// writes it as plaintext JSON through this seam.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct DeviceIdentity {
    pub device_id: String,
    pub device_key: String,
}

impl DeviceIdentity {
    /// Returns `None` if the file does not exist yet (not yet enrolled).
    pub fn load(path: &Path) -> Result<Option<Self>, CoreError> {
        match std::fs::read(path) {
            Ok(bytes) => Ok(Some(serde_json::from_slice(&bytes)?)),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    /// Atomic write: serialize to `<path>.tmp` then rename over `path`.
    pub fn save(&self, path: &Path) -> Result<(), CoreError> {
        let tmp = path.with_extension("tmp");
        std::fs::write(&tmp, serde_json::to_vec_pretty(self)?)?;
        std::fs::rename(&tmp, path)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_matches_server_defaults() {
        let c = AgentConfig::default();
        assert_eq!(c.poll_interval_s, 1);
        assert_eq!(c.idle_threshold_s, 180);
        assert_eq!(c.screenshot_interval_s, 300);
        assert_eq!(c.heartbeat_s, 30);
        assert_eq!(c.video, VideoConfig { enabled: true, fps: 1, width: 1280, segment_s: 300 });
        assert_eq!(c.ocr, OcrConfig { enabled: true, video_frame_interval_s: 30 });
        assert!(c.keystrokes.enabled);
        assert_eq!(c.upload.batch_interval_s, 30);
    }

    #[test]
    fn empty_override_leaves_defaults() {
        let mut c = AgentConfig::default();
        c.apply_overrides(&serde_json::json!({})).unwrap();
        assert_eq!(c, AgentConfig::default());
    }

    #[test]
    fn nested_override_merges_key_by_key() {
        let mut c = AgentConfig::default();
        c.apply_overrides(&serde_json::json!({
            "screenshot_interval_s": 600,
            "video": { "fps": 2 },
            "stealth": true,
            "timezone": "Asia/Dhaka"
        }))
        .unwrap();
        assert_eq!(c.screenshot_interval_s, 600);
        assert_eq!(c.video.fps, 2);
        // Untouched nested key keeps its default.
        assert_eq!(c.video.width, 1280);
        assert!(c.stealth);
        assert_eq!(c.timezone, "Asia/Dhaka");
    }

    #[test]
    fn identity_load_returns_none_when_absent() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.json");
        assert_eq!(DeviceIdentity::load(&path).unwrap(), None);
    }

    #[test]
    fn identity_save_then_load_round_trips() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.json");
        let id = DeviceIdentity { device_id: "dev-1".into(), device_key: "abc123".into() };
        id.save(&path).unwrap();
        assert_eq!(DeviceIdentity::load(&path).unwrap(), Some(id));
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core config::`
Expected: PASS — `test result: ok. 5 passed`.

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/config.rs && git commit -m "feat(agent): config defaults, deep-merge overrides, persisted identity"
```

---

### Task 6: `queue` module — durable FIFO with 2 GB cap and drop policy

**Files:**
- Modify: `agent/crates/argus-core/src/queue.rs`

The queue holds two FIFO streams on disk: **events** (never dropped) and **media descriptors** (droppable). The cap applies to the total bytes of *pending media* (the large screenshot/video files awaiting upload); events are tiny and always kept. When enqueuing media would exceed the cap, the oldest **video** descriptors are dropped first (deleting their on-disk media files to reclaim space), then the oldest **screenshots**, until the new descriptor fits — exactly the design's policy. Each record is one JSON file named by a global, zero-padded, monotonically increasing sequence so a lexical directory sort equals FIFO order and survives restarts.

- [ ] **Step 1: Write the failing tests + implementation**

Write `agent/crates/argus-core/src/queue.rs`:

```rust
//! Durable on-disk FIFO queue. Events are never dropped; pending media is capped
//! (default 2 GB) and dropped oldest-video-first, then oldest-screenshot, exactly
//! as `docs/.../argus-phase1-design.md` §8 specifies.

use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::error::CoreError;
use crate::protocol::{Event, MediaKind, SessionInfo, UploadTrigger};

pub const DEFAULT_CAP_BYTES: u64 = 2 * 1024 * 1024 * 1024;

/// One queued event carries its session so the uploader can group a batch.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct QueuedEvent {
    pub session: SessionInfo,
    pub event: Event,
}

/// A captured media file awaiting the upload-url -> PUT -> upload-done flow.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct MediaDescriptor {
    pub kind: MediaKind,
    pub client_session_id: Uuid,
    pub start: DateTime<Utc>,
    #[serde(default)]
    pub end: Option<DateTime<Utc>>,
    pub monitor: u8,
    pub size: u64,
    pub sha256: String,
    pub trigger: UploadTrigger,
    /// Local file holding the bytes to upload.
    pub file_path: PathBuf,
}

pub struct Queue {
    events_dir: PathBuf,
    media_dir: PathBuf,
    cap_bytes: u64,
    next_seq: u64,
}

fn seq_name(seq: u64) -> String {
    format!("{seq:020}.json")
}

/// Highest sequence used across both dirs, so a single counter orders everything.
fn scan_max_seq(dirs: &[&Path]) -> Result<u64, CoreError> {
    let mut max = 0u64;
    for dir in dirs {
        if !dir.exists() {
            continue;
        }
        for entry in std::fs::read_dir(dir)? {
            let entry = entry?;
            if let Some(stem) = entry.path().file_stem().and_then(|s| s.to_str()) {
                if let Ok(n) = stem.parse::<u64>() {
                    max = max.max(n);
                }
            }
        }
    }
    Ok(max)
}

fn read_dir_sorted(dir: &Path) -> Result<Vec<(u64, PathBuf)>, CoreError> {
    let mut out = Vec::new();
    if dir.exists() {
        for entry in std::fs::read_dir(dir)? {
            let path = entry?.path();
            if let Some(stem) = path.file_stem().and_then(|s| s.to_str()) {
                if let Ok(n) = stem.parse::<u64>() {
                    out.push((n, path));
                }
            }
        }
    }
    out.sort_by_key(|(n, _)| *n);
    Ok(out)
}

impl Queue {
    pub fn open(root: &Path, cap_bytes: u64) -> Result<Self, CoreError> {
        let events_dir = root.join("events");
        let media_dir = root.join("media");
        std::fs::create_dir_all(&events_dir)?;
        std::fs::create_dir_all(&media_dir)?;
        let next_seq = scan_max_seq(&[&events_dir, &media_dir])? + 1;
        Ok(Queue { events_dir, media_dir, cap_bytes, next_seq })
    }

    fn take_seq(&mut self) -> u64 {
        let s = self.next_seq;
        self.next_seq += 1;
        s
    }

    fn write_record<T: Serialize>(dir: &Path, seq: u64, value: &T) -> Result<(), CoreError> {
        let path = dir.join(seq_name(seq));
        let tmp = path.with_extension("tmp");
        std::fs::write(&tmp, serde_json::to_vec(value)?)?;
        std::fs::rename(&tmp, &path)?;
        Ok(())
    }

    /// Events are never dropped.
    pub fn push_event(&mut self, ev: &QueuedEvent) -> Result<(), CoreError> {
        let seq = self.take_seq();
        Self::write_record(&self.events_dir, seq, ev)
    }

    pub fn events(&self) -> Result<Vec<(u64, QueuedEvent)>, CoreError> {
        let mut out = Vec::new();
        for (seq, path) in read_dir_sorted(&self.events_dir)? {
            out.push((seq, serde_json::from_slice(&std::fs::read(&path)?)?));
        }
        Ok(out)
    }

    /// Remove an event after it has been uploaded.
    pub fn ack_event(&self, seq: u64) -> Result<(), CoreError> {
        remove_if_exists(&self.events_dir.join(seq_name(seq)))
    }

    fn media_entries(&self) -> Result<Vec<(u64, MediaDescriptor)>, CoreError> {
        let mut out = Vec::new();
        for (seq, path) in read_dir_sorted(&self.media_dir)? {
            out.push((seq, serde_json::from_slice(&std::fs::read(&path)?)?));
        }
        Ok(out)
    }

    pub fn media_pending(&self) -> Result<Vec<(u64, MediaDescriptor)>, CoreError> {
        self.media_entries()
    }

    /// Total bytes of pending media (what the cap governs).
    pub fn media_bytes(&self) -> Result<u64, CoreError> {
        Ok(self.media_entries()?.iter().map(|(_, m)| m.size).sum())
    }

    /// Remove a media descriptor and its referenced file after successful upload.
    pub fn ack_media(&self, seq: u64) -> Result<(), CoreError> {
        if let Some(m) = self.media_entries()?.into_iter().find(|(s, _)| *s == seq).map(|(_, m)| m) {
            remove_if_exists(&m.file_path)?;
        }
        remove_if_exists(&self.media_dir.join(seq_name(seq)))
    }

    /// Enqueue a media descriptor, dropping oldest video then oldest screenshot to
    /// stay within the cap. Returns the descriptors that were dropped (their files
    /// already deleted). If the new descriptor alone exceeds the cap even after
    /// dropping everything droppable, it is not stored and is returned as dropped.
    pub fn push_media(
        &mut self,
        desc: &MediaDescriptor,
    ) -> Result<Vec<MediaDescriptor>, CoreError> {
        let mut dropped = Vec::new();
        // Drop videos (oldest first), then screenshots (oldest first), until it fits.
        for pass in [MediaKind::Video, MediaKind::Screenshot] {
            while self.media_bytes()? + desc.size > self.cap_bytes {
                let victim = self
                    .media_entries()?
                    .into_iter()
                    .filter(|(_, m)| m.kind == pass)
                    .min_by_key(|(s, _)| *s);
                match victim {
                    Some((seq, m)) => {
                        remove_if_exists(&m.file_path)?;
                        remove_if_exists(&self.media_dir.join(seq_name(seq)))?;
                        dropped.push(m);
                    }
                    None => break,
                }
            }
        }
        if self.media_bytes()? + desc.size > self.cap_bytes {
            // Still does not fit (single file larger than cap): refuse to store it.
            dropped.push(desc.clone());
            return Ok(dropped);
        }
        let seq = self.take_seq();
        Self::write_record(&self.media_dir, seq, desc)?;
        Ok(dropped)
    }
}

fn remove_if_exists(path: &Path) -> Result<(), CoreError> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{ActivityEvent, Event, SessionInfo};

    fn dt(s: &str) -> DateTime<Utc> {
        s.parse().unwrap()
    }

    fn session() -> SessionInfo {
        SessionInfo {
            client_session_id: Uuid::nil(),
            sid: "S-1".into(),
            username: "alice".into(),
            domain: String::new(),
            started_at: dt("2026-11-24T09:00:00Z"),
            ended_at: None,
        }
    }

    fn activity(id: u128) -> QueuedEvent {
        QueuedEvent {
            session: session(),
            event: Event::Activity(ActivityEvent {
                event_id: Uuid::from_u128(id),
                start: dt("2026-11-24T09:00:00Z"),
                end: dt("2026-11-24T09:00:10Z"),
                app: "a.exe".into(),
                title: String::new(),
                url: String::new(),
                idle: false,
            }),
        }
    }

    /// Create a media descriptor whose backing file exists on disk.
    fn media(dir: &Path, kind: MediaKind, size: u64, tag: &str) -> MediaDescriptor {
        let file_path = dir.join(format!("{tag}.bin"));
        std::fs::write(&file_path, vec![0u8; 1]).unwrap();
        MediaDescriptor {
            kind,
            client_session_id: Uuid::nil(),
            start: dt("2026-11-24T09:00:00Z"),
            end: None,
            monitor: 0,
            size,
            sha256: "0".repeat(64),
            trigger: UploadTrigger::Interval,
            file_path,
        }
    }

    #[test]
    fn events_are_fifo_and_survive_reopen() {
        let dir = tempfile::tempdir().unwrap();
        {
            let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
            q.push_event(&activity(1)).unwrap();
            q.push_event(&activity(2)).unwrap();
        }
        let q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        let evs = q.events().unwrap();
        assert_eq!(evs.len(), 2);
        assert_eq!(evs[0].1, activity(1));
        assert_eq!(evs[1].1, activity(2));
    }

    #[test]
    fn ack_event_removes_it() {
        let dir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        q.push_event(&activity(1)).unwrap();
        let seq = q.events().unwrap()[0].0;
        q.ack_event(seq).unwrap();
        assert!(q.events().unwrap().is_empty());
    }

    #[test]
    fn media_drops_oldest_video_before_any_screenshot() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();

        q.push_media(&media(files.path(), MediaKind::Video, 500, "v1")).unwrap();
        q.push_media(&media(files.path(), MediaKind::Screenshot, 400, "s1")).unwrap();
        // 900 used; adding a 400 video needs 300 freed -> drop oldest VIDEO (v1=500).
        let dropped =
            q.push_media(&media(files.path(), MediaKind::Video, 400, "v2")).unwrap();
        assert_eq!(dropped.len(), 1);
        assert_eq!(dropped[0].kind, MediaKind::Video);
        assert_eq!(dropped[0].size, 500);

        // Pending now: s1 (400) + v2 (400) = 800. The screenshot was kept.
        let pending: Vec<_> = q.media_pending().unwrap().into_iter().map(|(_, m)| m).collect();
        assert_eq!(q.media_bytes().unwrap(), 800);
        assert!(pending.iter().any(|m| m.kind == MediaKind::Screenshot && m.size == 400));
    }

    #[test]
    fn media_drops_screenshot_only_when_no_video_left() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();

        q.push_media(&media(files.path(), MediaKind::Screenshot, 500, "s1")).unwrap();
        q.push_media(&media(files.path(), MediaKind::Screenshot, 400, "s2")).unwrap();
        // 900 used, no videos; adding 400 screenshot -> drop oldest SCREENSHOT (s1).
        let dropped =
            q.push_media(&media(files.path(), MediaKind::Screenshot, 400, "s3")).unwrap();
        assert_eq!(dropped.len(), 1);
        assert_eq!(dropped[0].kind, MediaKind::Screenshot);
        assert_eq!(dropped[0].size, 500);
        assert_eq!(q.media_bytes().unwrap(), 800);
    }

    #[test]
    fn dropped_media_files_are_deleted_from_disk() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();
        let v1 = media(files.path(), MediaKind::Video, 900, "v1");
        let v1_path = v1.file_path.clone();
        q.push_media(&v1).unwrap();
        q.push_media(&media(files.path(), MediaKind::Video, 900, "v2")).unwrap();
        assert!(!v1_path.exists(), "dropped media file must be deleted to reclaim space");
    }

    #[test]
    fn events_never_dropped_even_under_media_pressure() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();
        q.push_event(&activity(1)).unwrap();
        for i in 0..5 {
            q.push_media(&media(files.path(), MediaKind::Video, 900, &format!("v{i}")))
                .unwrap();
        }
        assert_eq!(q.events().unwrap().len(), 1, "events are never dropped");
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core queue::`
Expected: PASS — `test result: ok. 6 passed`.

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/queue.rs && git commit -m "feat(agent): durable FIFO queue with 2GB cap and drop policy"
```

---

### Task 7: `clock` module — Clock, Sleeper, Backoff

**Files:**
- Modify: `agent/crates/argus-core/src/clock.rs`

- [ ] **Step 1: Write the failing tests + implementation**

Write `agent/crates/argus-core/src/clock.rs`:

```rust
//! Time and retry primitives. Real time and sleeping are behind traits so the
//! client's retry logic is tested deterministically with a fake clock and a fake
//! sleeper (no wall-clock delays in tests).

use std::time::Duration;

use chrono::{DateTime, Utc};

pub trait Clock: Send + Sync {
    fn now(&self) -> DateTime<Utc>;
    fn now_unix_secs(&self) -> i64 {
        self.now().timestamp()
    }
    /// The `X-Timestamp` header value: unix seconds as a decimal string.
    fn unix_timestamp_string(&self) -> String {
        self.now_unix_secs().to_string()
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> DateTime<Utc> {
        Utc::now()
    }
}

pub trait Sleeper: Send + Sync {
    fn sleep(&self, dur: Duration);
}

#[derive(Debug, Clone, Copy, Default)]
pub struct ThreadSleeper;

impl Sleeper for ThreadSleeper {
    fn sleep(&self, dur: Duration) {
        std::thread::sleep(dur);
    }
}

/// Exponential backoff: 1 s, doubling, capped at 5 min, per design §8.
#[derive(Debug, Clone, Copy)]
pub struct Backoff {
    current_ms: u64,
    min_ms: u64,
    max_ms: u64,
}

impl Default for Backoff {
    fn default() -> Self {
        Backoff { current_ms: 0, min_ms: 1_000, max_ms: 300_000 }
    }
}

impl Backoff {
    pub fn new() -> Self {
        Backoff::default()
    }

    /// The next delay to wait before retrying.
    pub fn next_delay(&mut self) -> Duration {
        self.current_ms = if self.current_ms == 0 {
            self.min_ms
        } else {
            (self.current_ms * 2).min(self.max_ms)
        };
        Duration::from_millis(self.current_ms)
    }

    /// Reset after a success.
    pub fn reset(&mut self) {
        self.current_ms = 0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_starts_at_one_second_and_doubles_to_five_minute_cap() {
        let mut b = Backoff::new();
        let secs: Vec<u64> = (0..10).map(|_| b.next_delay().as_secs()).collect();
        assert_eq!(secs, vec![1, 2, 4, 8, 16, 32, 64, 128, 256, 300]);
        // Stays capped.
        assert_eq!(b.next_delay().as_secs(), 300);
    }

    #[test]
    fn backoff_reset_restarts_at_one_second() {
        let mut b = Backoff::new();
        b.next_delay();
        b.next_delay();
        b.reset();
        assert_eq!(b.next_delay().as_secs(), 1);
    }

    #[test]
    fn system_clock_timestamp_string_is_decimal_seconds() {
        let ts = SystemClock.unix_timestamp_string();
        assert!(ts.chars().all(|c| c.is_ascii_digit()));
        assert!(ts.parse::<i64>().unwrap() > 1_700_000_000);
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core clock::`
Expected: PASS — `test result: ok. 3 passed`.

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/clock.rs && git commit -m "feat(agent): Clock/Sleeper traits and capped exponential Backoff"
```

---

### Task 8: `transport` module — HttpTransport, MessageSink, ReqwestTransport

**Files:**
- Modify: `agent/crates/argus-core/src/transport.rs`

- [ ] **Step 1: Write the failing tests + implementation**

Write `agent/crates/argus-core/src/transport.rs`:

```rust
//! Network seam. The client builds a fully-formed request (URL, headers, body)
//! and hands it to an `HttpTransport`; unit tests use a fake transport so no real
//! network is touched. `ReqwestTransport` is the production implementation. WS
//! frames go through `MessageSink` (real WS client is Plan 6).

use crate::error::CoreError;
use crate::protocol::AgentMessage;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpRequest {
    pub method: String,
    pub url: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpResponse {
    pub status: u16,
    pub body: Vec<u8>,
}

pub trait HttpTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError>;
}

/// Outbound WebSocket frames (heartbeat, graceful_shutdown). Plan 6 provides the
/// real sink; the core only needs to serialize and hand off.
pub trait MessageSink {
    fn send_message(&self, msg: &AgentMessage) -> Result<(), CoreError>;
}

/// Production HTTP transport (blocking reqwest + rustls; no tokio needed in core).
pub struct ReqwestTransport {
    client: reqwest::blocking::Client,
}

impl ReqwestTransport {
    pub fn new() -> Result<Self, CoreError> {
        let client = reqwest::blocking::Client::builder()
            .build()
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        Ok(ReqwestTransport { client })
    }
}

impl HttpTransport for ReqwestTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
        let method = reqwest::Method::from_bytes(req.method.as_bytes())
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        let mut builder = self.client.request(method, &req.url).body(req.body.clone());
        for (k, v) in &req.headers {
            builder = builder.header(k, v);
        }
        let resp = builder.send().map_err(|e| CoreError::Transport(e.to_string()))?;
        let status = resp.status().as_u16();
        let body = resp.bytes().map_err(|e| CoreError::Transport(e.to_string()))?.to_vec();
        Ok(HttpResponse { status, body })
    }
}

#[cfg(test)]
pub mod testing {
    //! Shared fakes for client tests.
    use std::cell::RefCell;
    use std::collections::VecDeque;

    use super::*;

    /// Returns scripted responses in order and records every request it saw.
    pub struct FakeTransport {
        pub responses: RefCell<VecDeque<Result<HttpResponse, CoreError>>>,
        pub seen: RefCell<Vec<HttpRequest>>,
    }

    impl FakeTransport {
        pub fn new(responses: Vec<Result<HttpResponse, CoreError>>) -> Self {
            FakeTransport {
                responses: RefCell::new(responses.into()),
                seen: RefCell::new(Vec::new()),
            }
        }

        pub fn ok(status: u16, body: &str) -> Result<HttpResponse, CoreError> {
            Ok(HttpResponse { status, body: body.as_bytes().to_vec() })
        }
    }

    impl HttpTransport for FakeTransport {
        fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
            self.seen.borrow_mut().push(req.clone());
            self.responses
                .borrow_mut()
                .pop_front()
                .expect("FakeTransport ran out of scripted responses")
        }
    }

    /// Records every message handed to it.
    #[derive(Default)]
    pub struct FakeSink {
        pub sent: RefCell<Vec<AgentMessage>>,
    }

    impl MessageSink for FakeSink {
        fn send_message(&self, msg: &AgentMessage) -> Result<(), CoreError> {
            self.sent.borrow_mut().push(msg.clone());
            Ok(())
        }
    }

    #[test]
    fn fake_transport_returns_scripted_then_records() {
        let t = FakeTransport::new(vec![FakeTransport::ok(200, "hi")]);
        let req = HttpRequest {
            method: "GET".into(),
            url: "http://x/".into(),
            headers: vec![],
            body: vec![],
        };
        let resp = t.send(&req).unwrap();
        assert_eq!(resp.status, 200);
        assert_eq!(t.seen.borrow().len(), 1);
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core transport::`
Expected: PASS — `test result: ok. 1 passed` (the fake-transport smoke test).

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/transport.rs && git commit -m "feat(agent): HttpTransport/MessageSink seams with reqwest impl and fakes"
```

---

### Task 9: `client` — enrollment and signed requests (happy path)

**Files:**
- Modify: `agent/crates/argus-core/src/client.rs`

- [ ] **Step 1: Write the failing tests + implementation**

Write `agent/crates/argus-core/src/client.rs`:

```rust
//! Orchestrates the agent's server flows over the transport/clock/sleeper seams:
//! enroll, send events, refresh config, request/complete uploads, and (via a
//! MessageSink) heartbeat and graceful shutdown. Retries on transient failures
//! with capped exponential backoff. Idempotency is carried by `event_id`s already
//! present in each batch, so a retried batch is safe.

use crate::clock::{Backoff, Clock, Sleeper};
use crate::config::DeviceIdentity;
use crate::crypto::sign;
use crate::error::CoreError;
use crate::protocol::{
    AgentConfig, AgentMessage, EnrollRequest, EnrollResponse, EventBatch, GracefulShutdown,
    Heartbeat, UploadDoneRequest, UploadDoneResponse, UploadUrlRequest, UploadUrlResponse,
};
use crate::transport::{HttpRequest, HttpResponse, HttpTransport, MessageSink};
use serde_json::{Map, Value};

pub struct Client<T: HttpTransport, C: Clock, S: Sleeper> {
    transport: T,
    clock: C,
    sleeper: S,
    base_url: String,
    identity: Option<DeviceIdentity>,
    max_retries: u32,
}

const ENROLL_PATH: &str = "/api/agent/enroll";
const EVENTS_PATH: &str = "/api/agent/events";
const CONFIG_PATH: &str = "/api/agent/config";
const UPLOAD_URL_PATH: &str = "/api/agent/upload-url";
const UPLOAD_DONE_PATH: &str = "/api/agent/upload-done";

impl<T: HttpTransport, C: Clock, S: Sleeper> Client<T, C, S> {
    pub fn new(transport: T, clock: C, sleeper: S, base_url: impl Into<String>) -> Self {
        Client {
            transport,
            clock,
            sleeper,
            base_url: base_url.into(),
            identity: None,
            max_retries: 5,
        }
    }

    /// Restore a previously persisted identity (skip enroll).
    pub fn with_identity(mut self, identity: DeviceIdentity) -> Self {
        self.identity = Some(identity);
        self
    }

    pub fn identity(&self) -> Option<&DeviceIdentity> {
        self.identity.as_ref()
    }

    fn url(&self, path: &str) -> String {
        format!("{}{}", self.base_url.trim_end_matches('/'), path)
    }

    /// Classify a response: 2xx -> Ok(body); 429/5xx -> Transient; other -> Server.
    fn classify(resp: HttpResponse) -> Result<Vec<u8>, CoreError> {
        match resp.status {
            200..=299 => Ok(resp.body),
            429 | 500..=599 => Err(CoreError::Transient { status: resp.status }),
            other => Err(CoreError::Server {
                status: other,
                body: String::from_utf8_lossy(&resp.body).into_owned(),
            }),
        }
    }

    /// Run `attempt` with retries on retryable errors, sleeping on a capped backoff.
    fn with_retries<F>(&self, mut attempt: F) -> Result<Vec<u8>, CoreError>
    where
        F: FnMut() -> Result<Vec<u8>, CoreError>,
    {
        let mut backoff = Backoff::new();
        let mut tries = 0u32;
        loop {
            match attempt() {
                Ok(body) => return Ok(body),
                Err(e) if e.is_retryable() && tries < self.max_retries => {
                    tries += 1;
                    self.sleeper.sleep(backoff.next_delay());
                }
                Err(e) => return Err(e),
            }
        }
    }

    /// Build the signed headers for an authenticated request over `path`.
    fn signed_headers(&self, method: &str, path: &str, body: &[u8]) -> Result<Vec<(String, String)>, CoreError> {
        let id = self.identity.as_ref().ok_or(CoreError::NotEnrolled)?;
        let ts = self.clock.unix_timestamp_string();
        let sig = sign(&id.device_key, method, path, &ts, body);
        Ok(vec![
            ("Authorization".into(), format!("Device {}:{}", id.device_id, sig)),
            ("X-Timestamp".into(), ts),
            ("Content-Type".into(), "application/json".into()),
        ])
    }

    fn signed_json(&self, method: &str, path: &str, body: Vec<u8>) -> Result<Vec<u8>, CoreError> {
        let headers = self.signed_headers(method, path, &body)?;
        let req = HttpRequest { method: method.into(), url: self.url(path), headers, body };
        self.with_retries(|| Self::classify(self.transport.send(&req)?))
    }

    /// Enroll (unauthenticated). On success the identity is stored in the client;
    /// the caller persists it with `DeviceIdentity::save`.
    pub fn enroll(&mut self, req: &EnrollRequest) -> Result<EnrollResponse, CoreError> {
        let body = serde_json::to_vec(req)?;
        let url = self.url(ENROLL_PATH);
        let headers = vec![("Content-Type".to_string(), "application/json".to_string())];
        let request = HttpRequest { method: "POST".into(), url, headers, body };
        let bytes = self.with_retries(|| Self::classify(self.transport.send(&request)?))?;
        let resp: EnrollResponse = serde_json::from_slice(&bytes)?;
        self.identity = Some(DeviceIdentity {
            device_id: resp.device_id.clone(),
            device_key: resp.device_key.clone(),
        });
        Ok(resp)
    }

    pub fn send_events(&self, batch: &EventBatch) -> Result<(), CoreError> {
        self.signed_json("POST", EVENTS_PATH, serde_json::to_vec(batch)?)?;
        Ok(())
    }

    pub fn refresh_config(&self) -> Result<AgentConfig, CoreError> {
        let bytes = self.signed_json("GET", CONFIG_PATH, Vec::new())?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    pub fn request_upload_url(&self, req: &UploadUrlRequest) -> Result<UploadUrlResponse, CoreError> {
        let bytes = self.signed_json("POST", UPLOAD_URL_PATH, serde_json::to_vec(req)?)?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    pub fn complete_upload(&self, req: &UploadDoneRequest) -> Result<UploadDoneResponse, CoreError> {
        let bytes = self.signed_json("POST", UPLOAD_DONE_PATH, serde_json::to_vec(req)?)?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    /// Heartbeat frame for the WS sink (Plan 6 delivers it over `/ws/agent`).
    pub fn heartbeat(&self, sink: &dyn MessageSink, health: Map<String, Value>) -> Result<(), CoreError> {
        let id = self.identity.as_ref().ok_or(CoreError::NotEnrolled)?;
        sink.send_message(&AgentMessage::Heartbeat(Heartbeat {
            device_id: id.device_id.clone(),
            sent_at: self.clock.now(),
            health,
        }))
    }

    /// Graceful-shutdown frame: its presence tells the server this stop was normal.
    pub fn graceful_shutdown(&self, sink: &dyn MessageSink, reason: impl Into<String>) -> Result<(), CoreError> {
        let id = self.identity.as_ref().ok_or(CoreError::NotEnrolled)?;
        sink.send_message(&AgentMessage::GracefulShutdown(GracefulShutdown {
            device_id: id.device_id.clone(),
            at: self.clock.now(),
            reason: reason.into(),
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::clock::Clock;
    use crate::transport::testing::FakeTransport;
    use chrono::{DateTime, TimeZone, Utc};
    use std::cell::RefCell;
    use std::time::Duration;

    struct FixedClock(DateTime<Utc>);
    impl Clock for FixedClock {
        fn now(&self) -> DateTime<Utc> {
            self.0
        }
    }

    #[derive(Default)]
    struct RecordingSleeper(RefCell<Vec<Duration>>);
    impl crate::clock::Sleeper for RecordingSleeper {
        fn sleep(&self, dur: Duration) {
            self.0.borrow_mut().push(dur);
        }
    }

    fn clock_at(secs: i64) -> FixedClock {
        FixedClock(Utc.timestamp_opt(secs, 0).unwrap())
    }

    const ENROLL_BODY: &str = r#"{
        "device_id":"b3f1c2a4-0000-4000-8000-000000000001",
        "device_key":"2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06",
        "config":{
            "poll_interval_s":1,"idle_threshold_s":180,"screenshot_interval_s":300,"heartbeat_s":30,
            "video":{"enabled":true,"fps":1,"width":1280,"segment_s":300},
            "ocr":{"enabled":true,"video_frame_interval_s":30},
            "keystrokes":{"enabled":true},
            "privacy":{"apps":[],"url_patterns":[]},
            "upload":{"batch_interval_s":30},
            "stealth":true,"timezone":"Asia/Dhaka","uninstall_password_hash":""
        }
    }"#;

    #[test]
    fn enroll_stores_identity_and_sends_unauthenticated() {
        let t = FakeTransport::new(vec![FakeTransport::ok(201, ENROLL_BODY)]);
        let mut client = Client::new(t, clock_at(1_764_000_000), RecordingSleeper::default(), "https://argus.example");
        let req = EnrollRequest {
            token: "tok".into(),
            hostname: "PC-1".into(),
            os_version: "Windows 11".into(),
            agent_version: "0.1.0".into(),
        };
        let resp = client.enroll(&req).unwrap();
        assert_eq!(resp.device_id, "b3f1c2a4-0000-4000-8000-000000000001");
        assert_eq!(resp.config.timezone, "Asia/Dhaka");
        assert!(resp.config.stealth);
        let id = client.identity().unwrap();
        assert_eq!(id.device_key, "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06");
        // Enroll carries no Authorization header.
        let seen = client.transport.seen.borrow();
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0].url, "https://argus.example/api/agent/enroll");
        assert!(seen[0].headers.iter().all(|(k, _)| k != "Authorization"));
    }

    #[test]
    fn signed_request_has_server_parity_signature_and_timestamp() {
        let t = FakeTransport::new(vec![FakeTransport::ok(200, "{}")]);
        let identity = DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        };
        let client = Client::new(t, clock_at(1_764_000_000), RecordingSleeper::default(), "https://argus.example/")
            .with_identity(identity.clone());

        // Reuse the crypto test-vector body so we can assert the exact signature.
        let body =
            br#"{"session":{"client_session_id":"11111111-2222-4333-8444-555555555555"},"events":[]}"#
                .to_vec();
        let headers = client.signed_headers("POST", EVENTS_PATH, &body).unwrap();
        let auth = headers.iter().find(|(k, _)| k == "Authorization").unwrap();
        assert_eq!(
            auth.1,
            "Device b3f1c2a4-0000-4000-8000-000000000001:1221fa1ecd6fbdfa6703bb99a180be3e8f84ffb11da95634e18f70ea2cff1169"
        );
        let ts = headers.iter().find(|(k, _)| k == "X-Timestamp").unwrap();
        assert_eq!(ts.1, "1764000000");
    }

    #[test]
    fn signed_request_before_enroll_is_not_enrolled_error() {
        let t = FakeTransport::new(vec![]);
        let client = Client::new(t, clock_at(1_764_000_000), RecordingSleeper::default(), "https://argus.example");
        let err = client.refresh_config().unwrap_err();
        assert!(matches!(err, CoreError::NotEnrolled));
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core client::tests`
Expected: PASS — `test result: ok. 3 passed`. The signature `1221fa1e...` must match the Task 2 crypto vector exactly (same body, path, timestamp, key).

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/client.rs && git commit -m "feat(agent): client enroll + signed requests with server-parity auth"
```

---

### Task 10: `client` — retries/backoff, uploads, heartbeat, graceful shutdown

**Files:**
- Modify: `agent/crates/argus-core/src/client.rs` (append tests only — the methods already exist from Task 9)

> **Decision note (flagged to the caller):** the brief described heartbeat and graceful_shutdown as "over the trait, with retries". Per design §3 those are `/ws/agent` WebSocket frames, not HTTP requests, so they go through the `MessageSink` seam (fire-and-forget here; the real WS client in Plan 6 owns delivery/retry). HTTP-side health still travels on the events batch's optional `health` object, which *is* over `HttpTransport` and retried.

- [ ] **Step 1: Write the failing tests**

Append to the `#[cfg(test)] mod tests` block in `agent/crates/argus-core/src/client.rs`:

```rust
    use crate::protocol::{
        ActivityEvent, Event, EventBatch, GracefulShutdown, MediaKind, SessionInfo, UploadDoneRequest,
        UploadTrigger, UploadUrlRequest,
    };
    use crate::transport::MessageSink;
    use uuid::Uuid;

    fn enrolled_client(
        responses: Vec<Result<crate::transport::HttpResponse, CoreError>>,
    ) -> Client<FakeTransport, FixedClock, RecordingSleeper> {
        let identity = DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        };
        Client::new(
            FakeTransport::new(responses),
            clock_at(1_764_000_000),
            RecordingSleeper::default(),
            "https://argus.example",
        )
        .with_identity(identity)
    }

    fn sample_batch() -> EventBatch {
        EventBatch {
            session: SessionInfo {
                client_session_id: Uuid::nil(),
                sid: "S-1".into(),
                username: "alice".into(),
                domain: String::new(),
                started_at: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
                ended_at: None,
            },
            events: vec![Event::Activity(ActivityEvent {
                event_id: Uuid::from_u128(1),
                start: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
                end: Utc.timestamp_opt(1_764_000_010, 0).unwrap(),
                app: "a.exe".into(),
                title: String::new(),
                url: String::new(),
                idle: false,
            })],
            health: None,
        }
    }

    #[test]
    fn send_events_retries_transient_then_succeeds_with_backoff() {
        let client = enrolled_client(vec![
            Err(CoreError::Transport("connection reset".into())), // network failure
            FakeTransport::ok(503, "unavailable"),                // transient status
            FakeTransport::ok(200, "{}"),                         // success
        ]);
        client.send_events(&sample_batch()).unwrap();
        // Three attempts total; two sleeps on the 1s,2s backoff.
        assert_eq!(client.transport.seen.borrow().len(), 3);
        let slept: Vec<u64> = client.sleeper.0.borrow().iter().map(|d| d.as_secs()).collect();
        assert_eq!(slept, vec![1, 2]);
    }

    #[test]
    fn send_events_does_not_retry_permanent_4xx() {
        let client = enrolled_client(vec![FakeTransport::ok(400, r#"{"detail":"bad batch"}"#)]);
        let err = client.send_events(&sample_batch()).unwrap_err();
        assert!(matches!(err, CoreError::Server { status: 400, .. }));
        assert_eq!(client.transport.seen.borrow().len(), 1, "no retry on 4xx");
        assert!(client.sleeper.0.borrow().is_empty());
    }

    #[test]
    fn send_events_gives_up_after_max_retries() {
        // max_retries = 5 -> 6 attempts, 5 sleeps, then the last error surfaces.
        let client = enrolled_client(vec![
            FakeTransport::ok(500, "x"),
            FakeTransport::ok(500, "x"),
            FakeTransport::ok(500, "x"),
            FakeTransport::ok(500, "x"),
            FakeTransport::ok(500, "x"),
            FakeTransport::ok(500, "x"),
        ]);
        let err = client.send_events(&sample_batch()).unwrap_err();
        assert!(matches!(err, CoreError::Transient { status: 500 }));
        assert_eq!(client.transport.seen.borrow().len(), 6);
        assert_eq!(client.sleeper.0.borrow().len(), 5);
    }

    #[test]
    fn upload_url_then_done_flow() {
        let url_body = r#"{"already_uploaded":false,"url":"https://s3/put","method":"PUT",
            "headers":{"Content-Type":"video/mp4"},"upload_token":"tok.signed"}"#;
        let done_body = r#"{"id":42,"created":true}"#;
        let client = enrolled_client(vec![
            FakeTransport::ok(200, url_body),
            FakeTransport::ok(201, done_body),
        ]);
        let got = client
            .request_upload_url(&UploadUrlRequest {
                kind: MediaKind::Video,
                client_session_id: Uuid::nil(),
                start: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
                end: Some(Utc.timestamp_opt(1_764_000_300, 0).unwrap()),
                monitor: 0,
                size: 1024,
                sha256: "0".repeat(64),
                trigger: UploadTrigger::Interval,
            })
            .unwrap();
        assert!(!got.already_uploaded);
        assert_eq!(got.upload_token.as_deref(), Some("tok.signed"));

        let done = client
            .complete_upload(&UploadDoneRequest { upload_token: "tok.signed".into() })
            .unwrap();
        assert_eq!(done.id, 42);
        assert!(done.created);
    }

    #[test]
    fn heartbeat_and_graceful_shutdown_go_through_the_sink() {
        let client = enrolled_client(vec![]);
        let sink = crate::transport::testing::FakeSink::default();
        let mut health = serde_json::Map::new();
        health.insert("crashes".into(), serde_json::json!(0));
        client.heartbeat(&sink, health).unwrap();
        client.graceful_shutdown(&sink, "service stop").unwrap();

        let sent = sink.sent.borrow();
        assert_eq!(sent.len(), 2);
        assert!(matches!(sent[0], AgentMessage::Heartbeat(_)));
        match &sent[1] {
            AgentMessage::GracefulShutdown(GracefulShutdown { device_id, reason, .. }) => {
                assert_eq!(device_id, "b3f1c2a4-0000-4000-8000-000000000001");
                assert_eq!(reason, "service stop");
            }
            _ => panic!("expected graceful_shutdown"),
        }
        // No HTTP traffic for WS frames.
        assert!(client.transport.seen.borrow().is_empty());
    }
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core client::tests`
Expected: PASS — all Task 9 + Task 10 client tests (8 total) pass. If the retry test's sleep counts are off, confirm `with_retries` sleeps *before* each retry and `max_retries = 5`.

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/client.rs && git commit -m "feat(agent): client retries/backoff, upload flow, WS heartbeat/shutdown"
```

---

### Task 11: `activity` — WindowSource trait and ActivityTracker

**Files:**
- Modify: `agent/crates/argus-core/src/activity.rs`

Pure aggregation: fold a stream of observations into activity spans, start a new span on any change of `(app, title, url, idle)`, close a span at the moment of change, and split so no span exceeds 900 s even without a change. `event_id` (UUIDv7) is assigned when a span is turned into a protocol `ActivityEvent` at enqueue time, keeping the tracker deterministic and testable.

- [ ] **Step 1: Write the failing tests + implementation**

Write `agent/crates/argus-core/src/activity.rs`:

```rust
//! Pure activity aggregation. The real Windows window/idle source is Plan 6; here
//! we define the `WindowSource` trait and the tracker, tested with a fake source.

use chrono::{DateTime, Duration, Utc};
use uuid::Uuid;

use crate::protocol::ActivityEvent;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WindowInfo {
    pub app: String,
    pub title: String,
    pub url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Observation {
    pub at: DateTime<Utc>,
    pub window: WindowInfo,
    pub idle: bool,
}

/// A completed stretch of activity. `event_id` is assigned later (at enqueue).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ActivitySpan {
    pub start: DateTime<Utc>,
    pub end: DateTime<Utc>,
    pub app: String,
    pub title: String,
    pub url: String,
    pub idle: bool,
}

impl ActivitySpan {
    pub fn into_event(self, event_id: Uuid) -> ActivityEvent {
        ActivityEvent {
            event_id,
            start: self.start,
            end: self.end,
            app: self.app,
            title: self.title,
            url: self.url,
            idle: self.idle,
        }
    }

    /// Assign a fresh UUIDv7 and convert. (Convenience for the uploader.)
    pub fn into_event_v7(self) -> ActivityEvent {
        self.into_event(Uuid::now_v7())
    }
}

/// The source of foreground-window/idle observations. Windows impl is Plan 6.
pub trait WindowSource {
    fn poll(&mut self) -> Option<Observation>;
}

pub struct ActivityTracker {
    max_span: Duration,
    current: Option<ActivitySpan>,
}

impl ActivityTracker {
    pub fn new(max_span_secs: i64) -> Self {
        ActivityTracker { max_span: Duration::seconds(max_span_secs), current: None }
    }

    fn key_differs(span: &ActivitySpan, obs: &Observation) -> bool {
        span.app != obs.window.app
            || span.title != obs.window.title
            || span.url != obs.window.url
            || span.idle != obs.idle
    }

    fn start_span(obs: &Observation) -> ActivitySpan {
        ActivitySpan {
            start: obs.at,
            end: obs.at,
            app: obs.window.app.clone(),
            title: obs.window.title.clone(),
            url: obs.window.url.clone(),
            idle: obs.idle,
        }
    }

    /// Feed one observation. Returns any spans completed by this observation
    /// (0, 1, or more if a long same-window stretch had to be split at 900 s).
    pub fn observe(&mut self, obs: Observation) -> Vec<ActivitySpan> {
        match self.current.take() {
            None => {
                self.current = Some(Self::start_span(&obs));
                Vec::new()
            }
            Some(mut span) if Self::key_differs(&span, &obs) => {
                // Window changed: close the old span at the moment of change.
                span.end = obs.at;
                let mut out = Self::split(span, self.max_span);
                self.current = Some(Self::start_span(&obs));
                out.drain(..).collect()
            }
            Some(mut span) => {
                // Same window: extend, emitting full 900 s chunks, keeping the tail open.
                span.end = obs.at;
                let mut completed = Vec::new();
                while span.end - span.start > self.max_span {
                    let cut = span.start + self.max_span;
                    let mut chunk = span.clone();
                    chunk.end = cut;
                    completed.push(chunk);
                    span.start = cut;
                }
                self.current = Some(span);
                completed
            }
        }
    }

    /// Emit the in-progress span (e.g. at a batch flush), splitting if needed.
    pub fn flush(&mut self) -> Vec<ActivitySpan> {
        match self.current.take() {
            Some(span) => Self::split(span, self.max_span),
            None => Vec::new(),
        }
    }

    /// Split a completed span into pieces no longer than `max`.
    fn split(span: ActivitySpan, max: Duration) -> Vec<ActivitySpan> {
        let mut out = Vec::new();
        let mut span = span;
        while span.end - span.start > max {
            let cut = span.start + max;
            let mut chunk = span.clone();
            chunk.end = cut;
            out.push(chunk);
            span.start = cut;
        }
        out.push(span);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dt(secs: i64) -> DateTime<Utc> {
        use chrono::TimeZone;
        Utc.timestamp_opt(1_764_000_000 + secs, 0).unwrap()
    }

    fn obs(secs: i64, app: &str, idle: bool) -> Observation {
        Observation {
            at: dt(secs),
            window: WindowInfo { app: app.into(), title: String::new(), url: String::new() },
            idle,
        }
    }

    /// A fake source that replays a scripted list of observations.
    struct FakeSource {
        items: std::collections::VecDeque<Observation>,
    }
    impl FakeSource {
        fn new(items: Vec<Observation>) -> Self {
            FakeSource { items: items.into() }
        }
    }
    impl WindowSource for FakeSource {
        fn poll(&mut self) -> Option<Observation> {
            self.items.pop_front()
        }
    }

    #[test]
    fn same_window_folds_into_one_span_on_flush() {
        let mut t = ActivityTracker::new(900);
        let mut src = FakeSource::new(vec![obs(0, "a.exe", false), obs(10, "a.exe", false), obs(20, "a.exe", false)]);
        let mut completed = Vec::new();
        while let Some(o) = src.poll() {
            completed.extend(t.observe(o));
        }
        assert!(completed.is_empty(), "no change, nothing completed mid-stream");
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].start, dt(0));
        assert_eq!(flushed[0].end, dt(20));
        assert_eq!(flushed[0].app, "a.exe");
    }

    #[test]
    fn window_change_closes_previous_span_at_change_moment() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        let completed = t.observe(obs(30, "b.exe", false));
        assert_eq!(completed.len(), 1);
        assert_eq!(completed[0].app, "a.exe");
        assert_eq!(completed[0].start, dt(0));
        assert_eq!(completed[0].end, dt(30));
        // The new window's span is in progress.
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].app, "b.exe");
        assert_eq!(flushed[0].start, dt(30));
    }

    #[test]
    fn idle_transition_starts_a_new_span() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        let completed = t.observe(obs(200, "a.exe", true)); // same app, now idle
        assert_eq!(completed.len(), 1);
        assert!(!completed[0].idle);
        let flushed = t.flush();
        assert!(flushed[0].idle);
    }

    #[test]
    fn long_same_window_is_split_at_900_seconds() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        // Jump 950 s later, same window: one full 900 s chunk completes, 50 s stays open.
        let completed = t.observe(obs(950, "a.exe", false));
        assert_eq!(completed.len(), 1);
        assert_eq!(completed[0].start, dt(0));
        assert_eq!(completed[0].end, dt(900));
        assert_eq!((completed[0].end - completed[0].start).num_seconds(), 900);
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].start, dt(900));
        assert_eq!(flushed[0].end, dt(950));
    }

    #[test]
    fn no_span_ever_exceeds_the_limit() {
        let mut t = ActivityTracker::new(900);
        t.observe(obs(0, "a.exe", false));
        let mut all = t.observe(obs(2500, "a.exe", false)); // 2500 s same window
        all.extend(t.flush());
        assert!(all.iter().all(|s| (s.end - s.start).num_seconds() <= 900));
        // 2500 = 900 + 900 + 700.
        assert_eq!(all.len(), 3);
    }

    #[test]
    fn span_converts_to_event_with_assigned_id() {
        let mut t = ActivityTracker::new(900);
        t.observe(obs(0, "chrome.exe", false));
        let span = t.flush().pop().unwrap();
        let id = Uuid::from_u128(7);
        let ev = span.into_event(id);
        assert_eq!(ev.event_id, id);
        assert_eq!(ev.app, "chrome.exe");
    }
}
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test -p argus-core activity::`
Expected: PASS — `test result: ok. 6 passed`.

- [ ] **Step 3: Format, lint, commit**

```bash
cd agent && . "$HOME/.cargo/env" && cargo fmt && cargo clippy -p argus-core --all-targets -- -D warnings && git add crates/argus-core/src/activity.rs && git commit -m "feat(agent): pure ActivityTracker with 900s splitting and flush"
```

---

### Task 12: Workspace-wide verification and final gate

**Files:** none (verification only)

- [ ] **Step 1: Full test suite**

Run: `cd agent && . "$HOME/.cargo/env" && cargo test --workspace`
Expected: PASS — all modules (`activity`, `client`, `clock`, `config`, `crypto`, `error`, `protocol`, `queue`, `transport`) green, roughly 40 tests, `0 failed`.

- [ ] **Step 2: Format check and lint gate**

Run (one line): `cd agent && . "$HOME/.cargo/env" && cargo fmt --all --check && cargo clippy --workspace --all-targets -- -D warnings`
Expected: `cargo fmt --check` prints nothing and exits 0; `cargo clippy` exits 0 with no warnings.

- [ ] **Step 3: Confirm no Windows crates and no forbidden items crept in**

Run (one line): `cd agent && grep -RniE "winapi|\bwindows\b *=|SetFileAttributes|HIDDEN|SE_DACL|av[- ]?exclus|Add-MpPreference|Set-MpPreference|DefenderExclusion" crates Cargo.toml && echo "FOUND — review against SAFETY.md" || echo "clean: no Windows crates or forbidden concealment/anti-AV items"`
Expected: `clean: ...`. If anything is found, it must be removed — it violates the safety boundary; only trait definitions and fakes belong here.

- [ ] **Step 4: Commit any formatting fixes (if Step 2 changed files)**

```bash
cd agent && . "$HOME/.cargo/env" && git diff --quiet || (git add -A && git commit -m "chore(agent): cargo fmt across argus-core")
```

Expected: either "nothing to commit" or a formatting commit.

---

## Self-Review

**Spec coverage (brief + design §4 / §8):**
- Toolchain via rustup, pinned `rust-toolchain.toml`, workspace + `argus-core`, `.gitignore target/`, host `cargo` — Task 1.
- `crypto` server parity + Python-derived vector — Task 2.
- `protocol` serde for enroll/config/batch (activity/keystrokes/screen_text/tamper)/upload-url/upload-done/heartbeat/graceful_shutdown; round-trip + known-good JSON — Task 4.
- `config` defaults = `DEFAULT_CAPTURE_CONFIG`, deep-merge, persisted identity — Task 5.
- `queue` durable FIFO, 2 GB cap, drop oldest video then screenshot, never drop events — Task 6.
- `clock`/retry monotonic backoff 1 s→5 min, timestamp helper — Task 7.
- `HttpTransport` trait + fake + reqwest; `MessageSink` — Task 8.
- `client` enroll/persist, events, config refresh, uploads, heartbeat, graceful_shutdown over the seams, retries, idempotent `event_id`s — Tasks 9–10.
- `ActivityTracker` + `WindowSource`, 900 s splitting, flush on change/batch, pure, fake source — Task 11.
- No Windows crates/code beyond traits; note that `argus-svc`/`argus-session`/MSI are Plans 6/8 and honor the boundary — Task 1 (SAFETY.md) + Task 12 Step 3 guard + this plan's header.
- `SAFETY.md` in `agent/` — Task 1.

**Placeholder scan:** every code step contains complete, compilable code; commands show expected output; crate versions are concrete with an explicit "confirm with `cargo add`" note (not a TODO). Test vectors are real (computed from the server algorithm).

**Type consistency:** `AgentConfig` defined in Task 4, extended (Default/merge) in Task 5, consumed in `EnrollResponse`/`refresh_config`. `HttpRequest`/`HttpResponse`/`HttpTransport`/`MessageSink` defined in Task 8, used unchanged in Task 9/10. `DeviceIdentity` (Task 5) used by the client. `ActivitySpan::into_event` (Task 11) returns the `protocol::ActivityEvent` from Task 4. Signature vector `1221fa1e…` is identical in Tasks 2 and 9. Backoff `1,2,4,…,300` asserted in Task 7 and relied on in Task 10.

**Safety boundary:** no concealment, no anti-admin DACL, no capture-indicator suppression, no AV-evasion anywhere; no `windows`/`winapi` dependency; only cross-platform crates and trait seams. Task 12 Step 3 adds an automated grep gate. `SAFETY.md` ships with the code.

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-11-24-argus-05-agent-core.md`. Two execution options:

1. **Subagent-Driven (recommended)** — dispatch a fresh subagent per task, review between tasks, fast iteration.
2. **Inline Execution** — execute tasks in this session using executing-plans, batch execution with checkpoints.

Which approach?
