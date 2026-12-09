use std::path::PathBuf;
use std::time::{Duration, Instant};

use anyhow::Context;
// `bail!` is only reached from the `not(windows)` stubs below; importing it
// unconditionally leaves an unused import on Windows (and clippy -D warnings
// would fail the build there).
#[cfg(not(windows))]
use anyhow::bail;
use argus_core::client::Client;
use argus_core::clock::SystemClock;
use argus_core::protocol::EnrollRequest;
use argus_core::queue::DEFAULT_CAP_BYTES;
use argus_svc::control::StopSignal;
use argus_svc::http::{ServiceSleeper, ServiceTransport};
use argus_svc::{config_store, identity, paths};

const CONFIG_REFRESH_INTERVAL: Duration = Duration::from_secs(15 * 60);

/// Root that holds the install folder.
///
/// `ARGUS_PROGRAMDATA` overrides the platform default on every OS. It exists so a
/// test run (or an org that relocates ProgramData) can point the agent somewhere
/// else. On Windows the default comes from `SHGetKnownFolderPath`; honouring the
/// override there too means tests never write into the real `C:\ProgramData`.
fn program_data() -> anyhow::Result<PathBuf> {
    if let Some(path) = std::env::var_os("ARGUS_PROGRAMDATA") {
        return Ok(PathBuf::from(path));
    }
    default_program_data()
}

#[cfg(windows)]
fn default_program_data() -> anyhow::Result<PathBuf> {
    use std::os::windows::ffi::OsStringExt;

    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::System::Com::CoTaskMemFree;
    use windows::Win32::UI::Shell::{
        FOLDERID_ProgramData, SHGetKnownFolderPath, KNOWN_FOLDER_FLAG,
    };

    unsafe {
        let raw = SHGetKnownFolderPath(
            &FOLDERID_ProgramData,
            KNOWN_FOLDER_FLAG(0),
            HANDLE::default(),
        )?;
        let length = (0..).take_while(|i| *raw.0.add(*i) != 0).count();
        let path = std::ffi::OsString::from_wide(std::slice::from_raw_parts(raw.0, length));
        CoTaskMemFree(Some(raw.0.cast()));
        Ok(PathBuf::from(path))
    }
}

#[cfg(not(windows))]
fn default_program_data() -> anyhow::Result<PathBuf> {
    Ok(PathBuf::from("/tmp/argus-programdata"))
}

#[cfg(windows)]
fn hostname() -> String {
    use windows::core::PWSTR;
    use windows::Win32::System::WindowsProgramming::GetComputerNameW;

    let mut buffer = [0u16; 256];
    let mut length = buffer.len() as u32;
    unsafe {
        if GetComputerNameW(PWSTR(buffer.as_mut_ptr()), &mut length).is_ok() {
            return String::from_utf16_lossy(&buffer[..length as usize]);
        }
    }
    "unknown".into()
}

#[cfg(not(windows))]
fn hostname() -> String {
    std::env::var("HOSTNAME").unwrap_or_else(|_| "unknown".into())
}

#[cfg(windows)]
fn os_version() -> String {
    use windows::Win32::System::SystemInformation::{GetVersionExW, OSVERSIONINFOW};

    let mut version = OSVERSIONINFOW {
        dwOSVersionInfoSize: std::mem::size_of::<OSVERSIONINFOW>() as u32,
        ..Default::default()
    };
    unsafe {
        if GetVersionExW(&mut version).is_ok() {
            return format!(
                "Windows {}.{}.{}",
                version.dwMajorVersion, version.dwMinorVersion, version.dwBuildNumber
            );
        }
    }
    "Windows unknown".into()
}

#[cfg(not(windows))]
fn os_version() -> String {
    format!("{} {}", std::env::consts::OS, std::env::consts::ARCH)
}

fn enrollment_token() -> Option<String> {
    std::env::var("ARGUS_ENROLLMENT_TOKEN")
        .ok()
        .or_else(|| option_env!("ARGUS_ENROLLMENT_TOKEN").map(str::to_owned))
}

fn run_loop(stop: StopSignal) -> anyhow::Result<()> {
    let program_data = program_data()?;
    let install_dir = paths::install_dir(&program_data);
    std::fs::create_dir_all(&install_dir)?;
    std::fs::create_dir_all(paths::log_dir(&program_data))?;

    let identity_path = paths::identity_path(&program_data);
    let config_path = paths::config_path(&program_data);
    let config = config_store::load_or_default(&config_path)?;
    let existing = identity::load(&identity_path)?;
    let needs_enrollment = existing.is_none();

    let base_url = std::env::var("ARGUS_BASE_URL")
        .unwrap_or_else(|_| "https://argus.nexityservices.com".into());
    let transport = ServiceTransport::new(stop.clone())?;
    let mut client = Client::new(
        transport,
        SystemClock,
        ServiceSleeper::new(stop.clone()),
        base_url.clone(),
    );
    if let Some(existing) = existing {
        client.set_identity(existing);
    }
    let capture = argus_svc::capture_store::CaptureStore::open(
        &install_dir.join("queue"),
        DEFAULT_CAP_BYTES,
    )?;
    let mut runner = argus_svc::runner::Runner::new(client, capture, config, config_path.clone());

    if needs_enrollment {
        let request = EnrollRequest {
            token: enrollment_token()
                .context("ARGUS_ENROLLMENT_TOKEN is required for a device without an identity")?,
            hostname: hostname(),
            os_version: os_version(),
            agent_version: env!("CARGO_PKG_VERSION").into(),
        };
        // Log before propagating: on a headless service this is the only record
        // that enrollment failed and why.
        if let Err(error) = runner.ensure_enrolled(&request, &identity_path) {
            tracing::error!(%error, "enrollment failed; the agent will retry on next start");
            return Err(error.into());
        }
        config_store::save(&config_path, runner.config())?;
    }
    #[cfg(windows)]
    let (mut helpers, mut pipe_server, pipe_hub) = {
        use argus_core::protocol::AgentCommand;
        use argus_core::websocket::{handle_command, CommandOutcome};
        use argus_svc::pipe_protocol::{CaptureRequest, RequestTrigger};
        use argus_svc::windows::pipe::PipeServer;
        use argus_svc::windows::sessions::SessionSupervisor;

        let helpers = SessionSupervisor::new(&install_dir.join("ses.exe"));
        let pipe = PipeServer::start(
            runner.config(),
            runner.capture_store(),
            stop.clone(),
            std::sync::Arc::new(helpers.authorizer()),
        )?;
        let hub = pipe.hub();
        let command_hub = hub.clone();
        runner.connect_websocket_with_commands(&base_url, move |command| {
            if command == AgentCommand::ScreenshotNow {
                command_hub.request_capture(CaptureRequest {
                    trigger: RequestTrigger::Manual,
                });
                CommandOutcome {
                    command,
                    status: "queued",
                }
            } else {
                handle_command(command)
            }
        })?;
        (helpers, pipe, hub)
    };
    #[cfg(not(windows))]
    runner.connect_websocket(&base_url)?;

    let mut next_refresh = Instant::now() + CONFIG_REFRESH_INTERVAL;
    let mut next_drain = Instant::now();
    let mut next_health = Instant::now();
    while !stop.is_stopped() {
        let now = Instant::now();
        if now >= next_refresh {
            match runner.refresh_config() {
                Ok(()) => {
                    #[cfg(windows)]
                    pipe_hub.update_config(runner.config());
                }
                Err(error) => {
                    tracing::warn!(%error, "config refresh failed; keeping last known-good config");
                }
            }
            next_refresh = Instant::now() + CONFIG_REFRESH_INTERVAL;
        }
        if now >= next_drain {
            match runner.drain() {
                Ok(sent) => tracing::debug!(sent, "event queue drain complete"),
                Err(error) => tracing::warn!(%error, "event queue drain failed"),
            }
            match runner.drain_media() {
                Ok(sent) => tracing::debug!(sent, "media queue drain complete"),
                Err(error) => tracing::warn!(%error, "media queue drain failed"),
            }
            let interval = runner.config().upload.batch_interval_s.max(1);
            next_drain = Instant::now() + Duration::from_secs(u64::from(interval));
        }

        #[cfg(windows)]
        helpers.reconcile();

        if now >= next_health {
            #[cfg(windows)]
            let health = {
                let mut health = serde_json::Map::new();
                health.insert("active_helpers".into(), helpers.active_count().into());
                health.insert("helper_restarts".into(), helpers.restart_count().into());
                pipe_hub.ping();
                let capture = pipe_hub.health();
                health.insert(
                    "connected_capture_pipes".into(),
                    pipe_hub.connected_helpers().into(),
                );
                health.insert("pipe_dropped".into(), capture.pipe_dropped.into());
                health.insert("capture_failures".into(), capture.capture_failures.into());
                health.insert("dxgi_fallbacks".into(), capture.dxgi_fallbacks.into());
                health.insert("privacy_blanked".into(), capture.privacy_blanked.into());
                tracing::info!(
                    helpers = helpers.active_count(),
                    restarts = helpers.restart_count(),
                    "agent health"
                );
                health
            };
            #[cfg(not(windows))]
            let health = {
                tracing::info!("agent console health");
                serde_json::Map::new()
            };
            if let Err(error) = runner.heartbeat(health) {
                tracing::warn!(%error, "heartbeat could not be queued");
            }
            let interval = runner.config().heartbeat_s.max(1);
            next_health = now + Duration::from_secs(u64::from(interval));
        }

        let next_work = next_drain.min(next_refresh).min(next_health);
        let wait = next_work
            .saturating_duration_since(Instant::now())
            .min(Duration::from_secs(1));
        stop.wait(wait);
    }

    #[cfg(windows)]
    {
        pipe_server.shutdown();
        helpers.stop_all();
    }
    if let Err(error) = runner.graceful_shutdown("service stop") {
        tracing::warn!(%error, "graceful shutdown could not be queued");
    }
    Ok(())
}

#[cfg(windows)]
fn install_service() -> anyhow::Result<()> {
    let exe = std::env::current_exe()?;
    argus_svc::windows::service::install(exe.as_os_str())?;
    Ok(())
}

#[cfg(not(windows))]
fn install_service() -> anyhow::Result<()> {
    bail!("service installation is only supported on Windows")
}

#[cfg(windows)]
fn uninstall_service() -> anyhow::Result<()> {
    argus_svc::windows::service::uninstall()?;
    Ok(())
}

#[cfg(not(windows))]
fn uninstall_service() -> anyhow::Result<()> {
    bail!("service removal is only supported on Windows")
}

fn run_console() -> anyhow::Result<()> {
    run_loop(StopSignal::default())
}

#[cfg(windows)]
fn run_as_service() -> anyhow::Result<()> {
    argus_svc::windows::service::run(run_loop)?;
    Ok(())
}

#[cfg(not(windows))]
fn run_as_service() -> anyhow::Result<()> {
    bail!("Windows service dispatch is unavailable; use --console on this platform")
}

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().collect();
    // A service has no console, so logs go to a file under the install dir as well
    // as stdout. Without this a failed start-up leaves no trace at all.
    init_logging();
    if args.iter().any(|a| a == "--install") {
        return install_service();
    }
    if args.iter().any(|a| a == "--uninstall") {
        return uninstall_service();
    }
    if args.iter().any(|a| a == "--console") {
        return run_console();
    }
    run_as_service()
}

/// Install the global logger: stdout, plus `logs/argus.log` when the install dir
/// is resolvable. A logging failure must never stop the agent from working, so it
/// degrades to stdout-only rather than returning an error.
fn init_logging() {
    use tracing_subscriber::layer::SubscriberExt;
    use tracing_subscriber::util::SubscriberInitExt;

    let filter = std::env::var("ARGUS_LOG").unwrap_or_else(|_| "info".into());
    let env_filter = || tracing_subscriber::EnvFilter::new(filter.clone());

    let file = program_data()
        .ok()
        .and_then(|root| {
            let dir = paths::log_dir(&root);
            std::fs::create_dir_all(&dir).ok()?;
            std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join("argus.log"))
                .ok()
        })
        .map(|f| {
            tracing_subscriber::fmt::layer()
                .with_ansi(false)
                .with_writer(std::sync::Mutex::new(f))
        });

    tracing_subscriber::registry()
        .with(env_filter())
        .with(tracing_subscriber::fmt::layer())
        .with(file)
        .init();
}
