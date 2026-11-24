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
