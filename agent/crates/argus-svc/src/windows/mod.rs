//! Platform gateway. Only Win32 service and session pieces live behind
//! `cfg(windows)`; everything else in this crate is portable and unit-tested.

pub mod helper;
pub mod pipe;
pub mod service;
pub mod sessions;
