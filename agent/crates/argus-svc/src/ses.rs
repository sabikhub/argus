#[cfg(windows)]
fn main() -> anyhow::Result<()> {
    let filter = std::env::var("ARGUS_LOG").unwrap_or_else(|_| "info".into());
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::new(filter))
        .with_ansi(false)
        .init();

    let hello = argus_svc::windows::helper::current_hello()?;
    let stop = argus_svc::control::StopSignal::default();
    let client = argus_svc::windows::helper::HelperClient::start(hello, stop.clone())?;
    tracing::info!("Argus session helper started");
    while !stop.is_stopped() {
        match client.next_control(std::time::Duration::from_secs(1)) {
            Some(argus_svc::windows::helper::HelperControl::Config(_)) => {
                // Task 5 installs the schedule and privacy filter from this config.
            }
            Some(argus_svc::windows::helper::HelperControl::Capture(_)) => {
                // Task 5 routes this request through the existing schedule.
            }
            None => {}
        }
    }
    Ok(())
}

#[cfg(not(windows))]
fn main() {
    eprintln!("ses.exe is only supported on Windows");
}
