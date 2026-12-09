//! Orchestrates the agent's server flows over the transport/clock/sleeper seams:
//! enroll, send events, refresh config, request/complete uploads, and (via a
//! MessageSink) heartbeat and graceful shutdown. Retries on transient failures
//! with capped exponential backoff. Idempotency is carried by `event_id`s already
//! present in each batch, so a retried batch is safe.

use crate::clock::{Backoff, Clock, Jitter, Sleeper, SystemJitter};
use crate::config::{AgentConfig, DeviceIdentity};
use crate::crypto::sign;
use crate::error::CoreError;
use crate::protocol::{
    AgentMessage, EnrollRequest, EnrollResponse, EventBatch, GracefulShutdown, Heartbeat,
    UploadDoneRequest, UploadDoneResponse, UploadUrlRequest, UploadUrlResponse,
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
    jitter: Box<dyn Jitter>,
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
            jitter: Box::new(SystemJitter::new()),
        }
    }

    /// Restore a previously persisted identity (skip enroll).
    pub fn with_identity(mut self, identity: DeviceIdentity) -> Self {
        self.identity = Some(identity);
        self
    }

    /// Adopt a persisted identity without rebuilding the client.
    pub fn set_identity(&mut self, identity: DeviceIdentity) {
        self.identity = Some(identity);
    }

    /// Override the backoff jitter source (tests inject a deterministic one).
    pub fn with_jitter(mut self, jitter: Box<dyn Jitter>) -> Self {
        self.jitter = jitter;
        self
    }

    pub fn identity(&self) -> Option<&DeviceIdentity> {
        self.identity.as_ref()
    }

    fn url(&self, path: &str) -> String {
        format!("{}{}", self.base_url.trim_end_matches('/'), path)
    }

    /// Classify a response: 2xx -> Ok(body); 429/5xx -> Transient; other -> Server.
    ///
    /// Permanent 4xx (`CoreError::Server`) are NOT retried, by design. Some are
    /// avoidable mistakes the Plan 6 orchestrator must not make, because the core
    /// cannot silently wedge on them:
    /// * 413 / 400 "batch too large": the orchestrator must keep every events
    ///   batch under the server's 10 MB body and 5000-event limits
    ///   (`EventBatch::split_by_count` is the count guard; size must also be
    ///   bounded before send).
    /// * 409 on upload-url "events not yet sent": the orchestrator must send a
    ///   session's events before requesting upload-urls for that session.
    ///
    /// On a genuine permanent 4xx for an events batch, the orchestrator quarantines
    /// the offending event via `Queue::quarantine_event` rather than looping forever.
    fn classify(resp: HttpResponse) -> Result<Vec<u8>, CoreError> {
        match resp.status {
            200..=299 => Ok(resp.body),
            429 | 500..=599 => Err(CoreError::Transient {
                status: resp.status,
            }),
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
                    self.sleeper
                        .sleep(backoff.next_delay_jittered(self.jitter.as_ref()));
                }
                Err(e) => return Err(e),
            }
        }
    }

    /// Build the signed headers for an authenticated request over `path`.
    fn signed_headers(
        &self,
        method: &str,
        path: &str,
        body: &[u8],
    ) -> Result<Vec<(String, String)>, CoreError> {
        let id = self.identity.as_ref().ok_or(CoreError::NotEnrolled)?;
        let ts = self.clock.unix_timestamp_string();
        let sig = sign(&id.device_key, method, path, &ts, body);
        Ok(vec![
            (
                "Authorization".into(),
                format!("Device {}:{}", id.device_id, sig),
            ),
            ("X-Timestamp".into(), ts),
            ("Content-Type".into(), "application/json".into()),
        ])
    }

    fn signed_json(&self, method: &str, path: &str, body: Vec<u8>) -> Result<Vec<u8>, CoreError> {
        // Re-sign inside the retry closure: the X-Timestamp and signature are
        // recomputed on every attempt, so a long backoff can't push a retry's
        // timestamp past the server's 300 s skew window.
        self.with_retries(|| {
            let headers = self.signed_headers(method, path, &body)?;
            let req = HttpRequest {
                method: method.into(),
                url: self.url(path),
                headers,
                body: body.clone(),
            };
            Self::classify(self.transport.send(&req)?)
        })
    }

    /// Enroll (unauthenticated). On success the identity is stored in the client;
    /// the caller persists it with `DeviceIdentity::save`.
    pub fn enroll(&mut self, req: &EnrollRequest) -> Result<EnrollResponse, CoreError> {
        let body = serde_json::to_vec(req)?;
        let url = self.url(ENROLL_PATH);
        let headers = vec![("Content-Type".to_string(), "application/json".to_string())];
        let request = HttpRequest {
            method: "POST".into(),
            url,
            headers,
            body,
        };
        let bytes = self.with_retries(|| Self::classify(self.transport.send(&request)?))?;
        let resp: EnrollResponse = serde_json::from_slice(&bytes)?;
        self.identity = Some(DeviceIdentity {
            device_id: resp.device_id.clone(),
            device_key: resp.device_key.clone(),
        });
        Ok(resp)
    }

    /// Send one events batch. The caller (Plan 6 orchestrator) must have already
    /// bounded `batch` to the server's limits — at most 5000 events (see
    /// `EventBatch::split_by_count`) and under the 10 MB body limit — since an
    /// over-size batch is a permanent 4xx/413 this transport does not retry.
    pub fn send_events(&self, batch: &EventBatch) -> Result<(), CoreError> {
        self.signed_json("POST", EVENTS_PATH, serde_json::to_vec(batch)?)?;
        Ok(())
    }

    pub fn refresh_config(&self) -> Result<AgentConfig, CoreError> {
        let bytes = self.signed_json("GET", CONFIG_PATH, Vec::new())?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    pub fn request_upload_url(
        &self,
        req: &UploadUrlRequest,
    ) -> Result<UploadUrlResponse, CoreError> {
        let bytes = self.signed_json("POST", UPLOAD_URL_PATH, serde_json::to_vec(req)?)?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    /// Upload bytes to the storage URL issued by `request_upload_url`. The
    /// presigned URL is the credential, so device-auth headers must not be added.
    pub fn put_presigned(
        &self,
        upload: &UploadUrlResponse,
        body: Vec<u8>,
    ) -> Result<(), CoreError> {
        if upload.method.as_deref() != Some("PUT") {
            return Err(CoreError::Other(
                "upload-url response did not request PUT".into(),
            ));
        }
        let url = upload
            .url
            .clone()
            .ok_or_else(|| CoreError::Other("upload-url response has no URL".into()))?;
        let headers: Vec<(String, String)> = upload
            .headers
            .clone()
            .unwrap_or_default()
            .into_iter()
            .collect();
        self.with_retries(|| {
            let request = HttpRequest {
                method: "PUT".into(),
                url: url.clone(),
                headers: headers.clone(),
                body: body.clone(),
            };
            Self::classify(self.transport.send(&request)?)
        })?;
        Ok(())
    }

    pub fn complete_upload(
        &self,
        req: &UploadDoneRequest,
    ) -> Result<UploadDoneResponse, CoreError> {
        let bytes = self.signed_json("POST", UPLOAD_DONE_PATH, serde_json::to_vec(req)?)?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    /// Heartbeat frame for the WS sink (Plan 6 delivers it over `/ws/agent`).
    ///
    /// WS frame parity (that the server consumer accepts these exact
    /// `heartbeat` / `graceful_shutdown` shapes) can't be verified until the
    /// Plan 6 server WS consumer exists; verify the field/`type` parity then.
    pub fn heartbeat(
        &self,
        sink: &dyn MessageSink,
        health: Map<String, Value>,
    ) -> Result<(), CoreError> {
        let id = self.identity.as_ref().ok_or(CoreError::NotEnrolled)?;
        sink.send_message(&AgentMessage::Heartbeat(Heartbeat {
            device_id: id.device_id.clone(),
            sent_at: self.clock.now(),
            health,
        }))
    }

    /// Graceful-shutdown frame: its presence tells the server this stop was normal.
    pub fn graceful_shutdown(
        &self,
        sink: &dyn MessageSink,
        reason: impl Into<String>,
    ) -> Result<(), CoreError> {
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
    use crate::config::DeviceIdentity;
    use crate::error::CoreError;
    use crate::protocol::EnrollRequest;
    use crate::transport::testing::FakeTransport;
    use chrono::{DateTime, TimeZone, Utc};
    use std::sync::Mutex;
    use std::time::Duration;

    struct FixedClock(DateTime<Utc>);
    impl Clock for FixedClock {
        fn now(&self) -> DateTime<Utc> {
            self.0
        }
    }

    /// A clock that advances `step` seconds on every `now()` call, to simulate a
    /// wall clock moving during a backoff between retries.
    struct AdvancingClock {
        secs: std::sync::atomic::AtomicI64,
        step: i64,
    }
    impl AdvancingClock {
        fn new(start: i64, step: i64) -> Self {
            AdvancingClock {
                secs: std::sync::atomic::AtomicI64::new(start),
                step,
            }
        }
    }
    /// Deterministic jitter for tests: returns the full base delay, so the
    /// backoff assertions see the un-jittered exponential schedule.
    struct IdentityJitter;
    impl crate::clock::Jitter for IdentityJitter {
        fn jitter(&self, max_ms: u64) -> u64 {
            max_ms
        }
    }

    impl Clock for AdvancingClock {
        fn now(&self) -> DateTime<Utc> {
            let s = self
                .secs
                .fetch_add(self.step, std::sync::atomic::Ordering::SeqCst);
            Utc.timestamp_opt(s, 0).unwrap()
        }
    }

    // `Sleeper: Send + Sync` (clock.rs, Task 7), so the recording cell must be
    // `Sync`; a `RefCell` is not. `Mutex` keeps the fake thread-safe.
    #[derive(Default)]
    struct RecordingSleeper(Mutex<Vec<Duration>>);
    impl crate::clock::Sleeper for RecordingSleeper {
        fn sleep(&self, dur: Duration) {
            self.0.lock().unwrap().push(dur);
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
        let mut client = Client::new(
            t,
            clock_at(1_764_000_000),
            RecordingSleeper::default(),
            "https://argus.example",
        );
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
        assert_eq!(
            id.device_key,
            "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06"
        );
        // Enroll carries no Authorization header.
        let seen = client.transport.seen.borrow();
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0].url, "https://argus.example/api/agent/enroll");
        assert!(seen[0].headers.iter().all(|(k, _)| k != "Authorization"));
    }

    #[test]
    fn set_identity_restores_identity_in_place() {
        let mut client = Client::new(
            FakeTransport::new(vec![]),
            clock_at(1_764_000_000),
            RecordingSleeper::default(),
            "https://argus.example",
        );
        let identity = DeviceIdentity {
            device_id: "device-1".into(),
            device_key: "key-1".into(),
        };

        client.set_identity(identity.clone());

        assert_eq!(client.identity(), Some(&identity));
    }

    #[test]
    fn signed_request_has_server_parity_signature_and_timestamp() {
        let t = FakeTransport::new(vec![FakeTransport::ok(200, "{}")]);
        let identity = DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        };
        let client = Client::new(
            t,
            clock_at(1_764_000_000),
            RecordingSleeper::default(),
            "https://argus.example/",
        )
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
        let client = Client::new(
            t,
            clock_at(1_764_000_000),
            RecordingSleeper::default(),
            "https://argus.example",
        );
        let err = client.refresh_config().unwrap_err();
        assert!(matches!(err, CoreError::NotEnrolled));
    }

    use crate::protocol::{
        ActivityEvent, Event, MediaKind, SessionInfo, UploadTrigger, UploadUrlRequest,
    };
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
        .with_jitter(Box::new(IdentityJitter))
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
        let slept: Vec<u64> = client
            .sleeper
            .0
            .lock()
            .unwrap()
            .iter()
            .map(|d| d.as_secs())
            .collect();
        assert_eq!(slept, vec![1, 2]);
    }

    #[test]
    fn each_retry_re_signs_with_a_fresh_timestamp() {
        let identity = DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        };
        let client = Client::new(
            FakeTransport::new(vec![
                FakeTransport::ok(503, "x"),
                FakeTransport::ok(200, "{}"),
            ]),
            AdvancingClock::new(1_764_000_000, 200), // clock moves 200s between attempts
            RecordingSleeper::default(),
            "https://argus.example",
        )
        .with_identity(identity);

        client.send_events(&sample_batch()).unwrap();

        let seen = client.transport.seen.borrow();
        assert_eq!(seen.len(), 2);
        let ts = |r: &HttpRequest| {
            r.headers
                .iter()
                .find(|(k, _)| k == "X-Timestamp")
                .unwrap()
                .1
                .clone()
        };
        let sig = |r: &HttpRequest| {
            r.headers
                .iter()
                .find(|(k, _)| k == "Authorization")
                .unwrap()
                .1
                .clone()
        };
        assert_ne!(
            ts(&seen[0]),
            ts(&seen[1]),
            "each retry must re-sign with a fresh timestamp"
        );
        assert_ne!(
            sig(&seen[0]),
            sig(&seen[1]),
            "signature covers the timestamp, so it must change too"
        );
    }

    #[test]
    fn send_events_does_not_retry_permanent_4xx() {
        let client = enrolled_client(vec![FakeTransport::ok(400, r#"{"detail":"bad batch"}"#)]);
        let err = client.send_events(&sample_batch()).unwrap_err();
        assert!(matches!(err, CoreError::Server { status: 400, .. }));
        assert_eq!(client.transport.seen.borrow().len(), 1, "no retry on 4xx");
        assert!(client.sleeper.0.lock().unwrap().is_empty());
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
        assert_eq!(client.sleeper.0.lock().unwrap().len(), 5);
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
            .complete_upload(&UploadDoneRequest {
                upload_token: "tok.signed".into(),
            })
            .unwrap();
        assert_eq!(done.id, 42);
        assert!(done.created);
    }

    #[test]
    fn presigned_put_uses_storage_headers_without_device_auth_and_retries() {
        let client = enrolled_client(vec![
            FakeTransport::ok(503, "unavailable"),
            FakeTransport::ok(200, ""),
        ]);
        let upload = UploadUrlResponse {
            already_uploaded: false,
            url: Some("https://s3.example/presigned".into()),
            method: Some("PUT".into()),
            headers: Some(std::collections::HashMap::from([
                ("Content-Type".into(), "image/webp".into()),
                ("Content-Length".into(), "4".into()),
            ])),
            upload_token: Some("token".into()),
        };

        client.put_presigned(&upload, b"webp".to_vec()).unwrap();

        let seen = client.transport.seen.borrow();
        assert_eq!(seen.len(), 2);
        for request in seen.iter() {
            assert_eq!(request.method, "PUT");
            assert_eq!(request.url, "https://s3.example/presigned");
            assert_eq!(request.body, b"webp");
            assert!(request
                .headers
                .iter()
                .all(|(name, _)| name != "Authorization" && name != "X-Timestamp"));
            assert!(request
                .headers
                .contains(&("Content-Type".into(), "image/webp".into())));
        }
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
            AgentMessage::GracefulShutdown(GracefulShutdown {
                device_id, reason, ..
            }) => {
                assert_eq!(device_id, "b3f1c2a4-0000-4000-8000-000000000001");
                assert_eq!(reason, "service stop");
            }
            _ => panic!("expected graceful_shutdown"),
        }
        // No HTTP traffic for WS frames.
        assert!(client.transport.seen.borrow().is_empty());
    }
}
