#[cfg(windows)]
fn main() -> anyhow::Result<()> {
    let filter = std::env::var("ARGUS_LOG").unwrap_or_else(|_| "info".into());
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::new(filter))
        .with_ansi(false)
        .init();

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
