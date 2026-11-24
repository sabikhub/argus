//! Agent protocol crypto. MUST match `server/devices/crypto.py` byte-for-byte.
//!
//!   device_key = hex(HMAC-SHA256(ARGUS_DEVICE_KEY_SECRET, device_id))
//!   signature  = hex(HMAC-SHA256(device_key, METHOD "\n" PATH "\n" TIMESTAMP "\n" hex(SHA256(body))))
//!
//! The HMAC key for `sign` is the ASCII bytes of the hex `device_key` STRING
//! (the Python server does `key.encode()`), never the raw 32 key bytes.
//! PATH is the URL path with no query string; TIMESTAMP is unix seconds as a
//! decimal string. The agent receives `device_key` from the enroll response and
//! never holds `ARGUS_DEVICE_KEY_SECRET`; `derive_device_key` is kept only to
//! prove parity with the server.

use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;

/// hex(SHA256(bytes)).
pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

/// Server-side key derivation, kept for parity tests. The agent itself never
/// calls this at runtime — it uses the `device_key` returned by enroll.
pub fn derive_device_key(secret: &str, device_id: &str) -> String {
    let mut mac =
        HmacSha256::new_from_slice(secret.as_bytes()).expect("HMAC accepts keys of any length");
    mac.update(device_id.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

/// hex(HMAC-SHA256(device_key_hex_ascii, "METHOD\nPATH\nTIMESTAMP\nhex(SHA256(body))")).
pub fn sign(device_key: &str, method: &str, path: &str, timestamp: &str, body: &[u8]) -> String {
    let message = format!(
        "{}\n{}\n{}\n{}",
        method.to_uppercase(),
        path,
        timestamp,
        sha256_hex(body)
    );
    let mut mac =
        HmacSha256::new_from_slice(device_key.as_bytes()).expect("HMAC accepts keys of any length");
    mac.update(message.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;

    const SECRET: &str = "argus-dev-secret";
    const DEVICE_ID: &str = "b3f1c2a4-0000-4000-8000-000000000001";
    const DEVICE_KEY: &str = "2008ec3f1afdc23dc62bddb70d32000a814686ebcf9aa43aaad66abb4841ec06";

    #[test]
    fn sha256_hex_matches_known_vector() {
        assert_eq!(
            sha256_hex(b"hello"),
            "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
        );
    }

    #[test]
    fn derive_device_key_matches_server() {
        assert_eq!(derive_device_key(SECRET, DEVICE_ID), DEVICE_KEY);
    }

    #[test]
    fn sign_post_events_matches_server() {
        let body =
            br#"{"session":{"client_session_id":"11111111-2222-4333-8444-555555555555"},"events":[]}"#;
        let sig = sign(DEVICE_KEY, "POST", "/api/agent/events", "1764000000", body);
        assert_eq!(
            sig,
            "1221fa1ecd6fbdfa6703bb99a180be3e8f84ffb11da95634e18f70ea2cff1169"
        );
    }

    #[test]
    fn sign_get_config_empty_body_matches_server() {
        let sig = sign(DEVICE_KEY, "GET", "/api/agent/config", "1764000000", b"");
        assert_eq!(
            sig,
            "f1361f67c59be397cb7e687bc55eb4f304b706eaa4949fedfecb20fd451172ef"
        );
    }

    #[test]
    fn method_is_upcased_like_the_server() {
        let a = sign(DEVICE_KEY, "post", "/api/agent/events", "1764000000", b"x");
        let b = sign(DEVICE_KEY, "POST", "/api/agent/events", "1764000000", b"x");
        assert_eq!(a, b);
    }
}
