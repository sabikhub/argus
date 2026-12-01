//! Windows service registration.
//!
//! Creation uses the system-default security settings. Standard permissions are a
//! SAFETY.md requirement: a local Administrator must always be able to stop,
//! disable, and delete Argus with ordinary Windows management tools.

use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    ERROR_ALREADY_EXISTS, ERROR_SERVICE_EXISTS, ERROR_SERVICE_SPECIFIC_ERROR,
};
use windows::Win32::Storage::FileSystem::DELETE;
use windows::Win32::System::Services::*;

pub const SERVICE_NAME: &str = "argus-svc";
/// Account the service must run under. `WTSQueryUserToken` requires LocalSystem
/// plus SE_TCB_NAME, so any other account means no session helper is ever
/// launched and the machine silently reports nothing.
const LOCAL_SYSTEM_ACCOUNT: &str = r"NT AUTHORITY\LocalSystem";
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
        )?;

        // Without this flag the actions above fire ONLY when the process dies
        // without reporting SERVICE_STOPPED. Argus reports SERVICE_STOPPED with a
        // non-zero exit code on a start-up failure (no network, missing token,
        // corrupt identity), so recovery would never run and the PC would sit
        // offline until someone noticed. MSDN: fFailureActionsOnNonCrashFailures
        // queues actions when the service enters SERVICE_STOPPED with a
        // dwWin32ExitCode other than ERROR_SUCCESS.
        let mut flag = SERVICE_FAILURE_ACTIONS_FLAG {
            fFailureActionsOnNonCrashFailures: true.into(),
        };
        ChangeServiceConfig2W(
            service,
            SERVICE_CONFIG_FAILURE_ACTIONS_FLAG,
            Some((&mut flag as *mut SERVICE_FAILURE_ACTIONS_FLAG).cast()),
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
                // Set the account explicitly. Passing NULL preserves whatever the
                // existing service uses, and a service not running as LocalSystem
                // cannot call WTSQueryUserToken, so no session helper would ever
                // start. An empty password means "the LocalSystem account".
                let account = wide(LOCAL_SYSTEM_ACCOUNT);
                let empty = wide("");
                ChangeServiceConfigW(
                    handle.0,
                    SERVICE_WIN32_OWN_PROCESS,
                    SERVICE_AUTO_START,
                    SERVICE_ERROR_NORMAL,
                    PCWSTR(bin.as_ptr()),
                    PCWSTR::null(),
                    None,
                    PCWSTR::null(),
                    PCWSTR(account.as_ptr()),
                    PCWSTR(empty.as_ptr()),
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
        let service = ServiceHandle(OpenServiceW(scm.0, PCWSTR(name.as_ptr()), DELETE.0)?);
        DeleteService(service.0)
    }
}

use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::OnceLock;

use crate::control::StopSignal;

type ServiceRunner = fn(StopSignal) -> anyhow::Result<()>;

static RUNNER: OnceLock<ServiceRunner> = OnceLock::new();
static STOP: OnceLock<StopSignal> = OnceLock::new();
static STATUS_HANDLE: AtomicIsize = AtomicIsize::new(0);

fn report_status(
    state: SERVICE_STATUS_CURRENT_STATE,
    accepted: u32,
    wait_hint: u32,
    exit_code: u32,
    specific_exit: u32,
) -> windows::core::Result<()> {
    let handle = SERVICE_STATUS_HANDLE(STATUS_HANDLE.load(Ordering::SeqCst) as *mut _);
    let status = SERVICE_STATUS {
        dwServiceType: SERVICE_WIN32_OWN_PROCESS,
        dwCurrentState: state,
        dwControlsAccepted: accepted,
        dwWin32ExitCode: exit_code,
        dwServiceSpecificExitCode: specific_exit,
        dwCheckPoint: 0,
        dwWaitHint: wait_hint,
    };
    unsafe { SetServiceStatus(handle, &status) }
}

unsafe extern "system" fn control_handler(
    control: u32,
    _event_type: u32,
    _event_data: *mut std::ffi::c_void,
    _context: *mut std::ffi::c_void,
) -> u32 {
    if matches!(control, SERVICE_CONTROL_STOP | SERVICE_CONTROL_SHUTDOWN) {
        // Report STOP_PENDING before waking the worker. If the worker ran first it
        // could report SERVICE_STOPPED before this handler reported STOP_PENDING,
        // leaving SCM with a backwards transition and `sc stop` apparently hung.
        if let Err(error) = report_status(SERVICE_STOP_PENDING, 0, 5_000, 0, 0) {
            tracing::warn!(%error, "could not report SERVICE_STOP_PENDING");
        }
        if let Some(stop) = STOP.get() {
            stop.stop();
        }
    }
    0
}

unsafe extern "system" fn service_main(_argc: u32, _argv: *mut PWSTR) {
    let name = wide(SERVICE_NAME);
    let handle =
        match RegisterServiceCtrlHandlerExW(PCWSTR(name.as_ptr()), Some(control_handler), None) {
            Ok(handle) => handle,
            Err(error) => {
                tracing::error!(%error, "could not register the service control handler");
                return;
            }
        };
    STATUS_HANDLE.store(handle.0 as isize, Ordering::SeqCst);
    let _ = report_status(SERVICE_START_PENDING, 0, 10_000, 0, 0);
    let _ = report_status(
        SERVICE_RUNNING,
        SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN | SERVICE_ACCEPT_SESSIONCHANGE,
        0,
        0,
        0,
    );

    let stop = STOP
        .get()
        .expect("dispatcher initialized stop signal")
        .clone();
    let result = RUNNER.get().expect("dispatcher initialized runner")(stop);
    let (exit_code, specific_exit) = if let Err(error) = result {
        tracing::error!(%error, "service loop stopped with an error");
        (ERROR_SERVICE_SPECIFIC_ERROR.0, 1)
    } else {
        (0, 0)
    };
    let _ = report_status(SERVICE_STOPPED, 0, 0, exit_code, specific_exit);
}

/// Connect the portable service body to the Windows SCM dispatcher.
pub fn run(runner: ServiceRunner) -> windows::core::Result<()> {
    // `OnceLock::set` returns the rejected value on failure, and `StopSignal` is
    // deliberately not `Debug`, so `.expect()` cannot format it. A second call is
    // a bug in our own startup path, not a runtime condition: report it plainly.
    if STOP.set(StopSignal::default()).is_err() || RUNNER.set(runner).is_err() {
        return Err(windows::core::Error::new(
            ERROR_ALREADY_EXISTS.to_hresult(),
            "ServiceDispatcher::run called twice",
        ));
    }
    let mut name = wide(SERVICE_NAME);
    let table = [
        SERVICE_TABLE_ENTRYW {
            lpServiceName: PWSTR(name.as_mut_ptr()),
            lpServiceProc: Some(service_main),
        },
        SERVICE_TABLE_ENTRYW::default(),
    ];
    unsafe { StartServiceCtrlDispatcherW(table.as_ptr()) }
}
