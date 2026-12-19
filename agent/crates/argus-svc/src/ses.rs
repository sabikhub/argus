#[cfg(windows)]
fn init_logging() {
    use tracing_subscriber::layer::SubscriberExt;
    use tracing_subscriber::util::SubscriberInitExt;

    let filter = std::env::var("ARGUS_LOG").unwrap_or_else(|_| "info".into());
    let file = std::env::current_exe().ok().and_then(|path| {
        let directory = path.parent()?.join("logs");
        std::fs::create_dir_all(&directory).ok()?;
        std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(directory.join(format!("ses-{}.log", std::process::id())))
            .ok()
    });
    tracing_subscriber::registry()
        .with(tracing_subscriber::EnvFilter::new(filter))
        .with(tracing_subscriber::fmt::layer().with_ansi(false))
        .with(file.map(|file| {
            tracing_subscriber::fmt::layer()
                .with_ansi(false)
                .with_writer(std::sync::Mutex::new(file))
        }))
        .init();
}

#[cfg(windows)]
fn main() -> anyhow::Result<()> {
    init_logging();

    unsafe {
        windows::Win32::UI::HiDpi::SetProcessDpiAwarenessContext(
            windows::Win32::UI::HiDpi::DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
        )?;
    }
    let _com = argus_svc::windows::context::ComApartment::initialize()?;
    let hello = argus_svc::windows::helper::current_hello()?;
    let client_session_id = hello.session.client_session_id;
    let stop = argus_svc::control::StopSignal::default();
    let client = argus_svc::windows::helper::HelperClient::start(hello, stop.clone())?;
    tracing::info!("Argus session helper started");
    argus_svc::windows::screenshot::run(client, client_session_id, stop)
}

#[cfg(not(windows))]
fn main() {
    eprintln!("ses.exe is only supported on Windows");
}
