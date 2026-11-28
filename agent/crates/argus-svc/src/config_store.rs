//! Local persistence for the last known-good server configuration.

use std::path::Path;

use argus_core::config::AgentConfig;
use argus_core::CoreError;

pub fn load(path: &Path) -> Result<Option<AgentConfig>, CoreError> {
    match std::fs::read(path) {
        Ok(bytes) => Ok(Some(serde_json::from_slice(&bytes)?)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

pub fn load_or_default(path: &Path) -> Result<AgentConfig, CoreError> {
    Ok(load(path)?.unwrap_or_default())
}

pub fn save(path: &Path, config: &AgentConfig) -> Result<(), CoreError> {
    super::identity::write_durable(path, &serde_json::to_vec_pretty(config)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_config_uses_server_matching_defaults() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(
            load_or_default(&dir.path().join("config.json")).unwrap(),
            AgentConfig::default()
        );
    }

    #[test]
    fn save_then_load_round_trips_without_a_tmp_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("config.json");
        let config = AgentConfig {
            stealth: true,
            timezone: "Asia/Dhaka".into(),
            ..AgentConfig::default()
        };
        save(&path, &config).unwrap();
        assert_eq!(load(&path).unwrap(), Some(config));
        assert!(!dir.path().join("config.tmp").exists());
    }

    #[test]
    fn save_replaces_an_existing_config() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("config.json");
        save(&path, &AgentConfig::default()).unwrap();
        let updated = AgentConfig {
            screenshot_interval_s: 600,
            ..AgentConfig::default()
        };
        save(&path, &updated).unwrap();
        assert_eq!(load(&path).unwrap(), Some(updated));
    }

    #[test]
    fn malformed_config_is_an_error_not_a_silent_default() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("config.json");
        std::fs::write(&path, b"{not json").unwrap();
        assert!(load(&path).is_err());
    }
}
