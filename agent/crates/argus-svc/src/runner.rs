//! The service's main loop, with no Windows dependency. Enrolls if needed, then
//! drains the durable queue, refreshes config, and emits WebSocket lifecycle
//! messages through the portable argus-core sink. Capture remains separate.

use std::path::{Path, PathBuf};

use argus_core::client::Client;
use argus_core::clock::{Clock, Sleeper};
use argus_core::config::AgentConfig;
use argus_core::error::CoreError;
use argus_core::protocol::{
    EnrollRequest, EventBatch, UploadDoneRequest, UploadUrlRequest, MAX_EVENTS_PER_BATCH,
};
use argus_core::transport::{HttpTransport, MessageSink};

use crate::capture_store::CaptureStore;
use argus_core::websocket::WebSocketSink;
use serde_json::{Map, Value};

pub struct Runner<T: HttpTransport, C: Clock, S: Sleeper> {
    client: Client<T, C, S>,
    capture: CaptureStore,
    config: AgentConfig,
    config_path: PathBuf,
    message_sink: Option<Box<dyn MessageSink>>,
}

impl<T: HttpTransport, C: Clock, S: Sleeper> Runner<T, C, S> {
    pub fn new(
        client: Client<T, C, S>,
        capture: CaptureStore,
        config: AgentConfig,
        config_path: PathBuf,
    ) -> Self {
        Runner {
            client,
            capture,
            config,
            config_path,
            message_sink: None,
        }
    }

    pub fn config(&self) -> &AgentConfig {
        &self.config
    }

    pub fn capture_store(&self) -> CaptureStore {
        self.capture.clone()
    }

    /// Enroll only if no identity is present. Returns whether it enrolled.
    pub fn ensure_enrolled(
        &mut self,
        req: &EnrollRequest,
        identity_path: &Path,
    ) -> Result<bool, CoreError> {
        if self.client.identity().is_some() {
            return Ok(false);
        }
        if let Some(existing) = super::identity::load(identity_path)? {
            self.client.set_identity(existing);
            return Ok(false);
        }
        let resp = self.client.enroll(req)?;
        let identity = self.client.identity().ok_or_else(|| {
            CoreError::Other("enrollment succeeded without a device identity".into())
        })?;
        super::identity::save(identity_path, identity)?;
        self.config = resp.config;
        Ok(true)
    }

    pub fn connect_websocket(&mut self, base_url: &str) -> Result<(), CoreError> {
        self.connect_websocket_with_commands(base_url, argus_core::websocket::handle_command)
    }

    pub fn connect_websocket_with_commands<F>(
        &mut self,
        base_url: &str,
        handler: F,
    ) -> Result<(), CoreError>
    where
        F: Fn(argus_core::protocol::AgentCommand) -> argus_core::websocket::CommandOutcome
            + Send
            + Sync
            + 'static,
    {
        let identity = self
            .client
            .identity()
            .ok_or(CoreError::NotEnrolled)?
            .clone();
        self.message_sink = Some(Box::new(WebSocketSink::with_command_handler(
            base_url, identity, handler,
        )?));
        Ok(())
    }

    pub fn set_message_sink(&mut self, sink: Box<dyn MessageSink>) {
        self.message_sink = Some(sink);
    }

    fn message_sink(&self) -> Result<&dyn MessageSink, CoreError> {
        self.message_sink
            .as_deref()
            .ok_or_else(|| CoreError::Other("WebSocket sink is not configured".into()))
    }

    pub fn heartbeat(&self, health: Map<String, Value>) -> Result<(), CoreError> {
        self.client.heartbeat(self.message_sink()?, health)
    }

    pub fn graceful_shutdown(&self, reason: &str) -> Result<(), CoreError> {
        self.client.graceful_shutdown(self.message_sink()?, reason)
    }

    /// Group pending events by session in FIFO order and send bounded batches.
    /// A permanent 4xx quarantines the head event rather than wedging the queue.
    pub fn drain(&mut self) -> Result<usize, CoreError> {
        let pending = self.capture.events()?;
        let mut sent = 0usize;
        let mut group_start = 0usize;

        while group_start < pending.len() {
            let session = pending[group_start].1.session.clone();
            let mut group_end = group_start + 1;
            while group_end < pending.len()
                && pending[group_end].1.session.client_session_id == session.client_session_id
            {
                group_end += 1;
            }

            let mut offset = group_start;
            while offset < group_end {
                let chunk_end = (offset + MAX_EVENTS_PER_BATCH).min(group_end);
                let seqs: Vec<u64> = pending[offset..chunk_end]
                    .iter()
                    .map(|(seq, _)| *seq)
                    .collect();
                let batch = EventBatch {
                    session: session.clone(),
                    events: pending[offset..chunk_end]
                        .iter()
                        .map(|(_, queued)| queued.event.clone())
                        .collect(),
                    health: None,
                };

                match self.client.send_events(&batch) {
                    Ok(()) => {
                        for seq in seqs {
                            self.capture.ack_event(seq)?;
                        }
                        sent += chunk_end - offset;
                        offset = chunk_end;
                    }
                    Err(CoreError::Server { .. }) => {
                        // Quarantine renames the record; acknowledging it would be wrong.
                        self.capture.quarantine_event(seqs[0])?;
                        offset += 1;
                    }
                    Err(e) => return Err(e),
                }
            }
            group_start = group_end;
        }
        Ok(sent)
    }

    /// Upload captured media in FIFO order. Session registration is idempotent,
    /// and queue acknowledgement is withheld until storage and metadata both commit.
    pub fn drain_media(&mut self) -> Result<usize, CoreError> {
        let pending = self.capture.media_pending()?;
        let mut uploaded = 0usize;
        for (seq, media) in pending {
            let record = self
                .capture
                .session(media.client_session_id)?
                .ok_or_else(|| CoreError::Other("media has no persisted session".into()))?;
            if !record.registered {
                self.client.send_events(&EventBatch {
                    session: record.session,
                    events: Vec::new(),
                    health: None,
                })?;
                self.capture
                    .mark_session_registered(media.client_session_id)?;
            }

            let upload = self.client.request_upload_url(&UploadUrlRequest {
                kind: media.kind,
                client_session_id: media.client_session_id,
                start: media.start,
                end: media.end,
                monitor: media.monitor,
                size: media.size,
                sha256: media.sha256.clone(),
                trigger: media.trigger,
            })?;
            if !upload.already_uploaded {
                let body = std::fs::read(&media.file_path)?;
                if body.len() as u64 != media.size {
                    return Err(CoreError::Other(format!(
                        "media size changed on disk: {}",
                        media.file_path.display()
                    )));
                }
                self.client.put_presigned(&upload, body)?;
                let upload_token = upload.upload_token.ok_or_else(|| {
                    CoreError::Other("upload-url response has no upload token".into())
                })?;
                self.client
                    .complete_upload(&UploadDoneRequest { upload_token })?;
            }
            self.capture.ack_media(seq)?;
            uploaded += 1;
        }
        Ok(uploaded)
    }

    /// Pull fresh config and persist it beside the identity.
    pub fn refresh_config(&mut self) -> Result<(), CoreError> {
        let cfg = self.client.refresh_config()?;
        super::config_store::save(&self.config_path, &cfg)?;
        self.config = cfg;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;
    use std::collections::VecDeque;
    use std::path::PathBuf;
    use std::rc::Rc;
    use std::sync::Mutex;
    use std::time::Duration;

    use argus_core::clock::{Clock, Sleeper};
    use argus_core::config::DeviceIdentity;
    use argus_core::protocol::{
        ActivityEvent, AgentMessage, EnrollResponse, Event, EventBatch, SessionInfo,
    };
    use argus_core::queue::{QueuedEvent, DEFAULT_CAP_BYTES};
    use argus_core::transport::{HttpRequest, HttpResponse};
    use chrono::{DateTime, TimeZone, Utc};
    use tempfile::TempDir;
    use uuid::Uuid;

    use super::*;

    struct FakeTransport {
        responses: RefCell<VecDeque<Result<HttpResponse, CoreError>>>,
        seen: RefCell<Vec<HttpRequest>>,
    }

    impl FakeTransport {
        fn new(responses: Vec<Result<HttpResponse, CoreError>>) -> Self {
            Self {
                responses: RefCell::new(responses.into()),
                seen: RefCell::new(Vec::new()),
            }
        }

        fn ok(status: u16, body: &str) -> Result<HttpResponse, CoreError> {
            Ok(HttpResponse {
                status,
                body: body.as_bytes().to_vec(),
            })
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

    #[derive(Clone)]
    struct SharedTransport(Rc<FakeTransport>);

    impl HttpTransport for SharedTransport {
        fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
            self.0.send(req)
        }
    }

    #[derive(Default)]
    struct TestSink {
        sent: RefCell<Vec<AgentMessage>>,
    }

    impl MessageSink for TestSink {
        fn send_message(&self, message: &AgentMessage) -> Result<(), CoreError> {
            self.sent.borrow_mut().push(message.clone());
            Ok(())
        }
    }

    #[derive(Clone)]
    struct SharedSink(Rc<TestSink>);

    impl MessageSink for SharedSink {
        fn send_message(&self, message: &AgentMessage) -> Result<(), CoreError> {
            self.0.send_message(message)
        }
    }

    struct FixedClock(DateTime<Utc>);

    impl Clock for FixedClock {
        fn now(&self) -> DateTime<Utc> {
            self.0
        }
    }

    #[derive(Default)]
    struct RecordingSleeper(Mutex<Vec<Duration>>);

    impl Sleeper for RecordingSleeper {
        fn sleep(&self, dur: Duration) {
            self.0.lock().unwrap().push(dur);
        }
    }

    type TestRunner = Runner<SharedTransport, FixedClock, RecordingSleeper>;

    struct Fixture {
        _dir: TempDir,
        runner: TestRunner,
        transport: SharedTransport,
        root: PathBuf,
        identity_path: PathBuf,
    }

    fn identity() -> DeviceIdentity {
        DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        }
    }

    fn fixture(responses: Vec<Result<HttpResponse, CoreError>>, enrolled: bool) -> Fixture {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().to_path_buf();
        let transport = SharedTransport(Rc::new(FakeTransport::new(responses)));
        let mut client = Client::new(
            transport.clone(),
            FixedClock(Utc.timestamp_opt(1_764_000_000, 0).unwrap()),
            RecordingSleeper::default(),
            "https://argus.example",
        );
        if enrolled {
            client.set_identity(identity());
        }
        let identity_path = root.join("identity.bin");
        let capture = CaptureStore::open(&root.join("queue"), DEFAULT_CAP_BYTES).unwrap();
        let runner = Runner::new(
            client,
            capture,
            AgentConfig::default(),
            root.join("config.json"),
        );
        Fixture {
            _dir: dir,
            runner,
            transport,
            root,
            identity_path,
        }
    }

    fn enroll_request() -> EnrollRequest {
        EnrollRequest {
            token: "token".into(),
            hostname: "PC-1".into(),
            os_version: "Windows 11".into(),
            agent_version: env!("CARGO_PKG_VERSION").into(),
        }
    }

    fn enroll_response() -> String {
        serde_json::to_string(&EnrollResponse {
            device_id: identity().device_id,
            device_key: identity().device_key,
            config: AgentConfig::default(),
        })
        .unwrap()
    }

    fn session(id: u128) -> SessionInfo {
        SessionInfo {
            client_session_id: Uuid::from_u128(id),
            sid: "S-1".into(),
            username: "alice".into(),
            domain: "ESTE".into(),
            started_at: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
            ended_at: None,
        }
    }

    fn event(session_id: u128, event_id: u128) -> QueuedEvent {
        QueuedEvent {
            session: session(session_id),
            event: Event::Activity(ActivityEvent {
                event_id: Uuid::from_u128(event_id),
                start: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
                end: Utc.timestamp_opt(1_764_000_010, 0).unwrap(),
                app: "app.exe".into(),
                title: String::new(),
                url: String::new(),
                idle: false,
            }),
        }
    }

    fn batches(transport: &SharedTransport) -> Vec<EventBatch> {
        transport
            .0
            .seen
            .borrow()
            .iter()
            .filter(|request| request.url.ends_with("/api/agent/events"))
            .map(|request| serde_json::from_slice(&request.body).unwrap())
            .collect()
    }

    fn queue_screenshot(fixture: &Fixture, capture_id: u128, session_id: u128) -> PathBuf {
        use sha2::{Digest, Sha256};

        use crate::pipe_protocol::{CaptureBackend, ScreenshotMetadata};

        fixture
            .runner
            .capture
            .register_session(&session(session_id))
            .unwrap();
        let payload = b"RIFF\x04\x00\x00\x00WEBP".to_vec();
        let metadata = ScreenshotMetadata {
            capture_id: Uuid::from_u128(capture_id),
            client_session_id: Uuid::from_u128(session_id),
            taken_at: Utc.timestamp_opt(1_764_000_100, 0).unwrap(),
            monitor: 0,
            trigger: argus_core::protocol::UploadTrigger::Interval,
            width: 1920,
            height: 1080,
            backend: CaptureBackend::Dxgi,
            size: payload.len() as u64,
            sha256: format!("{:x}", Sha256::digest(&payload)),
        };
        fixture
            .runner
            .capture
            .ingest_screenshot(&metadata, &payload)
            .unwrap();
        fixture.runner.capture.media_pending().unwrap()[0]
            .1
            .file_path
            .clone()
    }

    fn upload_url_response() -> String {
        r#"{"already_uploaded":false,"url":"https://s3.example/put","method":"PUT","headers":{"Content-Type":"image/webp","Content-Length":"12"},"upload_token":"token"}"#.into()
    }

    #[test]
    fn enrolls_when_no_identity_then_persists() {
        let body = enroll_response();
        let mut f = fixture(vec![FakeTransport::ok(201, &body)], false);

        assert!(f
            .runner
            .ensure_enrolled(&enroll_request(), &f.identity_path)
            .unwrap());
        assert!(f.identity_path.exists());
        assert_eq!(
            crate::identity::load(&f.identity_path).unwrap(),
            Some(identity())
        );
        assert_eq!(f.transport.0.seen.borrow().len(), 1);
    }

    #[test]
    fn skips_enroll_when_identity_on_disk() {
        let mut f = fixture(vec![], false);
        crate::identity::save(&f.identity_path, &identity()).unwrap();

        assert!(!f
            .runner
            .ensure_enrolled(&enroll_request(), &f.identity_path)
            .unwrap());
        assert!(f.transport.0.seen.borrow().is_empty());
        assert_eq!(f.runner.client.identity(), Some(&identity()));
    }

    #[test]
    fn drain_sends_one_batch_per_session_in_fifo_order() {
        let mut f = fixture(
            vec![FakeTransport::ok(200, "{}"), FakeTransport::ok(200, "{}")],
            true,
        );
        for id in 1..=3 {
            f.runner.capture.push_event(&event(10, id)).unwrap();
        }
        for id in 4..=5 {
            f.runner.capture.push_event(&event(20, id)).unwrap();
        }

        assert_eq!(f.runner.drain().unwrap(), 5);
        assert!(f.runner.capture.events().unwrap().is_empty());
        let batches = batches(&f.transport);
        assert_eq!(batches.len(), 2);
        assert_eq!(batches[0].events.len(), 3);
        assert_eq!(batches[1].events.len(), 2);
        assert_eq!(batches[0].session.client_session_id, Uuid::from_u128(10));
        assert_eq!(batches[1].session.client_session_id, Uuid::from_u128(20));
    }

    #[test]
    fn drain_dead_letters_on_permanent_4xx_and_continues() {
        let mut f = fixture(
            vec![
                FakeTransport::ok(400, r#"{"detail":"bad event"}"#),
                FakeTransport::ok(200, "{}"),
            ],
            true,
        );
        f.runner.capture.push_event(&event(10, 1)).unwrap();
        f.runner.capture.push_event(&event(20, 2)).unwrap();
        f.runner.capture.push_event(&event(20, 3)).unwrap();

        assert_eq!(f.runner.drain().unwrap(), 2);
        assert!(f.runner.capture.events().unwrap().is_empty());
        let rejected = std::fs::read_dir(f.root.join("queue/rejected"))
            .unwrap()
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        assert_eq!(rejected.len(), 1);
        let batches = batches(&f.transport);
        assert_eq!(batches.len(), 2);
        assert_eq!(batches[1].events.len(), 2);
    }

    #[test]
    fn drain_is_a_noop_when_queue_is_empty() {
        let mut f = fixture(vec![], true);
        assert_eq!(f.runner.drain().unwrap(), 0);
        assert!(f.transport.0.seen.borrow().is_empty());
    }

    #[test]
    fn refresh_config_persists_the_server_response() {
        let config = AgentConfig {
            stealth: true,
            timezone: "Asia/Dhaka".into(),
            ..AgentConfig::default()
        };
        let body = serde_json::to_string(&config).unwrap();
        let mut f = fixture(vec![FakeTransport::ok(200, &body)], true);

        f.runner.refresh_config().unwrap();

        assert_eq!(f.runner.config(), &config);
        let persisted: AgentConfig =
            serde_json::from_slice(&std::fs::read(f.root.join("config.json")).unwrap()).unwrap();
        assert_eq!(persisted, config);
    }

    #[test]
    fn media_upload_registers_session_puts_bytes_and_acks_only_after_done() {
        let mut f = fixture(
            vec![
                FakeTransport::ok(200, "{}"),
                FakeTransport::ok(200, &upload_url_response()),
                FakeTransport::ok(200, ""),
                FakeTransport::ok(201, r#"{"id":42,"created":true}"#),
            ],
            true,
        );
        let file = queue_screenshot(&f, 100, 10);

        assert_eq!(f.runner.drain_media().unwrap(), 1);
        assert!(f.runner.capture.media_pending().unwrap().is_empty());
        assert!(!file.exists());
        assert!(
            f.runner
                .capture
                .session(Uuid::from_u128(10))
                .unwrap()
                .unwrap()
                .registered
        );

        let seen = f.transport.0.seen.borrow();
        assert_eq!(seen.len(), 4);
        assert!(seen[0].url.ends_with("/api/agent/events"));
        let registration: EventBatch = serde_json::from_slice(&seen[0].body).unwrap();
        assert!(registration.events.is_empty());
        assert!(seen[1].url.ends_with("/api/agent/upload-url"));
        assert_eq!(seen[2].method, "PUT");
        assert_eq!(seen[2].url, "https://s3.example/put");
        assert!(seen[3].url.ends_with("/api/agent/upload-done"));
    }

    #[test]
    fn already_uploaded_media_is_acked_without_another_put() {
        let mut f = fixture(
            vec![
                FakeTransport::ok(200, "{}"),
                FakeTransport::ok(200, r#"{"already_uploaded":true}"#),
            ],
            true,
        );
        let file = queue_screenshot(&f, 100, 10);

        assert_eq!(f.runner.drain_media().unwrap(), 1);
        assert_eq!(f.transport.0.seen.borrow().len(), 2);
        assert!(f.runner.capture.media_pending().unwrap().is_empty());
        assert!(!file.exists());
    }

    #[test]
    fn upload_done_failure_retains_media_and_file() {
        let mut f = fixture(
            vec![
                FakeTransport::ok(200, "{}"),
                FakeTransport::ok(200, &upload_url_response()),
                FakeTransport::ok(200, ""),
                FakeTransport::ok(400, r#"{"detail":"bad token"}"#),
            ],
            true,
        );
        let file = queue_screenshot(&f, 100, 10);

        assert!(f.runner.drain_media().is_err());
        assert_eq!(f.runner.capture.media_pending().unwrap().len(), 1);
        assert!(file.exists());
    }

    #[test]
    fn upload_url_failure_retains_media_and_registration_state() {
        let mut f = fixture(
            vec![
                FakeTransport::ok(200, "{}"),
                FakeTransport::ok(400, r#"{"detail":"bad upload"}"#),
            ],
            true,
        );
        let file = queue_screenshot(&f, 100, 10);

        assert!(f.runner.drain_media().is_err());
        assert_eq!(f.runner.capture.media_pending().unwrap().len(), 1);
        assert!(file.exists());
        assert!(
            f.runner
                .capture
                .session(Uuid::from_u128(10))
                .unwrap()
                .unwrap()
                .registered
        );
    }

    #[test]
    fn empty_media_queue_does_no_http_work() {
        let mut f = fixture(vec![], true);
        assert_eq!(f.runner.drain_media().unwrap(), 0);
        assert!(f.transport.0.seen.borrow().is_empty());
    }

    #[test]
    fn heartbeat_and_shutdown_use_the_configured_sink() {
        let mut f = fixture(vec![], true);
        let sink = SharedSink(Rc::new(TestSink::default()));
        f.runner.set_message_sink(Box::new(sink.clone()));

        f.runner.heartbeat(Map::new()).unwrap();
        f.runner.graceful_shutdown("service stop").unwrap();

        let sent = sink.0.sent.borrow();
        assert_eq!(sent.len(), 2);
        assert!(matches!(sent[0], AgentMessage::Heartbeat(_)));
        assert!(matches!(sent[1], AgentMessage::GracefulShutdown(_)));
    }

    #[test]
    fn websocket_requires_an_enrolled_identity() {
        let mut f = fixture(vec![], false);
        assert!(matches!(
            f.runner.connect_websocket("https://argus.example"),
            Err(CoreError::NotEnrolled)
        ));
    }
}
