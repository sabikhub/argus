//! Argus Windows service support. See `agent/SAFETY.md`.

pub mod identity;
pub mod paths;
pub mod runner;
pub mod watchdog;

#[cfg(windows)]
pub mod windows;
