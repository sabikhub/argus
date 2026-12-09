//! Versioned, bounded framing between the session helper and service.

use std::io::{Read, Write};

use argus_core::config::PrivacyConfig;
use argus_core::protocol::{SessionInfo, UploadTrigger};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use uuid::Uuid;

pub const PROTOCOL_VERSION: u16 = 1;
pub const MAX_METADATA_BYTES: usize = 256 * 1024;
pub const MAX_PAYLOAD_BYTES: usize = 5 * 1024 * 1024;
pub const MAX_ERROR_CHARS: usize = 512;
const HEADER_BYTES: usize = 16;
const MAGIC: &[u8; 4] = b"ARGU";
const MAX_DIMENSION: u32 = 32_768;

#[derive(Debug, thiserror::Error)]
pub enum PipeError {
    #[error("pipe I/O: {0}")]
    Io(#[from] std::io::Error),
    #[error("pipe JSON: {0}")]
    Json(#[from] serde_json::Error),
    #[error("invalid pipe frame: {0}")]
    Invalid(String),
}

fn invalid(message: impl Into<String>) -> PipeError {
    PipeError::Invalid(message.into())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum MessageKind {
    Hello = 1,
    Ready = 2,
    Config = 3,
    Screenshot = 4,
    ScreenshotAck = 5,
    CaptureRequest = 6,
    Ping = 7,
    Pong = 8,
    Error = 9,
    Goodbye = 10,
}

impl TryFrom<u16> for MessageKind {
    type Error = PipeError;

    fn try_from(value: u16) -> Result<Self, PipeError> {
        match value {
            1 => Ok(Self::Hello),
            2 => Ok(Self::Ready),
            3 => Ok(Self::Config),
            4 => Ok(Self::Screenshot),
            5 => Ok(Self::ScreenshotAck),
            6 => Ok(Self::CaptureRequest),
            7 => Ok(Self::Ping),
            8 => Ok(Self::Pong),
            9 => Ok(Self::Error),
            10 => Ok(Self::Goodbye),
            other => Err(invalid(format!("unknown message kind {other}"))),
        }
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct Hello {
    pub session: SessionInfo,
    pub windows_session_id: u32,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct CaptureConfig {
    pub screenshot_interval_s: u32,
    pub privacy: PrivacyConfig,
}

impl From<&argus_core::config::AgentConfig> for CaptureConfig {
    fn from(config: &argus_core::config::AgentConfig) -> Self {
        Self {
            screenshot_interval_s: config.screenshot_interval_s,
            privacy: config.privacy.clone(),
        }
    }
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum CaptureBackend {
    Dxgi,
    Gdi,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct ScreenshotMetadata {
    pub capture_id: Uuid,
    pub client_session_id: Uuid,
    pub taken_at: DateTime<Utc>,
    pub monitor: u8,
    pub trigger: UploadTrigger,
    pub width: u32,
    pub height: u32,
    pub backend: CaptureBackend,
    pub size: u64,
    pub sha256: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum AckStatus {
    Queued,
    Duplicate,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct ScreenshotAck {
    pub capture_id: Uuid,
    pub status: AckStatus,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum RequestTrigger {
    Alert,
    Manual,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct CaptureRequest {
    pub trigger: RequestTrigger,
}

#[derive(Serialize, Deserialize, Debug, Clone, Default, PartialEq, Eq)]
pub struct CaptureHealth {
    pub pipe_dropped: u64,
    pub capture_failures: u64,
    pub dxgi_fallbacks: u64,
    pub privacy_blanked: u64,
}

#[derive(Serialize, Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PipeErrorCode {
    BadFrame,
    Unauthorized,
    UnsupportedVersion,
    InvalidCapture,
    Internal,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct ErrorMessage {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub capture_id: Option<Uuid>,
    pub code: PipeErrorCode,
    pub retryable: bool,
    pub message: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct Goodbye {
    pub ended_at: DateTime<Utc>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Message {
    Hello(Hello),
    Ready(CaptureConfig),
    Config(CaptureConfig),
    Screenshot {
        metadata: ScreenshotMetadata,
        payload: Vec<u8>,
    },
    ScreenshotAck(ScreenshotAck),
    CaptureRequest(CaptureRequest),
    Ping,
    Pong(CaptureHealth),
    Error(ErrorMessage),
    Goodbye(Goodbye),
}

impl Message {
    fn kind(&self) -> MessageKind {
        match self {
            Self::Hello(_) => MessageKind::Hello,
            Self::Ready(_) => MessageKind::Ready,
            Self::Config(_) => MessageKind::Config,
            Self::Screenshot { .. } => MessageKind::Screenshot,
            Self::ScreenshotAck(_) => MessageKind::ScreenshotAck,
            Self::CaptureRequest(_) => MessageKind::CaptureRequest,
            Self::Ping => MessageKind::Ping,
            Self::Pong(_) => MessageKind::Pong,
            Self::Error(_) => MessageKind::Error,
            Self::Goodbye(_) => MessageKind::Goodbye,
        }
    }

    fn into_parts(self) -> Result<(MessageKind, Vec<u8>, Vec<u8>), PipeError> {
        let kind = self.kind();
        match self {
            Self::Hello(value) => Ok((kind, serde_json::to_vec(&value)?, Vec::new())),
            Self::Ready(value) | Self::Config(value) => {
                Ok((kind, serde_json::to_vec(&value)?, Vec::new()))
            }
            Self::Screenshot { metadata, payload } => {
                validate_screenshot(&metadata, &payload)?;
                Ok((kind, serde_json::to_vec(&metadata)?, payload))
            }
            Self::ScreenshotAck(value) => Ok((kind, serde_json::to_vec(&value)?, Vec::new())),
            Self::CaptureRequest(value) => Ok((kind, serde_json::to_vec(&value)?, Vec::new())),
            Self::Ping => Ok((kind, Vec::new(), Vec::new())),
            Self::Pong(value) => Ok((kind, serde_json::to_vec(&value)?, Vec::new())),
            Self::Error(value) => {
                validate_error(&value)?;
                Ok((kind, serde_json::to_vec(&value)?, Vec::new()))
            }
            Self::Goodbye(value) => Ok((kind, serde_json::to_vec(&value)?, Vec::new())),
        }
    }

    fn from_parts(
        kind: MessageKind,
        metadata: Vec<u8>,
        payload: Vec<u8>,
    ) -> Result<Self, PipeError> {
        if kind != MessageKind::Screenshot && !payload.is_empty() {
            return Err(invalid("payload is only valid for screenshots"));
        }
        if kind == MessageKind::Ping {
            if !metadata.is_empty() {
                return Err(invalid("ping metadata must be empty"));
            }
            return Ok(Self::Ping);
        }
        if metadata.is_empty() {
            return Err(invalid("message metadata must not be empty"));
        }
        Ok(match kind {
            MessageKind::Hello => Self::Hello(serde_json::from_slice(&metadata)?),
            MessageKind::Ready => Self::Ready(serde_json::from_slice(&metadata)?),
            MessageKind::Config => Self::Config(serde_json::from_slice(&metadata)?),
            MessageKind::Screenshot => {
                let metadata = serde_json::from_slice(&metadata)?;
                validate_screenshot(&metadata, &payload)?;
                Self::Screenshot { metadata, payload }
            }
            MessageKind::ScreenshotAck => Self::ScreenshotAck(serde_json::from_slice(&metadata)?),
            MessageKind::CaptureRequest => Self::CaptureRequest(serde_json::from_slice(&metadata)?),
            MessageKind::Ping => unreachable!("ping returned above"),
            MessageKind::Pong => Self::Pong(serde_json::from_slice(&metadata)?),
            MessageKind::Error => {
                let value = serde_json::from_slice(&metadata)?;
                validate_error(&value)?;
                Self::Error(value)
            }
            MessageKind::Goodbye => Self::Goodbye(serde_json::from_slice(&metadata)?),
        })
    }
}

fn validate_error(error: &ErrorMessage) -> Result<(), PipeError> {
    if error.message.chars().count() > MAX_ERROR_CHARS {
        return Err(invalid("error message exceeds 512 characters"));
    }
    Ok(())
}

pub fn validate_screenshot(metadata: &ScreenshotMetadata, payload: &[u8]) -> Result<(), PipeError> {
    if payload.is_empty() || payload.len() > MAX_PAYLOAD_BYTES {
        return Err(invalid("screenshot payload is empty or too large"));
    }
    if metadata.size != payload.len() as u64 {
        return Err(invalid("screenshot size does not match payload"));
    }
    if metadata.monitor > 15 {
        return Err(invalid("monitor exceeds the server limit"));
    }
    if metadata.width == 0
        || metadata.height == 0
        || metadata.width > MAX_DIMENSION
        || metadata.height > MAX_DIMENSION
    {
        return Err(invalid("invalid screenshot dimensions"));
    }
    if payload.len() < 12 || &payload[..4] != b"RIFF" || &payload[8..12] != b"WEBP" {
        return Err(invalid("screenshot payload is not RIFF/WEBP"));
    }
    if metadata.sha256.len() != 64
        || !metadata
            .sha256
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err(invalid("screenshot SHA-256 is not lowercase hex"));
    }
    let actual = format!("{:x}", Sha256::digest(payload));
    if metadata.sha256 != actual {
        return Err(invalid("screenshot SHA-256 does not match payload"));
    }
    Ok(())
}

fn header(
    kind: MessageKind,
    metadata_len: usize,
    payload_len: usize,
) -> Result<[u8; HEADER_BYTES], PipeError> {
    if metadata_len > MAX_METADATA_BYTES || payload_len > MAX_PAYLOAD_BYTES {
        return Err(invalid("frame exceeds protocol limits"));
    }
    let mut out = [0u8; HEADER_BYTES];
    out[..4].copy_from_slice(MAGIC);
    out[4..6].copy_from_slice(&PROTOCOL_VERSION.to_le_bytes());
    out[6..8].copy_from_slice(&(kind as u16).to_le_bytes());
    out[8..12].copy_from_slice(&(metadata_len as u32).to_le_bytes());
    out[12..16].copy_from_slice(&(payload_len as u32).to_le_bytes());
    Ok(out)
}

pub fn write_message(writer: &mut impl Write, message: &Message) -> Result<(), PipeError> {
    let (kind, metadata, payload) = message.clone().into_parts()?;
    let header = header(kind, metadata.len(), payload.len())?;
    writer.write_all(&header)?;
    writer.write_all(&metadata)?;
    writer.write_all(&payload)?;
    writer.flush()?;
    Ok(())
}

pub fn read_message(reader: &mut impl Read) -> Result<Message, PipeError> {
    let mut header = [0u8; HEADER_BYTES];
    reader.read_exact(&mut header)?;
    if &header[..4] != MAGIC {
        return Err(invalid("bad frame magic"));
    }
    let version = u16::from_le_bytes([header[4], header[5]]);
    if version != PROTOCOL_VERSION {
        return Err(invalid(format!("unsupported protocol version {version}")));
    }
    let kind = MessageKind::try_from(u16::from_le_bytes([header[6], header[7]]))?;
    let metadata_len = u32::from_le_bytes(header[8..12].try_into().expect("four bytes")) as usize;
    let payload_len = u32::from_le_bytes(header[12..16].try_into().expect("four bytes")) as usize;
    if metadata_len > MAX_METADATA_BYTES || payload_len > MAX_PAYLOAD_BYTES {
        return Err(invalid("frame exceeds protocol limits"));
    }
    if kind != MessageKind::Screenshot && payload_len != 0 {
        return Err(invalid("payload is only valid for screenshots"));
    }
    let mut metadata = vec![0u8; metadata_len];
    let mut payload = vec![0u8; payload_len];
    reader.read_exact(&mut metadata)?;
    reader.read_exact(&mut payload)?;
    Message::from_parts(kind, metadata, payload)
}

#[cfg(test)]
mod tests {
    use std::io::Cursor;

    use argus_core::config::PrivacyConfig;
    use chrono::TimeZone;

    use super::*;

    fn webp() -> Vec<u8> {
        b"RIFF\x04\x00\x00\x00WEBP".to_vec()
    }

    fn screenshot() -> Message {
        let payload = webp();
        Message::Screenshot {
            metadata: ScreenshotMetadata {
                capture_id: Uuid::from_u128(1),
                client_session_id: Uuid::from_u128(2),
                taken_at: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
                monitor: 0,
                trigger: UploadTrigger::Interval,
                width: 1920,
                height: 1080,
                backend: CaptureBackend::Dxgi,
                size: payload.len() as u64,
                sha256: format!("{:x}", Sha256::digest(&payload)),
            },
            payload,
        }
    }

    fn config() -> CaptureConfig {
        CaptureConfig {
            screenshot_interval_s: 300,
            privacy: PrivacyConfig {
                apps: vec!["keepass.exe".into()],
                url_patterns: vec!["bank.example".into()],
            },
        }
    }

    struct OneByteReader(Cursor<Vec<u8>>);

    impl Read for OneByteReader {
        fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
            let length = buffer.len().min(1);
            self.0.read(&mut buffer[..length])
        }
    }

    struct ShortWriter(Vec<u8>);

    impl Write for ShortWriter {
        fn write(&mut self, buffer: &[u8]) -> std::io::Result<usize> {
            let length = buffer.len().min(3);
            self.0.extend_from_slice(&buffer[..length]);
            Ok(length)
        }

        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    fn raw_frame(kind: u16, metadata_len: u32, payload_len: u32) -> Vec<u8> {
        let mut bytes = Vec::new();
        bytes.extend_from_slice(MAGIC);
        bytes.extend_from_slice(&PROTOCOL_VERSION.to_le_bytes());
        bytes.extend_from_slice(&kind.to_le_bytes());
        bytes.extend_from_slice(&metadata_len.to_le_bytes());
        bytes.extend_from_slice(&payload_len.to_le_bytes());
        bytes
    }

    #[test]
    fn screenshot_round_trips_through_fragmented_io() {
        let mut writer = ShortWriter(Vec::new());
        write_message(&mut writer, &screenshot()).unwrap();
        let mut reader = OneByteReader(Cursor::new(writer.0));
        assert_eq!(read_message(&mut reader).unwrap(), screenshot());
    }

    #[test]
    fn config_and_health_round_trip() {
        for message in [
            Message::Ready(config()),
            Message::Config(config()),
            Message::Pong(CaptureHealth {
                pipe_dropped: 2,
                capture_failures: 3,
                dxgi_fallbacks: 4,
                privacy_blanked: 5,
            }),
            Message::CaptureRequest(CaptureRequest {
                trigger: RequestTrigger::Alert,
            }),
            Message::ScreenshotAck(ScreenshotAck {
                capture_id: Uuid::from_u128(1),
                status: AckStatus::Duplicate,
            }),
        ] {
            let mut bytes = Vec::new();
            write_message(&mut bytes, &message).unwrap();
            assert_eq!(read_message(&mut Cursor::new(bytes)).unwrap(), message);
        }
    }

    #[test]
    fn ping_has_no_metadata() {
        let mut bytes = Vec::new();
        write_message(&mut bytes, &Message::Ping).unwrap();
        assert_eq!(&bytes[8..16], &[0; 8]);
        assert_eq!(
            read_message(&mut Cursor::new(bytes)).unwrap(),
            Message::Ping
        );
    }

    #[test]
    fn truncated_payload_is_an_error() {
        let mut bytes = Vec::new();
        write_message(&mut bytes, &screenshot()).unwrap();
        bytes.pop();
        assert!(matches!(
            read_message(&mut Cursor::new(bytes)),
            Err(PipeError::Io(error)) if error.kind() == std::io::ErrorKind::UnexpectedEof
        ));
    }

    #[test]
    fn bad_magic_version_and_kind_are_rejected() {
        let mut bytes = raw_frame(7, 0, 0);
        bytes[0] = b'X';
        assert!(read_message(&mut Cursor::new(bytes)).is_err());

        let mut bytes = raw_frame(7, 0, 0);
        bytes[4] = 2;
        assert!(read_message(&mut Cursor::new(bytes)).is_err());

        let bytes = raw_frame(999, 0, 0);
        assert!(read_message(&mut Cursor::new(bytes)).is_err());
    }

    #[test]
    fn declared_lengths_are_bounded_before_allocation() {
        let metadata = raw_frame(3, (MAX_METADATA_BYTES + 1) as u32, 0);
        assert!(matches!(
            read_message(&mut Cursor::new(metadata)),
            Err(PipeError::Invalid(_))
        ));
        let payload = raw_frame(4, 2, (MAX_PAYLOAD_BYTES + 1) as u32);
        assert!(matches!(
            read_message(&mut Cursor::new(payload)),
            Err(PipeError::Invalid(_))
        ));
    }

    #[test]
    fn non_screenshot_payload_is_rejected() {
        let mut bytes = raw_frame(7, 0, 1);
        bytes.push(0);
        assert!(matches!(
            read_message(&mut Cursor::new(bytes)),
            Err(PipeError::Invalid(_))
        ));
    }

    #[test]
    fn screenshot_hash_size_and_format_are_checked() {
        let Message::Screenshot {
            mut metadata,
            payload,
        } = screenshot()
        else {
            unreachable!()
        };
        metadata.sha256 = "0".repeat(64);
        assert!(Message::Screenshot {
            metadata: metadata.clone(),
            payload: payload.clone(),
        }
        .into_parts()
        .is_err());
        metadata.sha256 = format!("{:x}", Sha256::digest(&payload));
        metadata.size += 1;
        assert!(Message::Screenshot {
            metadata: metadata.clone(),
            payload: payload.clone(),
        }
        .into_parts()
        .is_err());
        metadata.size = payload.len() as u64;
        assert!(Message::Screenshot {
            metadata,
            payload: b"not a webp".to_vec(),
        }
        .into_parts()
        .is_err());
    }

    #[test]
    fn screenshot_monitor_and_dimensions_are_checked() {
        let Message::Screenshot {
            mut metadata,
            payload,
        } = screenshot()
        else {
            unreachable!()
        };
        metadata.monitor = 16;
        assert!(Message::Screenshot {
            metadata: metadata.clone(),
            payload: payload.clone(),
        }
        .into_parts()
        .is_err());
        metadata.monitor = 0;
        metadata.width = 0;
        assert!(Message::Screenshot { metadata, payload }
            .into_parts()
            .is_err());
    }

    #[test]
    fn error_diagnostic_is_bounded() {
        let error = ErrorMessage {
            capture_id: None,
            code: PipeErrorCode::Internal,
            retryable: true,
            message: "x".repeat(MAX_ERROR_CHARS + 1),
        };
        assert!(Message::Error(error).into_parts().is_err());
    }
}
