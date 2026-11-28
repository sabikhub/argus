//! HTTP and retry timing that remain responsive to service shutdown.

use std::time::Duration;

use argus_core::clock::Sleeper;
use argus_core::transport::{HttpRequest, HttpResponse, HttpTransport};
use argus_core::CoreError;

use crate::control::StopSignal;

const REQUEST_TIMEOUT: Duration = Duration::from_secs(4);

pub struct ServiceTransport {
    client: reqwest::blocking::Client,
    stop: StopSignal,
}

impl ServiceTransport {
    pub fn new(stop: StopSignal) -> Result<Self, CoreError> {
        let client = reqwest::blocking::Client::builder()
            .connect_timeout(REQUEST_TIMEOUT)
            .timeout(REQUEST_TIMEOUT)
            .build()
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        Ok(Self { client, stop })
    }
}

impl HttpTransport for ServiceTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
        if self.stop.is_stopped() {
            return Err(CoreError::Other("service is stopping".into()));
        }
        let method = reqwest::Method::from_bytes(req.method.as_bytes())
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        let mut builder = self.client.request(method, &req.url).body(req.body.clone());
        for (key, value) in &req.headers {
            builder = builder.header(key, value);
        }
        let response = builder
            .send()
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        let status = response.status().as_u16();
        let body = response
            .bytes()
            .map_err(|e| CoreError::Transport(e.to_string()))?
            .to_vec();
        Ok(HttpResponse { status, body })
    }
}

pub struct ServiceSleeper {
    stop: StopSignal,
}

impl ServiceSleeper {
    pub fn new(stop: StopSignal) -> Self {
        Self { stop }
    }
}

impl Sleeper for ServiceSleeper {
    fn sleep(&self, duration: Duration) {
        self.stop.wait(duration);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stopped_transport_rejects_request_without_network_io() {
        let stop = StopSignal::default();
        let transport = ServiceTransport::new(stop.clone()).unwrap();
        stop.stop();
        let request = HttpRequest {
            method: "GET".into(),
            url: "http://127.0.0.1:1/".into(),
            headers: Vec::new(),
            body: Vec::new(),
        };
        let error = transport.send(&request).unwrap_err();
        assert!(matches!(error, CoreError::Other(_)));
        assert!(!error.is_retryable());
    }

    #[test]
    fn stopped_sleeper_returns_immediately() {
        let stop = StopSignal::default();
        stop.stop();
        let started = std::time::Instant::now();
        ServiceSleeper::new(stop).sleep(Duration::from_secs(60));
        assert!(started.elapsed() < Duration::from_secs(1));
    }
}
