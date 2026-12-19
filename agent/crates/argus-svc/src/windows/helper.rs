//! Session-helper pipe client and identity discovery.

use std::collections::VecDeque;
use std::fs::File;
use std::os::windows::io::{AsRawHandle, FromRawHandle};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use anyhow::{anyhow, Context};
use chrono::Utc;
use uuid::Uuid;
use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    CloseHandle, ERROR_PIPE_BUSY, E_FAIL, GENERIC_READ, GENERIC_WRITE, HANDLE, HLOCAL,
};
use windows::Win32::Security::Authorization::ConvertSidToStringSidW;
use windows::Win32::Security::{
    GetTokenInformation, LookupAccountSidW, TokenUser, TOKEN_QUERY, TOKEN_USER,
};
use windows::Win32::Storage::FileSystem::{
    CreateFileW, FILE_FLAG_OVERLAPPED, FILE_SHARE_MODE, OPEN_EXISTING,
};
use windows::Win32::System::Pipes::{
    SetNamedPipeHandleState, WaitNamedPipeW, PIPE_READMODE_BYTE, PIPE_WAIT,
};
use windows::Win32::System::RemoteDesktop::ProcessIdToSessionId;
use windows::Win32::System::Threading::{GetCurrentProcess, GetCurrentProcessId, OpenProcessToken};
use windows::Win32::System::IO::CancelIoEx;

use super::pipe_io::PipeStream;
use crate::control::StopSignal;
use crate::paths;
use crate::pipe_protocol::{
    self, CaptureConfig, CaptureHealth, CaptureRequest, Goodbye, Hello, Message, ScreenshotMetadata,
};

const MAX_PENDING_CAPTURES: usize = 2;
const MAX_RECONNECT_DELAY: Duration = Duration::from_secs(30);

#[derive(Debug, Clone)]
pub enum HelperControl {
    Config(CaptureConfig),
    Capture(CaptureRequest),
}

#[derive(Default)]
struct SharedHealth(Mutex<CaptureHealth>);

pub struct HelperClient {
    stop: StopSignal,
    pending: Arc<(Mutex<VecDeque<Message>>, Condvar)>,
    controls: Mutex<mpsc::Receiver<HelperControl>>,
    config: Arc<Mutex<Option<CaptureConfig>>>,
    health: Arc<SharedHealth>,
    worker: Option<JoinHandle<()>>,
}

impl HelperClient {
    pub fn start(hello: Hello, stop: StopSignal) -> anyhow::Result<Self> {
        let pending = Arc::new((Mutex::new(VecDeque::new()), Condvar::new()));
        let (control_sender, control_receiver) = mpsc::channel();
        let config = Arc::new(Mutex::new(None));
        let health = Arc::new(SharedHealth::default());
        let worker = {
            let pending = pending.clone();
            let stop = stop.clone();
            let config = config.clone();
            let health = health.clone();
            std::thread::Builder::new()
                .name("argus-helper-pipe".into())
                .spawn(move || {
                    run_client(hello, stop, pending, control_sender, config, health);
                })
                .context("could not start helper pipe worker")?
        };
        Ok(Self {
            stop,
            pending,
            controls: Mutex::new(control_receiver),
            config,
            health,
            worker: Some(worker),
        })
    }

    pub fn submit_screenshot(&self, metadata: ScreenshotMetadata, payload: Vec<u8>) -> bool {
        if pipe_protocol::validate_screenshot(&metadata, &payload).is_err() {
            self.note_capture_failure();
            return false;
        }
        let (queue, wake) = &*self.pending;
        let mut queue = lock(queue);
        if queue.len() >= MAX_PENDING_CAPTURES {
            self.bump(|health| {
                health.pipe_dropped = health.pipe_dropped.saturating_add(1);
            });
            return false;
        }
        queue.push_back(Message::Screenshot { metadata, payload });
        wake.notify_one();
        true
    }

    pub fn next_control(&self, timeout: Duration) -> Option<HelperControl> {
        lock(&self.controls).recv_timeout(timeout).ok()
    }

    pub fn config(&self) -> Option<CaptureConfig> {
        lock(&self.config).clone()
    }

    pub fn health(&self) -> CaptureHealth {
        lock(&self.health.0).clone()
    }

    pub fn note_capture_failure(&self) {
        self.bump(|health| {
            health.capture_failures = health.capture_failures.saturating_add(1);
        });
    }

    pub fn note_dxgi_fallback(&self) {
        self.bump(|health| {
            health.dxgi_fallbacks = health.dxgi_fallbacks.saturating_add(1);
        });
    }

    pub fn note_privacy_blank(&self) {
        self.bump(|health| {
            health.privacy_blanked = health.privacy_blanked.saturating_add(1);
        });
    }

    fn bump(&self, update: impl FnOnce(&mut CaptureHealth)) {
        update(&mut lock(&self.health.0));
    }

    pub fn shutdown(&mut self) {
        self.stop.stop();
        self.pending.1.notify_all();
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

impl Drop for HelperClient {
    fn drop(&mut self) {
        self.shutdown();
    }
}

struct Connection {
    writer: PipeStream,
    reader: JoinHandle<()>,
    events: mpsc::Receiver<ReaderEvent>,
}

enum ReaderEvent {
    Message(Message),
    Closed,
}

fn run_client(
    hello: Hello,
    stop: StopSignal,
    pending: Arc<(Mutex<VecDeque<Message>>, Condvar)>,
    controls: mpsc::Sender<HelperControl>,
    config: Arc<Mutex<Option<CaptureConfig>>>,
    health: Arc<SharedHealth>,
) {
    let mut connection: Option<Connection> = None;
    let mut ready = false;
    let mut awaiting_ack = false;
    let mut reconnect_at = Instant::now();
    let mut reconnect_delay = Duration::from_secs(1);

    while !stop.is_stopped() {
        if connection.is_none() && Instant::now() >= reconnect_at {
            match connect(&hello) {
                Ok(connected) => {
                    connection = Some(connected);
                    tracing::debug!("helper pipe connected");
                    ready = false;
                    awaiting_ack = false;
                    reconnect_delay = Duration::from_secs(1);
                }
                Err(error) => {
                    tracing::debug!(%error, "helper pipe connection failed");
                    reconnect_at = Instant::now() + reconnect_delay;
                    reconnect_delay = (reconnect_delay * 2).min(MAX_RECONNECT_DELAY);
                }
            }
        }

        let mut disconnect = false;
        if let Some(active) = connection.as_ref() {
            while let Ok(event) = active.events.try_recv() {
                match event {
                    ReaderEvent::Message(Message::Ready(updated))
                    | ReaderEvent::Message(Message::Config(updated)) => {
                        *lock(&config) = Some(updated.clone());
                        let _ = controls.send(HelperControl::Config(updated));
                        ready = true;
                        tracing::debug!("capture configuration received");
                    }
                    ReaderEvent::Message(Message::CaptureRequest(request)) => {
                        let _ = controls.send(HelperControl::Capture(request));
                        tracing::debug!("manual capture request received");
                    }
                    ReaderEvent::Message(Message::Ping) => {
                        let pong = Message::Pong(lock(&health.0).clone());
                        if write(active, &pong).is_err() {
                            disconnect = true;
                            break;
                        }
                    }
                    ReaderEvent::Message(Message::ScreenshotAck(ack)) => {
                        let mut queue = lock(&pending.0);
                        if awaiting_ack
                            && queue
                                .front()
                                .is_some_and(|message| capture_id(message) == Some(ack.capture_id))
                        {
                            queue.pop_front();
                            awaiting_ack = false;
                        }
                    }
                    ReaderEvent::Message(Message::Error(remote)) => {
                        if remote.retryable {
                            disconnect = true;
                            break;
                        }
                        if let Some(capture_id) = remote.capture_id {
                            lock(&pending.0).retain(|message| capture_id_of(message) != capture_id);
                            awaiting_ack = false;
                        }
                    }
                    ReaderEvent::Message(Message::Goodbye(_)) => disconnect = true,
                    ReaderEvent::Message(_) => {}
                    ReaderEvent::Closed => {
                        disconnect = true;
                        break;
                    }
                }
            }

            if !disconnect && ready && !awaiting_ack {
                let next = lock(&pending.0).front().cloned();
                if let Some(message) = next {
                    match write(active, &message) {
                        Ok(()) => awaiting_ack = true,
                        Err(_) => disconnect = true,
                    }
                }
            }
        }

        if disconnect {
            if let Some(active) = connection.take() {
                close_connection(active);
            }
            ready = false;
            awaiting_ack = false;
            reconnect_at = Instant::now() + reconnect_delay;
            reconnect_delay = (reconnect_delay * 2).min(MAX_RECONNECT_DELAY);
        }

        let (queue, wake) = &*pending;
        let queue = lock(queue);
        let _ = wake.wait_timeout(queue, Duration::from_millis(20));
    }

    if let Some(active) = connection.take() {
        let _ = write(
            &active,
            &Message::Goodbye(Goodbye {
                ended_at: Utc::now(),
            }),
        );
        close_connection(active);
    }
}

fn capture_id(message: &Message) -> Option<Uuid> {
    match message {
        Message::Screenshot { metadata, .. } => Some(metadata.capture_id),
        _ => None,
    }
}

fn capture_id_of(message: &Message) -> Uuid {
    capture_id(message).unwrap_or_else(Uuid::nil)
}

fn write(connection: &Connection, message: &Message) -> Result<(), pipe_protocol::PipeError> {
    let mut writer = &connection.writer;
    pipe_protocol::write_message(&mut writer, message)
}

fn close_connection(connection: Connection) {
    unsafe {
        let _ = CancelIoEx(HANDLE(connection.writer.as_raw_handle()), None);
    }
    drop(connection.writer);
    let _ = connection.reader.join();
}

fn connect(hello: &Hello) -> anyhow::Result<Connection> {
    let mut file = PipeStream::new(connect_file()?);
    pipe_protocol::write_message(&mut file, &Message::Hello(hello.clone()))?;
    let mut reader = file.try_clone()?;
    let (sender, receiver) = mpsc::channel();
    let reader = std::thread::Builder::new()
        .name("argus-helper-pipe-reader".into())
        .spawn(move || loop {
            tracing::debug!("helper pipe reader waiting");
            match pipe_protocol::read_message(&mut reader) {
                Ok(message) => {
                    tracing::debug!("helper pipe frame read");
                    if sender.send(ReaderEvent::Message(message)).is_err() {
                        return;
                    }
                }
                Err(error) => {
                    tracing::debug!(%error, "helper pipe reader closed");
                    let _ = sender.send(ReaderEvent::Closed);
                    return;
                }
            }
        })
        .context("could not start helper pipe reader")?;
    Ok(Connection {
        writer: file,
        reader,
        events: receiver,
    })
}

fn connect_file() -> anyhow::Result<File> {
    let name = super::pipe::wide(&paths::pipe_name());
    let handle = unsafe {
        CreateFileW(
            PCWSTR(name.as_ptr()),
            GENERIC_READ.0 | GENERIC_WRITE.0,
            FILE_SHARE_MODE(0),
            None,
            OPEN_EXISTING,
            FILE_FLAG_OVERLAPPED,
            HANDLE::default(),
        )
    };
    let handle = match handle {
        Ok(handle) => handle,
        Err(error) if error.code() == ERROR_PIPE_BUSY.to_hresult() => {
            if !unsafe { WaitNamedPipeW(PCWSTR(name.as_ptr()), 1_000) }.as_bool() {
                return Err(windows::core::Error::from_win32().into());
            }
            unsafe {
                CreateFileW(
                    PCWSTR(name.as_ptr()),
                    GENERIC_READ.0 | GENERIC_WRITE.0,
                    FILE_SHARE_MODE(0),
                    None,
                    OPEN_EXISTING,
                    FILE_FLAG_OVERLAPPED,
                    HANDLE::default(),
                )?
            }
        }
        Err(error) => return Err(error.into()),
    };
    let mode = PIPE_READMODE_BYTE | PIPE_WAIT;
    unsafe {
        SetNamedPipeHandleState(handle, Some(&mode), None, None)?;
    }
    Ok(unsafe { File::from_raw_handle(handle.0) })
}

pub fn current_hello() -> anyhow::Result<Hello> {
    let mut windows_session_id = 0u32;
    unsafe {
        ProcessIdToSessionId(GetCurrentProcessId(), &mut windows_session_id)?;
    }
    let mut token = HANDLE::default();
    unsafe {
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token)?;
    }
    let token = OwnedHandle(token);
    let (sid, username, domain) = token_identity(token.0)?;
    Ok(Hello {
        session: argus_core::protocol::SessionInfo {
            client_session_id: Uuid::now_v7(),
            sid,
            username,
            domain,
            started_at: Utc::now(),
            ended_at: None,
        },
        windows_session_id,
    })
}

fn token_identity(token: HANDLE) -> anyhow::Result<(String, String, String)> {
    let mut length = 0u32;
    unsafe {
        let _ = GetTokenInformation(token, TokenUser, None, 0, &mut length);
    }
    if length == 0 {
        return Err(anyhow!("process token has no user information"));
    }
    let mut buffer = vec![0u8; length as usize];
    unsafe {
        GetTokenInformation(
            token,
            TokenUser,
            Some(buffer.as_mut_ptr().cast()),
            length,
            &mut length,
        )?;
    }
    let user = unsafe { &*(buffer.as_ptr().cast::<TOKEN_USER>()) };
    let sid = unsafe { string_sid(user.User.Sid)? };
    let (username, domain) = unsafe { account_name(user.User.Sid)? };
    Ok((sid, username, domain))
}

unsafe fn string_sid(sid: windows::Win32::Security::PSID) -> windows::core::Result<String> {
    let mut raw = PWSTR::null();
    ConvertSidToStringSidW(sid, &mut raw)?;
    let value = pwstr(raw);
    if !raw.0.is_null() {
        let _ = windows::Win32::Foundation::LocalFree(HLOCAL(raw.0.cast()));
    }
    value
}

unsafe fn account_name(
    sid: windows::Win32::Security::PSID,
) -> windows::core::Result<(String, String)> {
    let mut name_length = 0u32;
    let mut domain_length = 0u32;
    let mut sid_use = windows::Win32::Security::SID_NAME_USE::default();
    let _ = LookupAccountSidW(
        PCWSTR::null(),
        sid,
        PWSTR::null(),
        &mut name_length,
        PWSTR::null(),
        &mut domain_length,
        &mut sid_use,
    );
    let mut name = vec![0u16; name_length as usize];
    let mut domain = vec![0u16; domain_length as usize];
    LookupAccountSidW(
        PCWSTR::null(),
        sid,
        PWSTR(name.as_mut_ptr()),
        &mut name_length,
        PWSTR(domain.as_mut_ptr()),
        &mut domain_length,
        &mut sid_use,
    )?;
    Ok((
        String::from_utf16_lossy(&name[..name_length as usize]),
        String::from_utf16_lossy(&domain[..domain_length as usize]),
    ))
}

unsafe fn pwstr(value: PWSTR) -> windows::core::Result<String> {
    if value.0.is_null() {
        return Err(windows::core::Error::new(
            E_FAIL,
            "Windows returned a null string",
        ));
    }
    let length = (0..).take_while(|index| *value.0.add(*index) != 0).count();
    Ok(String::from_utf16_lossy(std::slice::from_raw_parts(
        value.0, length,
    )))
}

struct OwnedHandle(HANDLE);

impl Drop for OwnedHandle {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

fn lock<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}
