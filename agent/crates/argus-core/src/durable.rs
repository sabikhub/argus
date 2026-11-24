//! Durable, atomic file writes shared by the queue and the identity store.
//!
//! A plain `write(tmp) + rename` is atomic but not durable: after a power loss
//! the file contents, or the rename itself, can still be missing or truncated
//! because they sit only in the OS page cache. We therefore fsync the file
//! before the rename and fsync the containing directory after it, so a record
//! the agent considered "pushed" is actually on stable storage.
//!
//! True power-loss behaviour cannot be exercised by a unit test; tests only
//! confirm the bytes are readable after a simulated reopen.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::Path;

use crate::error::CoreError;

/// Atomically and durably write `bytes` to `path`.
///
/// Writes `<path>.tmp`, `sync_all()`s it, renames over `path`, then best-effort
/// fsyncs the parent directory so the rename is persisted too. On platforms or
/// filesystems where directory fsync errors, that error is ignored — the file's
/// own fsync is the load-bearing guarantee.
///
/// On Unix, `mode` (when `Some`) is applied to the temp file at creation time so
/// the final file is never briefly world-readable; `None` uses the umask
/// default. `mode` is ignored on non-Unix platforms (Windows ACL/DPAPI is Plan 6).
pub(crate) fn write_durable(path: &Path, bytes: &[u8], mode: Option<u32>) -> Result<(), CoreError> {
    let _ = mode; // consumed here; only read on Unix below
    let tmp = path.with_extension("tmp");
    {
        let mut opts = OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            if let Some(m) = mode {
                opts.mode(m);
            }
        }
        let mut f = opts.open(&tmp)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if let Some(m) = mode {
                // Enforce the mode before writing the key, even if a stale temp
                // from a prior crash pre-existed (OpenOptions.mode only applies
                // to a freshly created file).
                f.set_permissions(std::fs::Permissions::from_mode(m))?;
            }
        }
        f.write_all(bytes)?;
        f.sync_all()?;
    }
    std::fs::rename(&tmp, path)?;
    fsync_parent_dir(path);
    Ok(())
}

/// Best-effort fsync of the directory containing `path`, so the rename entry is
/// durable. Ignored where the platform cannot fsync a directory.
fn fsync_parent_dir(path: &Path) {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            if let Ok(dir) = File::open(parent) {
                let _ = dir.sync_all();
            }
        }
    }
}
