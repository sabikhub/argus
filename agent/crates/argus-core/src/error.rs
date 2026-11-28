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
    /// Platform or configuration failure with no better variant. Never retried.
    #[error("{0}")]
    Other(String),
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
        assert!(!CoreError::Server {
            status: 400,
            body: "bad".into()
        }
        .is_retryable());
        assert!(!CoreError::NotEnrolled.is_retryable());
        assert!(!CoreError::Other("Win32 call failed".into()).is_retryable());
    }
}
