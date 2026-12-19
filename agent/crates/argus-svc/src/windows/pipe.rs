//! Local-only named-pipe server. Every connection has one reader and one writer.

use std::collections::HashMap;
use std::fs::File;
use std::os::windows::io::{AsRawHandle, FromRawHandle};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::JoinHandle;

use anyhow::{anyhow, Context};
use argus_core::config::AgentConfig;
use uuid::Uuid;
use windows::core::PCWSTR;
use windows::Win32::Foundation::{
    CloseHandle, ERROR_PIPE_CONNECTED, GENERIC_READ, GENERIC_WRITE, HANDLE, HLOCAL,
    INVALID_HANDLE_VALUE,
};
use windows::Win32::Security::Authorization::{
    ConvertStringSecurityDescriptorToSecurityDescriptorW, SDDL_REVISION_1,
};
use windows::Win32::Security::{PSECURITY_DESCRIPTOR, SECURITY_ATTRIBUTES};
use windows::Win32::Storage::FileSystem::{
    CreateFileW, FILE_FLAGS_AND_ATTRIBUTES, FILE_FLAG_OVERLAPPED, FILE_SHARE_MODE, OPEN_EXISTING,
    PIPE_ACCESS_DUPLEX,
};
use windows::Win32::System::Pipes::{
    CreateNamedPipeW, DisconnectNamedPipe, GetNamedPipeClientProcessId, PIPE_READMODE_BYTE,
    PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_UNLIMITED_INSTANCES, PIPE_WAIT,
};
use windows::Win32::System::IO::CancelIoEx;

use super::pipe_io::{self, PipeStream};
use crate::capture_store::CaptureStore;
use crate::control::StopSignal;
use crate::paths;
use crate::pipe_protocol::{
    self, CaptureConfig, CaptureHealth, CaptureRequest, ErrorMessage, Message, PipeErrorCode,
    ScreenshotAck,
};

const PIPE_BUFFER_BYTES: u32 = 64 * 1024;
const CONTROL_QUEUE: usize = 16;
const PIPE_SDDL: &str = "O:SYG:SYD:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;IU)";

pub type Authorizer = Arc<dyn Fn(u32, u32) -> bool + Send + Sync + 'static>;

#[derive(Clone)]
struct ClientEntry {
    connection_id: u64,
    sender: mpsc::SyncSender<Message>,
}

struct HubInner {
    config: Mutex<CaptureConfig>,
    clients: Mutex<HashMap<Uuid, ClientEntry>>,
    health: Mutex<HashMap<Uuid, CaptureHealth>>,
    retired_health: Mutex<CaptureHealth>,
}

#[derive(Clone)]
pub struct PipeHub {
    inner: Arc<HubInner>,
}

impl PipeHub {
    fn new(config: CaptureConfig) -> Self {
        Self {
            inner: Arc::new(HubInner {
                config: Mutex::new(config),
                clients: Mutex::new(HashMap::new()),
                health: Mutex::new(HashMap::new()),
                retired_health: Mutex::new(CaptureHealth::default()),
            }),
        }
    }

    fn config(&self) -> CaptureConfig {
        lock(&self.inner.config).clone()
    }

    pub fn connected_helpers(&self) -> usize {
        lock(&self.inner.clients).len()
    }

    pub fn update_config(&self, config: &AgentConfig) {
        let config = CaptureConfig::from(config);
        *lock(&self.inner.config) = config.clone();
        self.broadcast(Message::Config(config));
    }

    pub fn request_capture(&self, request: CaptureRequest) {
        self.broadcast(Message::CaptureRequest(request));
    }

    pub fn ping(&self) {
        self.broadcast(Message::Ping);
    }

    pub fn health(&self) -> CaptureHealth {
        let retired = lock(&self.inner.retired_health).clone();
        lock(&self.inner.health)
            .values()
            .fold(retired, |mut total, health| {
                accumulate(&mut total, health);
                total
            })
    }

    fn attach(
        &self,
        client_session_id: Uuid,
        connection_id: u64,
        sender: mpsc::SyncSender<Message>,
    ) {
        lock(&self.inner.clients).insert(
            client_session_id,
            ClientEntry {
                connection_id,
                sender,
            },
        );
    }

    fn detach(&self, client_session_id: Uuid, connection_id: u64) {
        let mut clients = lock(&self.inner.clients);
        let detached = clients
            .get(&client_session_id)
            .is_some_and(|client| client.connection_id == connection_id);
        if detached {
            clients.remove(&client_session_id);
        }
        drop(clients);
        if detached {
            if let Some(health) = lock(&self.inner.health).remove(&client_session_id) {
                accumulate(&mut lock(&self.inner.retired_health), &health);
            }
        }
    }

    fn record_health(&self, client_session_id: Uuid, health: CaptureHealth) {
        lock(&self.inner.health).insert(client_session_id, health);
    }

    fn broadcast(&self, message: Message) {
        lock(&self.inner.clients).retain(|_, client| {
            !matches!(
                client.sender.try_send(message.clone()),
                Err(mpsc::TrySendError::Disconnected(_))
            )
        });
    }
}

fn accumulate(total: &mut CaptureHealth, health: &CaptureHealth) {
    total.pipe_dropped = total.pipe_dropped.saturating_add(health.pipe_dropped);
    total.capture_failures = total
        .capture_failures
        .saturating_add(health.capture_failures);
    total.dxgi_fallbacks = total.dxgi_fallbacks.saturating_add(health.dxgi_fallbacks);
    total.privacy_blanked = total.privacy_blanked.saturating_add(health.privacy_blanked);
}

fn lock<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

pub struct PipeServer {
    hub: PipeHub,
    stop: StopSignal,
    active: Arc<Mutex<HashMap<u64, usize>>>,
    listener: Option<JoinHandle<()>>,
    workers: Arc<Mutex<Vec<JoinHandle<()>>>>,
    stopped: bool,
}

impl PipeServer {
    pub fn start(
        config: &AgentConfig,
        store: CaptureStore,
        stop: StopSignal,
        authorizer: Authorizer,
    ) -> anyhow::Result<Self> {
        let hub = PipeHub::new(CaptureConfig::from(config));
        let active = Arc::new(Mutex::new(HashMap::new()));
        let workers = Arc::new(Mutex::new(Vec::new()));
        let listener = {
            let hub = hub.clone();
            let stop = stop.clone();
            let active = active.clone();
            let workers = workers.clone();
            std::thread::Builder::new()
                .name("argus-pipe-listener".into())
                .spawn(move || listen(stop, hub, store, authorizer, active, workers))
                .context("could not start named-pipe listener")?
        };
        Ok(Self {
            hub,
            stop,
            active,
            listener: Some(listener),
            workers,
            stopped: false,
        })
    }

    pub fn hub(&self) -> PipeHub {
        self.hub.clone()
    }

    pub fn shutdown(&mut self) {
        if self.stopped {
            return;
        }
        self.stopped = true;
        self.stop.stop();
        let _ = connect_for_shutdown();
        cancel_active(&self.active);
        if let Some(listener) = self.listener.take() {
            let _ = listener.join();
        }
        cancel_active(&self.active);
        for worker in lock(&self.workers).drain(..) {
            let _ = worker.join();
        }
    }
}

impl Drop for PipeServer {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn listen(
    stop: StopSignal,
    hub: PipeHub,
    store: CaptureStore,
    authorizer: Authorizer,
    active: Arc<Mutex<HashMap<u64, usize>>>,
    workers: Arc<Mutex<Vec<JoinHandle<()>>>>,
) {
    static NEXT_CONNECTION: AtomicU64 = AtomicU64::new(1);
    while !stop.is_stopped() {
        let connection_id = NEXT_CONNECTION.fetch_add(1, Ordering::Relaxed);
        let handle = match create_pipe() {
            Ok(handle) => handle,
            Err(error) => {
                tracing::error!(%error, "could not create capture pipe");
                stop.wait(std::time::Duration::from_secs(1));
                continue;
            }
        };
        lock(&active).insert(connection_id, handle.0 as usize);
        match connect_client(handle) {
            Ok(()) if !stop.is_stopped() => {
                let file = unsafe { File::from_raw_handle(handle.0) };
                let worker = {
                    let hub = hub.clone();
                    let store = store.clone();
                    let authorizer = authorizer.clone();
                    let active = active.clone();
                    let handle = handle.0 as usize;
                    std::thread::Builder::new()
                        .name(format!("argus-pipe-{connection_id}"))
                        .spawn(move || {
                            let handle = HANDLE(handle as *mut std::ffi::c_void);
                            let _guard = ConnectionGuard {
                                handle,
                                connection_id,
                                active,
                            };
                            if let Err(error) =
                                serve_connection(file, connection_id, hub, store, authorizer)
                            {
                                tracing::debug!(%error, connection_id, "capture pipe closed");
                            }
                        })
                };
                match worker {
                    Ok(worker) => lock(&workers).push(worker),
                    Err(error) => {
                        tracing::warn!(%error, "could not start capture pipe worker");
                        lock(&active).remove(&connection_id);
                    }
                }
            }
            Ok(()) => {
                lock(&active).remove(&connection_id);
                unsafe {
                    let _ = DisconnectNamedPipe(handle);
                    let _ = CloseHandle(handle);
                }
            }
            Err(error) => {
                lock(&active).remove(&connection_id);
                unsafe {
                    let _ = CloseHandle(handle);
                }
                if !stop.is_stopped() {
                    tracing::warn!(%error, "capture pipe connection failed");
                }
            }
        }
    }
}

struct ConnectionGuard {
    handle: HANDLE,
    connection_id: u64,
    active: Arc<Mutex<HashMap<u64, usize>>>,
}

impl Drop for ConnectionGuard {
    fn drop(&mut self) {
        unsafe {
            let _ = DisconnectNamedPipe(self.handle);
        }
        lock(&self.active).remove(&self.connection_id);
    }
}

fn serve_connection(
    file: File,
    connection_id: u64,
    hub: PipeHub,
    store: CaptureStore,
    authorizer: Authorizer,
) -> anyhow::Result<()> {
    let mut file = PipeStream::new(file);
    let hello = match pipe_protocol::read_message(&mut file) {
        Ok(Message::Hello(hello)) => hello,
        Ok(_) => {
            send_direct(
                &mut file,
                error(
                    None,
                    PipeErrorCode::BadFrame,
                    false,
                    "first frame must be Hello",
                ),
            );
            return Err(anyhow!("first pipe frame was not Hello"));
        }
        Err(read_error) => {
            send_direct(
                &mut file,
                error(None, PipeErrorCode::BadFrame, false, read_error.to_string()),
            );
            return Err(read_error.into());
        }
    };
    let mut process_id = 0u32;
    unsafe {
        GetNamedPipeClientProcessId(HANDLE(file.as_raw_handle()), &mut process_id)?;
    }
    if !authorizer(process_id, hello.windows_session_id) {
        send_direct(
            &mut file,
            error(
                None,
                PipeErrorCode::Unauthorized,
                false,
                "process is not a supervised helper in this Windows session",
            ),
        );
        return Err(anyhow!("unauthorized helper process {process_id}"));
    }
    let client_session_id = hello.session.client_session_id;
    store.register_session(&hello.session)?;

    let (sender, receiver) = mpsc::sync_channel(CONTROL_QUEUE);
    hub.attach(client_session_id, connection_id, sender.clone());
    let attachment = HubAttachment {
        hub: hub.clone(),
        client_session_id,
        connection_id,
    };
    let mut writer = file.try_clone()?;
    let writer_thread = std::thread::Builder::new()
        .name(format!("argus-pipe-writer-{connection_id}"))
        .spawn(move || {
            tracing::debug!(connection_id, "capture pipe writer ready");
            while let Ok(message) = receiver.recv() {
                tracing::debug!(connection_id, "writing capture pipe frame");
                if let Err(error) = pipe_protocol::write_message(&mut writer, &message) {
                    tracing::debug!(%error, connection_id, "capture pipe writer closed");
                    break;
                }
                tracing::debug!(connection_id, "capture pipe frame sent");
            }
        })?;
    tracing::debug!(connection_id, "sending capture configuration");
    sender.send(Message::Ready(hub.config()))?;

    loop {
        match pipe_protocol::read_message(&mut file) {
            Ok(Message::Screenshot { metadata, payload }) => {
                if metadata.client_session_id != client_session_id {
                    let _ = sender.try_send(error(
                        Some(metadata.capture_id),
                        PipeErrorCode::Unauthorized,
                        false,
                        "screenshot session does not match Hello",
                    ));
                    break;
                }
                match store.ingest_screenshot(&metadata, &payload) {
                    Ok(status) => {
                        sender.send(Message::ScreenshotAck(ScreenshotAck {
                            capture_id: metadata.capture_id,
                            status,
                        }))?;
                    }
                    Err(store_error) => {
                        let _ = sender.try_send(error(
                            Some(metadata.capture_id),
                            PipeErrorCode::Internal,
                            true,
                            store_error.to_string(),
                        ));
                        break;
                    }
                }
            }
            Ok(Message::Pong(health)) => hub.record_health(client_session_id, health),
            Ok(Message::Goodbye(goodbye)) => {
                store.end_session(client_session_id, goodbye.ended_at)?;
                break;
            }
            Ok(Message::Error(remote)) => {
                tracing::warn!(
                    code = ?remote.code,
                    retryable = remote.retryable,
                    "helper reported a pipe error"
                );
                break;
            }
            Ok(_) => {
                let _ = sender.try_send(error(
                    None,
                    PipeErrorCode::BadFrame,
                    false,
                    "message is not valid from a helper in this state",
                ));
                break;
            }
            Err(read_error) => {
                if !matches!(read_error, pipe_protocol::PipeError::Io(_)) {
                    let _ = sender.try_send(error(
                        None,
                        PipeErrorCode::BadFrame,
                        false,
                        read_error.to_string(),
                    ));
                }
                break;
            }
        }
    }
    drop(attachment);
    drop(sender);
    let _ = writer_thread.join();
    Ok(())
}

struct HubAttachment {
    hub: PipeHub,
    client_session_id: Uuid,
    connection_id: u64,
}

impl Drop for HubAttachment {
    fn drop(&mut self) {
        self.hub.detach(self.client_session_id, self.connection_id);
    }
}

fn send_direct(file: &mut PipeStream, message: Message) {
    let _ = pipe_protocol::write_message(file, &message);
}

fn error(
    capture_id: Option<Uuid>,
    code: PipeErrorCode,
    retryable: bool,
    message: impl Into<String>,
) -> Message {
    let message = message.into();
    Message::Error(ErrorMessage {
        capture_id,
        code,
        retryable,
        message: message
            .chars()
            .take(pipe_protocol::MAX_ERROR_CHARS)
            .collect(),
    })
}

fn create_pipe() -> windows::core::Result<HANDLE> {
    let name = wide(&paths::pipe_name());
    let mut descriptor = PSECURITY_DESCRIPTOR::default();
    unsafe {
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            PCWSTR(name_for_sddl().as_ptr()),
            SDDL_REVISION_1,
            &mut descriptor,
            None,
        )?;
    }
    let descriptor = SecurityDescriptor(descriptor);
    let attributes = SECURITY_ATTRIBUTES {
        nLength: std::mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: descriptor.0 .0,
        bInheritHandle: false.into(),
    };
    let handle = unsafe {
        CreateNamedPipeW(
            PCWSTR(name.as_ptr()),
            PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
            PIPE_UNLIMITED_INSTANCES,
            PIPE_BUFFER_BYTES,
            PIPE_BUFFER_BYTES,
            0,
            Some(&attributes),
        )
    };
    if handle == INVALID_HANDLE_VALUE {
        Err(windows::core::Error::from_win32())
    } else {
        Ok(handle)
    }
}

fn name_for_sddl() -> Vec<u16> {
    wide(PIPE_SDDL)
}

struct SecurityDescriptor(PSECURITY_DESCRIPTOR);

impl Drop for SecurityDescriptor {
    fn drop(&mut self) {
        if !self.0 .0.is_null() {
            unsafe {
                let _ = windows::Win32::Foundation::LocalFree(HLOCAL(self.0 .0));
            }
        }
    }
}

fn connect_client(handle: HANDLE) -> windows::core::Result<()> {
    match pipe_io::connect_named_pipe(handle) {
        Err(error) if error.code() == ERROR_PIPE_CONNECTED.to_hresult() => Ok(()),
        result => result,
    }
}

fn connect_for_shutdown() -> windows::core::Result<()> {
    let name = wide(&paths::pipe_name());
    let handle = unsafe {
        CreateFileW(
            PCWSTR(name.as_ptr()),
            GENERIC_READ.0 | GENERIC_WRITE.0,
            FILE_SHARE_MODE(0),
            None,
            OPEN_EXISTING,
            FILE_FLAGS_AND_ATTRIBUTES(0),
            HANDLE::default(),
        )?
    };
    unsafe { CloseHandle(handle) }
}

fn cancel_active(active: &Mutex<HashMap<u64, usize>>) {
    for handle in lock(active).values() {
        unsafe {
            let _ = CancelIoEx(HANDLE(*handle as *mut std::ffi::c_void), None);
        }
    }
}

pub fn wide(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(std::iter::once(0)).collect()
}
