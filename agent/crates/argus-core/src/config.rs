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
            video: VideoConfig {
                enabled: true,
                fps: 1,
                width: 1280,
                segment_s: 300,
            },
            ocr: OcrConfig {
                enabled: true,
                video_frame_interval_s: 30,
            },
            keystrokes: KeystrokesConfig { enabled: true },
            privacy: PrivacyConfig {
                apps: vec![],
                url_patterns: vec![],
            },
            upload: UploadConfig {
                batch_interval_s: 30,
            },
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

    /// Atomic, durable write: serialize to `<path>.tmp`, fsync it, rename over
    /// `path`, then fsync the directory so the identity survives power loss.
    ///
    /// The identity holds the device key, so on Unix the file (and its temp) is
    /// created `0600` — owner read/write only. Windows ACL/DPAPI (machine-scope
    /// encryption of this file) is Plan 6; see the module docs.
    pub fn save(&self, path: &Path) -> Result<(), CoreError> {
        crate::durable::write_durable(path, &serde_json::to_vec_pretty(self)?, Some(0o600))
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
        assert_eq!(
            c.video,
            VideoConfig {
                enabled: true,
                fps: 1,
                width: 1280,
                segment_s: 300
            }
        );
        assert_eq!(
            c.ocr,
            OcrConfig {
                enabled: true,
                video_frame_interval_s: 30
            }
        );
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

    #[cfg(unix)]
    #[test]
    fn identity_file_is_mode_0600_on_unix() {
        use std::os::unix::fs::PermissionsExt;
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.json");
        DeviceIdentity {
            device_id: "dev-1".into(),
            device_key: "secret-key".into(),
        }
        .save(&path)
        .unwrap();
        let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600, "identity holds the device key: owner-only");
    }

    #[test]
    fn identity_save_then_load_round_trips() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.json");
        let id = DeviceIdentity {
            device_id: "dev-1".into(),
            device_key: "abc123".into(),
        };
        id.save(&path).unwrap();
        assert_eq!(DeviceIdentity::load(&path).unwrap(), Some(id));
    }
}
