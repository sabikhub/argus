//! Launch one `ses.exe` into every active interactive session.
//!
//! Takes the user's own token via WTSQueryUserToken, so the helper runs as the
//! logged-in user and can see that user's desktop. No elevation or injection.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant};

use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE, STILL_ACTIVE};
use windows::Win32::System::Environment::{CreateEnvironmentBlock, DestroyEnvironmentBlock};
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
pub fn active_sessions() -> windows::core::Result<Vec<ActiveSession>> {
    let mut out = Vec::new();
    unsafe {
        let mut buffer = SessionBuffer(std::ptr::null_mut());
        let mut count = 0u32;
        WTSEnumerateSessionsW(WTS_CURRENT_SERVER_HANDLE, 0, 1, &mut buffer.0, &mut count)?;
        for i in 0..count as usize {
            let session = &*buffer.0.add(i);
            if session.State == WTSActive {
                out.push(ActiveSession {
                    id: session.SessionId,
                });
            }
        }
    }
    Ok(out)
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

        // Build the environment from the *user's* token. Passing NULL would give
        // the helper the LocalSystem service environment, so USERPROFILE,
        // APPDATA, LOCALAPPDATA, TEMP and USERNAME would all describe SYSTEM —
        // any profile-dependent code would read or write the wrong place.
        let mut environment = std::ptr::null_mut();
        CreateEnvironmentBlock(&mut environment, token.0, false)?;
        let environment = EnvironmentBlock(environment);

        let mut desktop = wide("winsta0\\default");
        let startup = STARTUPINFOW {
            cb: std::mem::size_of::<STARTUPINFOW>() as u32,
            lpDesktop: PWSTR(desktop.as_mut_ptr()),
            ..Default::default()
        };
        let application = wide(exe);
        let mut command = wide(&format!("\"{exe}\""));
        let mut process = PROCESS_INFORMATION::default();

        // Start in the install directory, not the service's working directory
        // (usually System32).
        let workdir = wide(
            std::path::Path::new(exe)
                .parent()
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default()
                .as_str(),
        );

        CreateProcessAsUserW(
            token.0,
            PCWSTR(application.as_ptr()),
            PWSTR(command.as_mut_ptr()),
            None,
            None,
            false,
            CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
            Some(environment.0),
            PCWSTR(workdir.as_ptr()),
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

/// Frees a `CreateEnvironmentBlock` result exactly once, including on the error
/// path when `CreateProcessAsUserW` fails.
struct EnvironmentBlock(*mut std::ffi::c_void);

impl Drop for EnvironmentBlock {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                let _ = DestroyEnvironmentBlock(self.0);
            }
        }
    }
}

fn wide(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(std::iter::once(0)).collect()
}

use crate::watchdog::{Action, Exit, Policy, Watchdog};

/// Retry interval for a launch error that may clear on its own (no active session
/// yet, session changing, transient SCM condition).
const TRANSIENT_RETRY: Duration = Duration::from_secs(2);

/// Retry interval for an error an operator must fix first. Long, but not infinite:
/// installing as LocalSystem later should recover without a reboot.
const PERMANENT_RETRY: Duration = Duration::from_secs(300);

/// Errors that a plain retry will not fix. `WTSQueryUserToken` returns
/// ERROR_PRIVILEGE_NOT_HELD when the caller is not LocalSystem; no amount of
/// retrying changes that, so we must not spin or exhaust a crash budget.
fn is_permanent_launch_error(error: &windows::core::Error) -> bool {
    const ERROR_PRIVILEGE_NOT_HELD: i32 = 1314;
    error.code().0 & 0xFFFF == ERROR_PRIVILEGE_NOT_HELD
        || error.code() == windows::Win32::Foundation::E_ACCESSDENIED
}

struct Child {
    process: HelperProcess,
    started: Instant,
}

/// Reconciles desired active sessions with running helpers and restart policy.
pub struct SessionSupervisor {
    exe: String,
    children: HashMap<u32, Child>,
    watchdogs: HashMap<u32, Watchdog>,
    restart_at: HashMap<u32, Instant>,
    stopped: HashSet<u32>,
    helper_sessions: Arc<RwLock<HashMap<u32, u32>>>,
}

impl SessionSupervisor {
    pub fn new(exe: &Path) -> Self {
        Self {
            exe: exe.to_string_lossy().into_owned(),
            children: HashMap::new(),
            watchdogs: HashMap::new(),
            restart_at: HashMap::new(),
            stopped: HashSet::new(),
            helper_sessions: Arc::new(RwLock::new(HashMap::new())),
        }
    }

    pub fn authorizer(&self) -> impl Fn(u32, u32) -> bool + Send + Sync + 'static {
        let helpers = self.helper_sessions.clone();
        move |process_id, session_id| {
            helpers
                .read()
                .unwrap_or_else(|error| error.into_inner())
                .get(&process_id)
                == Some(&session_id)
        }
    }

    pub fn active_count(&self) -> usize {
        self.children.len()
    }

    pub fn restart_count(&self) -> u32 {
        self.watchdogs.values().map(Watchdog::restarts).sum()
    }

    fn crashed(&mut self, session_id: u32) {
        let watchdog = self
            .watchdogs
            .entry(session_id)
            .or_insert_with(|| Watchdog::new(Policy::default()));
        match watchdog.on_exit(Exit::Crashed) {
            Action::Restart(delay) => {
                self.restart_at.insert(session_id, Instant::now() + delay);
            }
            Action::Stop => {
                self.stopped.insert(session_id);
                self.restart_at.remove(&session_id);
                tracing::error!(session_id, "helper restart budget exhausted");
            }
        }
    }

    pub fn reconcile(&mut self) {
        let now = Instant::now();
        let active: HashSet<u32> = match active_sessions() {
            Ok(sessions) => sessions.into_iter().map(|s| s.id).collect(),
            Err(error) => {
                tracing::warn!(%error, "could not enumerate sessions; retaining current helpers");
                return;
            }
        };

        let known: HashSet<u32> = self
            .children
            .keys()
            .chain(self.watchdogs.keys())
            .chain(self.stopped.iter())
            .copied()
            .collect();
        let ended: Vec<u32> = known
            .into_iter()
            .filter(|id| !active.contains(id))
            .collect();
        for id in ended {
            if let Some(child) = self.children.remove(&id) {
                self.helper_sessions
                    .write()
                    .unwrap_or_else(|error| error.into_inner())
                    .remove(&child.process.process_id());
                let _ = child.process.stop();
            }
            self.watchdogs.remove(&id);
            self.restart_at.remove(&id);
            self.stopped.remove(&id);
        }

        let exited: Vec<u32> = self
            .children
            .iter()
            .filter_map(|(id, child)| match child.process.has_exited() {
                Ok(true) => Some(*id),
                Ok(false) => None,
                Err(error) => {
                    tracing::warn!(%error, session_id = *id, "could not poll helper");
                    None
                }
            })
            .collect();
        for id in exited {
            let child = self.children.remove(&id).expect("exited child exists");
            self.helper_sessions
                .write()
                .unwrap_or_else(|error| error.into_inner())
                .remove(&child.process.process_id());
            if child.started.elapsed() >= Duration::from_secs(60) {
                if let Some(watchdog) = self.watchdogs.get_mut(&id) {
                    watchdog.note_healthy();
                }
            }
            tracing::warn!(session_id = id, "helper exited unexpectedly");
            self.crashed(id);
        }

        for id in active {
            if self.children.contains_key(&id) || self.stopped.contains(&id) {
                continue;
            }
            if self.restart_at.get(&id).is_some_and(|at| *at > now) {
                continue;
            }
            match launch_helper(id, &self.exe) {
                Ok(process) => {
                    tracing::info!(
                        session_id = id,
                        process_id = process.process_id(),
                        "helper started"
                    );
                    self.helper_sessions
                        .write()
                        .unwrap_or_else(|error| error.into_inner())
                        .insert(process.process_id(), id);
                    self.children.insert(
                        id,
                        Child {
                            process,
                            started: now,
                        },
                    );
                    self.restart_at.remove(&id);
                }
                Err(error) => {
                    // A launch failure is NOT a crash: no process ever existed, so
                    // counting it as one burns the restart budget and locks the
                    // session out permanently. This is what a console run as a
                    // normal user hits (WTSQueryUserToken needs LocalSystem), and
                    // it must stay retryable once the service runs properly.
                    if is_permanent_launch_error(&error) {
                        // Retrying cannot succeed without an operator fix, so back
                        // off for a long interval instead of spinning.
                        tracing::error!(
                            %error,
                            session_id = id,
                            "cannot launch session helper; check the service account runs as \
                             LocalSystem. Will retry in {PERMANENT_RETRY:?}"
                        );
                        self.restart_at.insert(id, now + PERMANENT_RETRY);
                    } else {
                        tracing::warn!(%error, session_id = id, "could not launch helper");
                        self.restart_at.insert(id, now + TRANSIENT_RETRY);
                    }
                }
            }
        }
    }

    pub fn stop_all(&mut self) {
        self.helper_sessions
            .write()
            .unwrap_or_else(|error| error.into_inner())
            .clear();
        for (_, child) in self.children.drain() {
            let _ = child.process.stop();
        }
        self.watchdogs.clear();
        self.restart_at.clear();
        self.stopped.clear();
    }
}
