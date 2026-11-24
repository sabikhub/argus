//! Time and retry primitives. Real time and sleeping are behind traits so the
//! client's retry logic is tested deterministically with a fake clock and a fake
//! sleeper (no wall-clock delays in tests).

use std::time::Duration;

use chrono::{DateTime, Utc};

pub trait Clock: Send + Sync {
    fn now(&self) -> DateTime<Utc>;
    fn now_unix_secs(&self) -> i64 {
        self.now().timestamp()
    }
    /// The `X-Timestamp` header value: unix seconds as a decimal string.
    fn unix_timestamp_string(&self) -> String {
        self.now_unix_secs().to_string()
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> DateTime<Utc> {
        Utc::now()
    }
}

pub trait Sleeper: Send + Sync {
    fn sleep(&self, dur: Duration);
}

#[derive(Debug, Clone, Copy, Default)]
pub struct ThreadSleeper;

impl Sleeper for ThreadSleeper {
    fn sleep(&self, dur: Duration) {
        std::thread::sleep(dur);
    }
}

/// Exponential backoff: 1 s, doubling, capped at 5 min, per design §8.
#[derive(Debug, Clone, Copy)]
pub struct Backoff {
    current_ms: u64,
    min_ms: u64,
    max_ms: u64,
}

impl Default for Backoff {
    fn default() -> Self {
        Backoff {
            current_ms: 0,
            min_ms: 1_000,
            max_ms: 300_000,
        }
    }
}

impl Backoff {
    pub fn new() -> Self {
        Backoff::default()
    }

    /// The next delay to wait before retrying.
    pub fn next_delay(&mut self) -> Duration {
        self.current_ms = if self.current_ms == 0 {
            self.min_ms
        } else {
            (self.current_ms * 2).min(self.max_ms)
        };
        Duration::from_millis(self.current_ms)
    }

    /// Reset after a success.
    pub fn reset(&mut self) {
        self.current_ms = 0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_starts_at_one_second_and_doubles_to_five_minute_cap() {
        let mut b = Backoff::new();
        let secs: Vec<u64> = (0..10).map(|_| b.next_delay().as_secs()).collect();
        assert_eq!(secs, vec![1, 2, 4, 8, 16, 32, 64, 128, 256, 300]);
        // Stays capped.
        assert_eq!(b.next_delay().as_secs(), 300);
    }

    #[test]
    fn backoff_reset_restarts_at_one_second() {
        let mut b = Backoff::new();
        b.next_delay();
        b.next_delay();
        b.reset();
        assert_eq!(b.next_delay().as_secs(), 1);
    }

    #[test]
    fn system_clock_timestamp_string_is_decimal_seconds() {
        let ts = SystemClock.unix_timestamp_string();
        assert!(ts.chars().all(|c| c.is_ascii_digit()));
        assert!(ts.parse::<i64>().unwrap() > 1_700_000_000);
    }
}
