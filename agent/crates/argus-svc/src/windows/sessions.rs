//! Launch one `ses.exe` into every active interactive session.
//!
//! Takes the user's own token via WTSQueryUserToken, so the helper runs as the
//! logged-in user and can see that user's desktop. No elevation or injection.

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE, STILL_ACTIVE};
use windows::Win32::System::RemoteDesktop::*;
use windows::Win32::System::Threading::*;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ActiveSession {
    pub id: u32,
}

struct SessionBuffer(*mut WTS_SESSION_INFOW);

impl Drop for SessionBuffer {
    fn drop(&mut self) {
        unsafe {
            WTSFreeMemory(self.0.cast());
        }
    }
}

struct OwnedHandle(HANDLE);

impl Drop for OwnedHandle {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

/// An owned helper process handle retained for crash detection.
pub struct HelperProcess {
    handle: OwnedHandle,
    process_id: u32,
}

impl HelperProcess {
    pub fn process_id(&self) -> u32 {
        self.process_id
    }

    pub fn has_exited(&self) -> windows::core::Result<bool> {
        let mut exit_code = 0u32;
        unsafe {
            GetExitCodeProcess(self.handle.0, &mut exit_code)?;
        }
        Ok(exit_code != STILL_ACTIVE.0 as u32)
    }

    /// Stop the helper only when the session ends or the service is stopping.
    pub fn stop(&self) -> windows::core::Result<()> {
        unsafe { TerminateProcess(self.handle.0, 0) }
    }
}

/// Enumerate sessions that are Active (a logged-in desktop).
pub fn active_sessions() -> Vec<ActiveSession> {
    let mut out = Vec::new();
    unsafe {
        let mut buffer = SessionBuffer(std::ptr::null_mut());
        let mut count = 0u32;
        if WTSEnumerateSessionsW(WTS_CURRENT_SERVER_HANDLE, 0, 1, &mut buffer.0, &mut count)
            .is_err()
        {
            return out;
        }
        for i in 0..count as usize {
            let session = &*buffer.0.add(i);
            if session.State == WTSActive {
                out.push(ActiveSession {
                    id: session.SessionId,
                });
            }
        }
    }
    out
}

/// Spawn the helper into a session and retain its handle for the watchdog.
///
/// WTSQueryUserToken requires LocalSystem and SE_TCB_NAME. The service already
/// runs as LocalSystem. A missing-privilege error is a deployment bug, not a
/// reason to change service permissions or attempt an escalation workaround.
pub fn launch_helper(session_id: u32, exe: &str) -> windows::core::Result<HelperProcess> {
    unsafe {
        let mut token = HANDLE::default();
        WTSQueryUserToken(session_id, &mut token)?;
        let token = OwnedHandle(token);

        let mut desktop = wide("winsta0\\default");
        let mut startup = STARTUPINFOW {
            cb: std::mem::size_of::<STARTUPINFOW>() as u32,
            lpDesktop: PWSTR(desktop.as_mut_ptr()),
            ..Default::default()
        };
        let application = wide(exe);
        let mut command = wide(&format!("\"{exe}\""));
        let mut process = PROCESS_INFORMATION::default();

        CreateProcessAsUserW(
            token.0,
            PCWSTR(application.as_ptr()),
            PWSTR(command.as_mut_ptr()),
            None,
            None,
            false,
            CREATE_NO_WINDOW,
            None,
            PCWSTR::null(),
            &startup,
            &mut process,
        )?;
        let thread = OwnedHandle(process.hThread);
        drop(thread);
        Ok(HelperProcess {
            handle: OwnedHandle(process.hProcess),
            process_id: process.dwProcessId,
        })
    }
}

fn wide(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(std::iter::once(0)).collect()
}
