//! Install layout. Pure: the ProgramData root is injected so this unit-tests on
//! any OS. Windows supplies the known-folder path from Win32 at the call site.

use std::path::{Path, PathBuf};

/// The fixed product GUID, embedded at build time (see build.rs). This is the
/// same for every machine and every customer; it is not a random per-install ID.
pub const INSTALL_GUID: &str = env!("ARGUS_INSTALL_GUID");

/// Root folder name, e.g. `{6ADA0D1C-3393-4807-B174-DB2A896D0819}`.
pub fn folder_name() -> String {
    format!("{{{INSTALL_GUID}}}")
}

/// The install directory under a given ProgramData root.
pub fn install_dir(program_data: &Path) -> PathBuf {
    program_data.join(folder_name())
}

pub fn identity_path(program_data: &Path) -> PathBuf {
    install_dir(program_data).join("identity.bin")
}

pub fn config_path(program_data: &Path) -> PathBuf {
    install_dir(program_data).join("config.json")
}

pub fn log_dir(program_data: &Path) -> PathBuf {
    install_dir(program_data).join("logs")
}

/// The named pipe the session helper connects to. Fixed literal, not randomized.
pub fn pipe_name() -> String {
    format!(r"\\.\pipe\argus{{{}}}", INSTALL_GUID)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn install_dir_is_a_braced_guid_under_program_data() {
        let dir = install_dir(Path::new("/tmp/ProgramData"));
        assert_eq!(
            dir,
            Path::new("/tmp/ProgramData").join(format!("{{{INSTALL_GUID}}}"))
        );
        let name = dir.file_name().unwrap().to_str().unwrap();
        assert!(name.starts_with('{') && name.ends_with('}'));
    }

    #[test]
    fn guid_is_fixed_not_random() {
        assert_eq!(install_dir(Path::new("a")), install_dir(Path::new("a")));
        assert_eq!(INSTALL_GUID.len(), 36, "canonical dashed GUID");
    }

    #[test]
    fn pipe_name_is_prefixed_and_braced() {
        let p = pipe_name();
        assert!(p.starts_with(r"\\.\pipe\"));
        assert!(p.ends_with('}'));
        assert_eq!(p, pipe_name());
    }

    #[test]
    fn sub_paths_live_inside_the_install_dir() {
        let root = Path::new("/tmp/pd");
        let dir = install_dir(root);
        for p in [identity_path(root), config_path(root), log_dir(root)] {
            assert!(p.starts_with(&dir), "{p:?} escapes {dir:?}");
        }
    }
}
