//! Argus Windows service support. See `agent/SAFETY.md`.

pub mod capture_store;
pub mod config_store;
pub mod control;
pub mod http;
pub mod identity;
pub mod paths;
pub mod pipe_protocol;
pub mod runner;
pub mod watchdog;

#[cfg(windows)]
pub mod windows;
