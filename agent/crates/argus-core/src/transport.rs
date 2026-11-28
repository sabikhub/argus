//! Network seam. The client builds a fully-formed request (URL, headers, body)
//! and hands it to an `HttpTransport`; unit tests use a fake transport so no real
//! network is touched. `ReqwestTransport` is the production implementation. WS
//! frames go through `MessageSink`; `websocket::WebSocketSink` is the real client.

use crate::error::CoreError;
use crate::protocol::AgentMessage;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpRequest {
    pub method: String,
    pub url: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpResponse {
    pub status: u16,
    pub body: Vec<u8>,
}

pub trait HttpTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError>;
}

/// Outbound WebSocket frames (heartbeat, graceful_shutdown). The sink owns
/// connection management and delivery; callers only serialize and hand off.
pub trait MessageSink {
    fn send_message(&self, msg: &AgentMessage) -> Result<(), CoreError>;
}

/// Production HTTP transport (blocking reqwest + rustls; no tokio needed in core).
pub struct ReqwestTransport {
    client: reqwest::blocking::Client,
}

impl ReqwestTransport {
    pub fn new() -> Result<Self, CoreError> {
        let client = reqwest::blocking::Client::builder()
            .build()
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        Ok(ReqwestTransport { client })
    }
}

impl HttpTransport for ReqwestTransport {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
        let method = reqwest::Method::from_bytes(req.method.as_bytes())
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        let mut builder = self.client.request(method, &req.url).body(req.body.clone());
        for (k, v) in &req.headers {
            builder = builder.header(k, v);
        }
        let resp = builder
            .send()
            .map_err(|e| CoreError::Transport(e.to_string()))?;
        let status = resp.status().as_u16();
        let body = resp
            .bytes()
            .map_err(|e| CoreError::Transport(e.to_string()))?
            .to_vec();
        Ok(HttpResponse { status, body })
    }
}

#[cfg(test)]
pub mod testing {
    //! Shared fakes for client tests.
    use std::cell::RefCell;
    use std::collections::VecDeque;

    use super::*;

    /// Returns scripted responses in order and records every request it saw.
    pub struct FakeTransport {
        pub responses: RefCell<VecDeque<Result<HttpResponse, CoreError>>>,
        pub seen: RefCell<Vec<HttpRequest>>,
    }

    impl FakeTransport {
        pub fn new(responses: Vec<Result<HttpResponse, CoreError>>) -> Self {
            FakeTransport {
                responses: RefCell::new(responses.into()),
                seen: RefCell::new(Vec::new()),
            }
        }

        pub fn ok(status: u16, body: &str) -> Result<HttpResponse, CoreError> {
            Ok(HttpResponse {
                status,
                body: body.as_bytes().to_vec(),
            })
        }
    }

    impl HttpTransport for FakeTransport {
        fn send(&self, req: &HttpRequest) -> Result<HttpResponse, CoreError> {
            self.seen.borrow_mut().push(req.clone());
            self.responses
                .borrow_mut()
                .pop_front()
                .expect("FakeTransport ran out of scripted responses")
        }
    }

    /// Records every message handed to it.
    #[derive(Default)]
    pub struct FakeSink {
        pub sent: RefCell<Vec<AgentMessage>>,
    }

    impl MessageSink for FakeSink {
        fn send_message(&self, msg: &AgentMessage) -> Result<(), CoreError> {
            self.sent.borrow_mut().push(msg.clone());
            Ok(())
        }
    }

    #[test]
    fn fake_transport_returns_scripted_then_records() {
        let t = FakeTransport::new(vec![FakeTransport::ok(200, "hi")]);
        let req = HttpRequest {
            method: "GET".into(),
            url: "http://x/".into(),
            headers: vec![],
            body: vec![],
        };
        let resp = t.send(&req).unwrap();
        assert_eq!(resp.status, 200);
        assert_eq!(t.seen.borrow().len(), 1);
    }
}
