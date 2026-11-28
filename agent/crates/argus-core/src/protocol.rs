//! Wire DTOs. Field names and `type`/enum string values match the Django server
//! (`server/devices/views.py`, `server/monitoring/serializers.py`,
//! `server/capture/serializers.py`). Datetimes are RFC 3339 (chrono `DateTime<Utc>`),
//! which DRF's `DateTimeField` accepts.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use uuid::Uuid;

use crate::config::AgentConfig;

// ---- server field maxima (server/monitoring/serializers.py) -------------
// DRF `CharField(max_length=N)` counts characters, so these are char counts and
// clipping must be on a char boundary. An over-long field otherwise 400s the
// whole batch and, un-dead-lettered, blocks the queue forever.

/// `app` CharField max_length (activity, keystrokes).
pub const MAX_APP_CHARS: usize = 256;
/// `title` CharField max_length (activity, keystrokes).
pub const MAX_TITLE_CHARS: usize = 1024;
/// `url` CharField max_length (activity, keystrokes).
pub const MAX_URL_CHARS: usize = 2048;
/// Keystroke block `text` CharField max_length.
pub const MAX_KEYSTROKE_TEXT_CHARS: usize = 20000;
/// Screen-text `text` CharField max_length.
pub const MAX_SCREEN_TEXT_CHARS: usize = 50000;

/// Truncate `s` to at most `max` characters, on a char boundary (never mid
/// UTF-8 scalar). Builders of user-text events (the activity tracker here, and
/// Plan 6's keystroke/screen_text builders) must clip through this.
pub fn clip_chars(s: &str, max: usize) -> String {
    match s.char_indices().nth(max) {
        Some((byte_idx, _)) => s[..byte_idx].to_string(),
        None => s.to_string(),
    }
}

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

/// Server cap on events per batch (`settings.ARGUS_MAX_EVENTS_PER_BATCH`). A
/// batch over this is a permanent 413/400, so the uploader must split first.
pub const MAX_EVENTS_PER_BATCH: usize = 5000;

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct EventBatch {
    pub session: SessionInfo,
    pub events: Vec<Event>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub health: Option<Map<String, Value>>,
}

impl EventBatch {
    /// Split into batches of at most `max` events, all carrying the same
    /// session; `health` rides only on the first part so it isn't double-counted.
    /// An empty or already-small batch yields a single batch (a clone).
    ///
    /// This is the count guard for the server's per-batch event limit. It does
    /// NOT bound the serialized body size: Plan 6's orchestrator must also keep
    /// each batch under the 10 MB limit (a 413) by size, which a count split
    /// alone cannot guarantee.
    pub fn split_by_count(&self, max: usize) -> Vec<EventBatch> {
        assert!(max >= 1, "batch event limit must be >= 1");
        if self.events.len() <= max {
            return vec![self.clone()];
        }
        self.events
            .chunks(max)
            .enumerate()
            .map(|(i, chunk)| EventBatch {
                session: self.session.clone(),
                events: chunk.to_vec(),
                health: if i == 0 { self.health.clone() } else { None },
            })
            .collect()
    }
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

// ---- WebSocket frames ----------------------------------------------------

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

/// Commands the server may include in a `commands` frame. Plan 7 defines the
/// complete wire vocabulary but does not execute any operating-system action.
#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum AgentCommand {
    Lock,
    Logoff,
    ScreenshotNow,
}

/// Server-to-agent WebSocket frames. Unknown types are retained as `Unknown` so
/// a newer server cannot break an older agent's connection.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ServerMessage {
    Commands {
        commands: Vec<AgentCommand>,
    },
    Pong,
    #[serde(other)]
    Unknown,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dt(s: &str) -> DateTime<Utc> {
        s.parse().expect("valid rfc3339")
    }

    #[test]
    fn clip_chars_truncates_on_char_boundary() {
        // No-op when within the cap.
        assert_eq!(clip_chars("hello", 10), "hello");
        // Counts characters, not bytes, and never splits a multibyte scalar.
        let s = "é".repeat(5); // each 'é' is 2 bytes
        let clipped = clip_chars(&s, 3);
        assert_eq!(clipped.chars().count(), 3);
        assert_eq!(clipped, "ééé");
        // Exactly at the cap is unchanged.
        assert_eq!(clip_chars("abcd", 4), "abcd");
    }

    #[test]
    fn event_batch_round_trips() {
        let batch = EventBatch {
            session: SessionInfo {
                client_session_id: Uuid::parse_str("11111111-2222-4333-8444-555555555555").unwrap(),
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

    fn activity_ev(id: u128) -> Event {
        Event::Activity(ActivityEvent {
            event_id: Uuid::from_u128(id),
            start: dt("2026-11-24T09:00:00Z"),
            end: dt("2026-11-24T09:00:10Z"),
            app: "a.exe".into(),
            title: String::new(),
            url: String::new(),
            idle: false,
        })
    }

    #[test]
    fn split_by_count_bounds_each_batch_and_preserves_events() {
        let mut health = Map::new();
        health.insert("crashes".into(), Value::from(0));
        let batch = EventBatch {
            session: SessionInfo {
                client_session_id: Uuid::nil(),
                sid: "S-1".into(),
                username: "alice".into(),
                domain: String::new(),
                started_at: dt("2026-11-24T09:00:00Z"),
                ended_at: None,
            },
            events: (0..12).map(activity_ev).collect(),
            health: Some(health),
        };

        let parts = batch.split_by_count(5);
        assert_eq!(parts.len(), 3); // 5 + 5 + 2
        assert!(parts.iter().all(|p| p.events.len() <= 5));
        assert_eq!(parts.iter().map(|p| p.events.len()).sum::<usize>(), 12);
        // Order preserved across the split.
        assert_eq!(parts[0].events[0], activity_ev(0));
        assert_eq!(parts[2].events[1], activity_ev(11));
        // Health rides only on the first part; session preserved on all.
        assert!(parts[0].health.is_some());
        assert!(parts[1].health.is_none() && parts[2].health.is_none());
        assert!(parts.iter().all(|p| p.session == batch.session));

        // An already-small batch is returned whole.
        assert_eq!(batch.split_by_count(MAX_EVENTS_PER_BATCH).len(), 1);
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

    #[test]
    fn commands_frame_matches_the_server_shape() {
        let message = ServerMessage::Commands {
            commands: vec![AgentCommand::Lock, AgentCommand::Logoff],
        };
        let value = serde_json::to_value(message).unwrap();
        assert_eq!(
            value,
            serde_json::json!({"type": "commands", "commands": ["lock", "logoff"]})
        );
        let parsed: ServerMessage = serde_json::from_value(value).unwrap();
        assert_eq!(
            parsed,
            ServerMessage::Commands {
                commands: vec![AgentCommand::Lock, AgentCommand::Logoff]
            }
        );
    }

    #[test]
    fn screenshot_now_has_a_stable_wire_value() {
        let parsed: ServerMessage =
            serde_json::from_str(r#"{"type":"commands","commands":["screenshot_now"]}"#).unwrap();
        assert_eq!(
            parsed,
            ServerMessage::Commands {
                commands: vec![AgentCommand::ScreenshotNow]
            }
        );
    }

    #[test]
    fn unknown_server_message_is_non_fatal() {
        let parsed: ServerMessage = serde_json::from_str(r#"{"type":"config_push"}"#).unwrap();
        assert_eq!(parsed, ServerMessage::Unknown);
    }
}
