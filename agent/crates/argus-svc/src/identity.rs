//! Device identity persistence. On Windows the key material is encrypted with
//! DPAPI bound to the *service account*; elsewhere the bytes pass through so the
//! logic is testable.
//!
//! The device key is a bearer credential for the whole device, so who can decrypt
//! it matters. `CRYPTPROTECT_LOCAL_MACHINE` is deliberately NOT used: Microsoft
//! documents that with that flag "any user on the computer ... can decrypt the
//! data", and the install folder lives under ProgramData where inherited ACLs let
//! standard users read files. A monitored employee could then lift the key and
//! impersonate the device. Without the flag the blob binds to the user who sealed
//! it — the LocalSystem service — so an interactive user cannot unseal it.

use std::fs;
use std::io::Write;
use std::path::Path;

use argus_core::config::DeviceIdentity;
use argus_core::CoreError;

#[cfg(windows)]
mod protect {
    use windows::Win32::Foundation::{LocalFree, HLOCAL};
    use windows::Win32::Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    };

    use super::*;

    fn blob(bytes: &[u8]) -> Result<CRYPT_INTEGER_BLOB, CoreError> {
        Ok(CRYPT_INTEGER_BLOB {
            cbData: u32::try_from(bytes.len())
                .map_err(|_| CoreError::Other("identity is too large for DPAPI".into()))?,
            pbData: bytes.as_ptr().cast_mut(),
        })
    }

    fn copy_and_free(out: &CRYPT_INTEGER_BLOB) -> Vec<u8> {
        unsafe {
            let bytes = if out.cbData == 0 {
                Vec::new()
            } else {
                std::slice::from_raw_parts(out.pbData, out.cbData as usize).to_vec()
            };
            let _ = LocalFree(HLOCAL(out.pbData.cast()));
            bytes
        }
    }

    pub fn seal(plain: &[u8]) -> Result<Vec<u8>, CoreError> {
        unsafe {
            let input = blob(plain)?;
            let mut out = CRYPT_INTEGER_BLOB::default();
            CryptProtectData(
                &input,
                windows::core::w!("Argus identity"),
                None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
            .map_err(|e| CoreError::Other(format!("CryptProtectData: {e}")))?;
            Ok(copy_and_free(&out))
        }
    }

    pub fn unseal(sealed: &[u8]) -> Result<Vec<u8>, CoreError> {
        unsafe {
            let input = blob(sealed)?;
            let mut out = CRYPT_INTEGER_BLOB::default();
            CryptUnprotectData(
                &input,
                None,
                None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
            .map_err(|e| CoreError::Other(format!("CryptUnprotectData: {e}")))?;
            Ok(copy_and_free(&out))
        }
    }
}

#[cfg(not(windows))]
mod protect {
    use super::*;

    pub fn seal(plain: &[u8]) -> Result<Vec<u8>, CoreError> {
        Ok(plain.to_vec())
    }

    pub fn unseal(sealed: &[u8]) -> Result<Vec<u8>, CoreError> {
        Ok(sealed.to_vec())
    }
}

/// Load the identity, unsealing DPAPI on Windows. `None` when not yet enrolled.
pub fn load(path: &Path) -> Result<Option<DeviceIdentity>, CoreError> {
    match fs::read(path) {
        Ok(sealed) => {
            let plain = protect::unseal(&sealed)?;
            Ok(Some(serde_json::from_slice(&plain)?))
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.into()),
    }
}

#[cfg(not(windows))]
fn replace_file(source: &Path, destination: &Path) -> Result<(), CoreError> {
    fs::rename(source, destination)?;
    Ok(())
}

#[cfg(windows)]
fn replace_file(source: &Path, destination: &Path) -> Result<(), CoreError> {
    use std::os::windows::ffi::OsStrExt;

    use windows::core::PCWSTR;
    use windows::Win32::Storage::FileSystem::{
        MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
    };

    let source: Vec<u16> = source.as_os_str().encode_wide().chain(Some(0)).collect();
    let destination: Vec<u16> = destination
        .as_os_str()
        .encode_wide()
        .chain(Some(0))
        .collect();
    unsafe {
        MoveFileExW(
            PCWSTR(source.as_ptr()),
            PCWSTR(destination.as_ptr()),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
        .map_err(|e| CoreError::Other(format!("MoveFileExW: {e}")))
    }
}

pub(crate) fn write_durable(path: &Path, bytes: &[u8]) -> Result<(), CoreError> {
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir)?;
    }
    let tmp = path.with_extension("tmp");
    {
        let mut opts = fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut file = opts.open(&tmp)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            file.set_permissions(fs::Permissions::from_mode(0o600))?;
        }
        file.write_all(bytes)?;
        file.sync_all()?;
    }
    replace_file(&tmp, path)?;
    if let Some(dir) = path.parent() {
        if let Ok(dir) = fs::File::open(dir) {
            let _ = dir.sync_all();
        }
    }
    Ok(())
}

/// Persist the identity, sealing DPAPI on Windows. Written through the install
/// dir with a temp-and-rename so a crash cannot leave a truncated identity.
pub fn save(path: &Path, id: &DeviceIdentity) -> Result<(), CoreError> {
    let plain = serde_json::to_vec(id)?;
    let sealed = protect::seal(&plain)?;
    write_durable(path, &sealed)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn identity() -> DeviceIdentity {
        DeviceIdentity {
            device_id: "b3f1c2a4-0000-4000-8000-000000000001".into(),
            device_key: "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06".into(),
        }
    }

    #[test]
    fn save_then_load_round_trips() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.bin");
        let id = identity();
        save(&path, &id).unwrap();
        assert_eq!(load(&path).unwrap(), Some(id));
    }

    #[test]
    fn missing_identity_is_none_not_an_error() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(load(&dir.path().join("nope.bin")).unwrap(), None);
    }

    #[test]
    fn save_leaves_no_tmp_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.bin");
        save(&path, &identity()).unwrap();
        assert!(!dir.path().join("identity.tmp").exists());
    }

    #[cfg(unix)]
    #[test]
    fn identity_file_is_owner_only_on_unix() {
        use std::os::unix::fs::PermissionsExt;

        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("identity.bin");
        save(&path, &identity()).unwrap();
        assert_eq!(
            fs::metadata(path).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
}
