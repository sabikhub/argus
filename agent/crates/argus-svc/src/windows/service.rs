//! Windows service registration.
//!
//! Creation uses the system-default security settings. Standard permissions are a
//! SAFETY.md requirement: a local Administrator must always be able to stop,
//! disable, and delete Argus with ordinary Windows management tools.

use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::ERROR_SERVICE_EXISTS;
use windows::Win32::System::Services::*;

pub const SERVICE_NAME: &str = "argus-svc";
pub const DISPLAY_NAME: &str = "Argus Monitoring Agent";
pub const DESCRIPTION: &str = concat!(
    "Argus employee monitoring agent, deployed by ",
    env!("ARGUS_ORGANIZATION"),
    ". Managed by your IT department."
);

fn wide(s: &str) -> Vec<u16> {
    OsStr::new(s)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

struct ServiceHandle(SC_HANDLE);

impl Drop for ServiceHandle {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseServiceHandle(self.0);
        }
    }
}

fn configure(service: SC_HANDLE, description: &mut [u16]) -> windows::core::Result<()> {
    unsafe {
        let mut description = SERVICE_DESCRIPTIONW {
            lpDescription: PWSTR(description.as_mut_ptr()),
        };
        ChangeServiceConfig2W(
            service,
            SERVICE_CONFIG_DESCRIPTION,
            Some((&mut description as *mut SERVICE_DESCRIPTIONW).cast()),
        )?;

        let mut actions = [
            SC_ACTION {
                Type: SC_ACTION_RESTART,
                Delay: 0,
            },
            SC_ACTION {
                Type: SC_ACTION_RESTART,
                Delay: 5000,
            },
            SC_ACTION {
                Type: SC_ACTION_RESTART,
                Delay: 30000,
            },
        ];
        let mut recovery = SERVICE_FAILURE_ACTIONSW {
            dwResetPeriod: 86_400,
            lpRebootMsg: PWSTR::null(),
            lpCommand: PWSTR::null(),
            cActions: actions.len() as u32,
            lpsaActions: actions.as_mut_ptr(),
        };
        ChangeServiceConfig2W(
            service,
            SERVICE_CONFIG_FAILURE_ACTIONS,
            Some((&mut recovery as *mut SERVICE_FAILURE_ACTIONSW).cast()),
        )
    }
}

/// Register the service as LocalSystem. Existing installations are updated.
pub fn install(exe_path: &OsStr) -> windows::core::Result<()> {
    unsafe {
        let scm = ServiceHandle(OpenSCManagerW(
            PCWSTR::null(),
            PCWSTR::null(),
            SC_MANAGER_CREATE_SERVICE | SC_MANAGER_CONNECT,
        )?);
        let name = wide(SERVICE_NAME);
        let display = wide(DISPLAY_NAME);
        let bin: Vec<u16> = exe_path.encode_wide().chain(std::iter::once(0)).collect();

        let service = match CreateServiceW(
            scm.0,
            PCWSTR(name.as_ptr()),
            PCWSTR(display.as_ptr()),
            SERVICE_ALL_ACCESS,
            SERVICE_WIN32_OWN_PROCESS,
            SERVICE_AUTO_START,
            SERVICE_ERROR_NORMAL,
            PCWSTR(bin.as_ptr()),
            PCWSTR::null(),
            None,
            PCWSTR::null(),
            PCWSTR::null(),
            PCWSTR::null(),
        ) {
            Ok(handle) => ServiceHandle(handle),
            Err(e) if e.code() == ERROR_SERVICE_EXISTS.to_hresult() => {
                let handle = ServiceHandle(OpenServiceW(
                    scm.0,
                    PCWSTR(name.as_ptr()),
                    SERVICE_ALL_ACCESS,
                )?);
                ChangeServiceConfigW(
                    handle.0,
                    SERVICE_WIN32_OWN_PROCESS,
                    SERVICE_AUTO_START,
                    SERVICE_ERROR_NORMAL,
                    PCWSTR(bin.as_ptr()),
                    PCWSTR::null(),
                    None,
                    PCWSTR::null(),
                    PCWSTR::null(),
                    PCWSTR::null(),
                    PCWSTR(display.as_ptr()),
                )?;
                handle
            }
            Err(e) => return Err(e),
        };

        configure(service.0, &mut wide(DESCRIPTION))
    }
}

/// Mark the service for deletion using the standard SCM operation.
pub fn uninstall() -> windows::core::Result<()> {
    unsafe {
        let scm = ServiceHandle(OpenSCManagerW(
            PCWSTR::null(),
            PCWSTR::null(),
            SC_MANAGER_CONNECT,
        )?);
        let name = wide(SERVICE_NAME);
        let service = ServiceHandle(OpenServiceW(scm.0, PCWSTR(name.as_ptr()), DELETE)?);
        DeleteService(service.0)
    }
}
