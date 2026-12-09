//! Cross-platform WebSocket implementation of the agent message sink.
//!
//! A small Tokio runtime owns the socket on a background thread. The synchronous
//! `MessageSink` only queues serialized frames, leaving reconnects, fresh HMAC
//! timestamps, and inbound command handling to that worker. An optional handler
//! routes supported commands without coupling this crate to an operating system.

use std::sync::Arc;

use futures_util::{SinkExt, StreamExt};
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::Message;
use url::Url;

use crate::clock::{Backoff, Clock, SystemClock};
use crate::config::DeviceIdentity;
use crate::crypto::sign;
use crate::error::CoreError;
use crate::protocol::{AgentCommand, AgentMessage, ServerMessage};
use crate::transport::MessageSink;

pub const AGENT_WEBSOCKET_PATH: &str = "/ws/agent";
pub const COMMAND_NOT_SUPPORTED: &str = "not supported yet";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CommandOutcome {
    pub command: AgentCommand,
    pub status: &'static str,
}

/// Default command policy: acknowledge every command as unsupported and do nothing.
pub fn handle_command(command: AgentCommand) -> CommandOutcome {
    CommandOutcome {
        command,
        status: COMMAND_NOT_SUPPORTED,
    }
}

pub type CommandHandler = Arc<dyn Fn(AgentCommand) -> CommandOutcome + Send + Sync + 'static>;

pub fn handle_server_frame(frame: &str) -> Result<Vec<CommandOutcome>, CoreError> {
    let handler: CommandHandler = Arc::new(handle_command);
    handle_server_frame_with(frame, &handler)
}

pub fn handle_server_frame_with(
    frame: &str,
    handler: &CommandHandler,
) -> Result<Vec<CommandOutcome>, CoreError> {
    let message: ServerMessage = serde_json::from_str(frame)?;
    Ok(match message {
        ServerMessage::Commands { commands } => commands
            .into_iter()
            .map(|command| handler(command))
            .collect(),
        ServerMessage::Pong | ServerMessage::Unknown => Vec::new(),
    })
}

pub fn encode_agent_message(message: &AgentMessage) -> Result<String, CoreError> {
    Ok(serde_json::to_string(message)?)
}

/// Build a freshly signed connection URL. The signature covers only the fixed
/// path, not its query string, exactly as the HTTP device authenticator does.
pub fn signed_connect_url(
    base_url: &str,
    identity: &DeviceIdentity,
    timestamp: &str,
) -> Result<String, CoreError> {
    let mut url = Url::parse(base_url)
        .map_err(|error| CoreError::Other(format!("invalid Argus base URL: {error}")))?;
    let scheme = match url.scheme() {
        "http" | "ws" => "ws",
        "https" | "wss" => "wss",
        other => {
            return Err(CoreError::Other(format!(
                "unsupported Argus base URL scheme: {other}"
            )))
        }
    };
    url.set_scheme(scheme)
        .map_err(|_| CoreError::Other("cannot select WebSocket URL scheme".into()))?;
    url.set_path(AGENT_WEBSOCKET_PATH);
    url.set_fragment(None);
    url.set_query(None);
    let signature = sign(
        &identity.device_key,
        "GET",
        AGENT_WEBSOCKET_PATH,
        timestamp,
        b"",
    );
    url.query_pairs_mut()
        .append_pair("device_id", &identity.device_id)
        .append_pair("ts", timestamp)
        .append_pair("sig", &signature);
    Ok(url.into())
}

pub struct WebSocketSink {
    outgoing: mpsc::UnboundedSender<String>,
}

impl WebSocketSink {
    pub fn new(base_url: &str, identity: DeviceIdentity) -> Result<Self, CoreError> {
        Self::with_command_handler(base_url, identity, handle_command)
    }

    pub fn with_command_handler<F>(
        base_url: &str,
        identity: DeviceIdentity,
        handler: F,
    ) -> Result<Self, CoreError>
    where
        F: Fn(AgentCommand) -> CommandOutcome + Send + Sync + 'static,
    {
        signed_connect_url(base_url, &identity, "0")?;
        let base_url = base_url.to_owned();
        let handler: CommandHandler = Arc::new(handler);
        let (outgoing, incoming) = mpsc::unbounded_channel();
        std::thread::Builder::new()
            .name("argus-websocket".into())
            .spawn(move || {
                let runtime = match tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()
                {
                    Ok(runtime) => runtime,
                    Err(error) => {
                        tracing::warn!(%error, "WebSocket runtime could not start");
                        return;
                    }
                };
                runtime.block_on(run_worker(base_url, identity, incoming, handler));
            })?;
        Ok(Self { outgoing })
    }
}

impl MessageSink for WebSocketSink {
    fn send_message(&self, message: &AgentMessage) -> Result<(), CoreError> {
        let frame = encode_agent_message(message)?;
        self.outgoing
            .send(frame)
            .map_err(|_| CoreError::Transport("WebSocket worker has stopped".into()))
    }
}

async fn run_worker(
    base_url: String,
    identity: DeviceIdentity,
    mut incoming: mpsc::UnboundedReceiver<String>,
    handler: CommandHandler,
) {
    let mut backoff = Backoff::new();
    loop {
        if incoming.is_closed() {
            return;
        }
        let timestamp = SystemClock.unix_timestamp_string();
        let url = match signed_connect_url(&base_url, &identity, &timestamp) {
            Ok(url) => url,
            Err(error) => {
                tracing::warn!(%error, "cannot build agent WebSocket URL");
                return;
            }
        };
        match tokio_tungstenite::connect_async(url.as_str()).await {
            Ok((socket, _)) => {
                if let Err(error) = run_connection(socket, &mut incoming, &handler).await {
                    tracing::warn!(%error, "agent WebSocket connection failed");
                }
            }
            Err(error) => {
                tracing::warn!(%error, "agent WebSocket connection could not be established");
            }
        }
        if incoming.is_closed() {
            return;
        }
        let delay = backoff.next_delay();
        tracing::debug!(?delay, "reconnecting agent WebSocket after backoff");
        tokio::time::sleep(delay).await;
    }
}

async fn run_connection<S>(
    socket: tokio_tungstenite::WebSocketStream<S>,
    incoming: &mut mpsc::UnboundedReceiver<String>,
    handler: &CommandHandler,
) -> Result<(), CoreError>
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin,
{
    let (mut writer, mut reader) = socket.split();
    loop {
        tokio::select! {
            outbound = incoming.recv() => {
                match outbound {
                    Some(frame) => writer.send(Message::Text(frame.into())).await
                        .map_err(|error| CoreError::Transport(error.to_string()))?,
                    None => {
                        writer.close().await.map_err(|error| CoreError::Transport(error.to_string()))?;
                        return Ok(());
                    }
                }
            }
            inbound = reader.next() => {
                match inbound {
                    Some(Ok(Message::Text(frame))) => match handle_server_frame_with(&frame, handler) {
                        Ok(outcomes) => {
                            for outcome in outcomes {
                                tracing::warn!(
                                    command = ?outcome.command,
                                    status = outcome.status,
                                    "agent command outcome"
                                );
                            }
                        }
                        Err(error) => tracing::warn!(%error, "ignoring malformed server WebSocket frame"),
                    },
                    Some(Ok(Message::Ping(payload))) => writer.send(Message::Pong(payload)).await
                        .map_err(|error| CoreError::Transport(error.to_string()))?,
                    Some(Ok(Message::Close(_))) | None => return Ok(()),
                    Some(Ok(_)) => tracing::debug!("ignoring non-text server WebSocket frame"),
                    Some(Err(error)) => return Err(CoreError::Transport(error.to_string())),
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use chrono::{TimeZone, Utc};

    use super::*;
    use crate::protocol::Heartbeat;

    fn identity() -> DeviceIdentity {
        DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        }
    }

    #[test]
    fn https_base_becomes_a_signed_wss_agent_url() {
        let timestamp = "1764000000";
        let url = signed_connect_url(
            "https://argus.example/ignored?old=value",
            &identity(),
            timestamp,
        )
        .unwrap();
        let parsed = Url::parse(&url).unwrap();
        assert_eq!(parsed.scheme(), "wss");
        assert_eq!(parsed.path(), AGENT_WEBSOCKET_PATH);
        assert_eq!(parsed.fragment(), None);
        let params: std::collections::HashMap<_, _> = parsed.query_pairs().collect();
        assert_eq!(params["device_id"], identity().device_id);
        assert_eq!(params["ts"], timestamp);
        assert_eq!(
            params["sig"],
            sign(
                &identity().device_key,
                "GET",
                AGENT_WEBSOCKET_PATH,
                timestamp,
                b""
            )
        );
    }

    #[test]
    fn every_timestamp_produces_a_fresh_signature() {
        let first = signed_connect_url("http://127.0.0.1:8000", &identity(), "100").unwrap();
        let second = signed_connect_url("http://127.0.0.1:8000", &identity(), "101").unwrap();
        assert_ne!(first, second);
        assert!(first.starts_with("ws://127.0.0.1:8000/ws/agent?"));
        assert!(second.contains("ts=101"));
    }

    #[test]
    fn invalid_base_url_is_a_configuration_error() {
        let error = signed_connect_url("file:///tmp/agent", &identity(), "100").unwrap_err();
        assert!(matches!(error, CoreError::Other(_)));
    }

    #[test]
    fn lock_logoff_and_screenshot_commands_are_logged_noops() {
        let outcomes = handle_server_frame(
            r#"{"type":"commands","commands":["lock","logoff","screenshot_now"]}"#,
        )
        .unwrap();
        assert_eq!(outcomes.len(), 3);
        assert_eq!(outcomes[0].command, AgentCommand::Lock);
        assert_eq!(outcomes[1].command, AgentCommand::Logoff);
        assert_eq!(outcomes[2].command, AgentCommand::ScreenshotNow);
        assert!(outcomes
            .iter()
            .all(|outcome| outcome.status == COMMAND_NOT_SUPPORTED));
    }

    #[test]
    fn a_command_handler_can_route_only_screenshots() {
        let handler: CommandHandler = Arc::new(|command| CommandOutcome {
            command,
            status: if command == AgentCommand::ScreenshotNow {
                "queued"
            } else {
                COMMAND_NOT_SUPPORTED
            },
        });
        let outcomes = handle_server_frame_with(
            r#"{"type":"commands","commands":["lock","screenshot_now"]}"#,
            &handler,
        )
        .unwrap();
        assert_eq!(outcomes[0].status, COMMAND_NOT_SUPPORTED);
        assert_eq!(outcomes[1].status, "queued");
    }

    #[test]
    fn pong_and_unknown_frames_have_no_command_outcomes() {
        assert!(handle_server_frame(r#"{"type":"pong"}"#)
            .unwrap()
            .is_empty());
        assert!(handle_server_frame(r#"{"type":"future"}"#)
            .unwrap()
            .is_empty());
        assert!(handle_server_frame("not json").is_err());
    }

    #[test]
    fn heartbeat_is_encoded_as_a_type_tagged_text_frame() {
        let frame = encode_agent_message(&AgentMessage::Heartbeat(Heartbeat {
            device_id: "d1".into(),
            sent_at: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
            health: Default::default(),
        }))
        .unwrap();
        let value: serde_json::Value = serde_json::from_str(&frame).unwrap();
        assert_eq!(
            value,
            serde_json::json!({
                "type": "heartbeat",
                "device_id": "d1",
                "sent_at": "2025-11-24T16:00:00Z",
                "health": {}
            })
        );
    }

    #[test]
    fn reconnect_backoff_remains_capped() {
        let mut backoff = Backoff::new();
        for _ in 0..20 {
            backoff.next_delay();
        }
        assert_eq!(backoff.next_delay(), Duration::from_secs(300));
    }
}
