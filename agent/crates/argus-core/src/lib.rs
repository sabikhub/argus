//! Argus agent core: crypto, wire protocol, config, durable queue, transport
//! seams, client orchestration, and the pure activity tracker.
//!
//! This crate is cross-platform and contains no Windows APIs, no screen/keystroke
//! capture, and no GUI. See `agent/SAFETY.md` for the safety boundary all Argus
//! code must honor.

pub mod activity;
pub mod client;
pub mod clock;
pub mod config;
pub mod crypto;
mod durable;
pub mod error;
pub mod input_count;
pub mod keystrokes;
pub mod privacy;
pub mod protocol;
pub mod queue;
pub mod screenshot_schedule;
pub mod transport;
pub mod websocket;

pub use error::CoreError;
