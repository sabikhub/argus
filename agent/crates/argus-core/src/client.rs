//! Orchestrates the agent's server flows over the transport/clock/sleeper seams:
//! enroll, send events, refresh config, request/complete uploads, and (via a
//! MessageSink) heartbeat and graceful shutdown. Retries on transient failures
//! with capped exponential backoff. Idempotency is carried by `event_id`s already
//! present in each batch, so a retried batch is safe.

use crate::clock::{Backoff, Clock, Sleeper};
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
                    self.sleeper.sleep(backoff.next_delay());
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
        let headers = self.signed_headers(method, path, &body)?;
        let req = HttpRequest {
            method: method.into(),
            url: self.url(path),
            headers,
            body,
        };
        self.with_retries(|| Self::classify(self.transport.send(&req)?))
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

    pub fn complete_upload(
        &self,
        req: &UploadDoneRequest,
    ) -> Result<UploadDoneResponse, CoreError> {
        let bytes = self.signed_json("POST", UPLOAD_DONE_PATH, serde_json::to_vec(req)?)?;
        Ok(serde_json::from_slice(&bytes)?)
    }

    /// Heartbeat frame for the WS sink (Plan 6 delivers it over `/ws/agent`).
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
}
