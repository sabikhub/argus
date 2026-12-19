//! Platform gateway. Only Win32 service and session pieces live behind
//! `cfg(windows)`; everything else in this crate is portable and unit-tested.

pub mod capture;
pub mod context;
pub mod helper;
pub mod pipe;
pub mod pipe_io;
pub mod screenshot;
pub mod service;
pub mod sessions;
