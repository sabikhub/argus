//! Time and retry primitives. Real time and sleeping are behind traits so the
//! client's retry logic is tested deterministically with a fake clock and a fake
//! sleeper (no wall-clock delays in tests).

use std::sync::atomic::{AtomicU64, Ordering};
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

/// A source of full-jitter: returns a value in `[0, max_ms]` inclusive. Injected
/// so retry timing is deterministic in tests. Production uses `SystemJitter`.
pub trait Jitter: Send + Sync {
    fn jitter(&self, max_ms: u64) -> u64;
}

/// Production jitter: a seeded xorshift64* (no extra crate dependency), seeded
/// once from the OS clock. Good enough to decorrelate retries across agents.
#[derive(Debug)]
pub struct SystemJitter {
    state: AtomicU64,
}

impl SystemJitter {
    pub fn new() -> Self {
        let seed = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos() as u64)
            .unwrap_or(0x9E37_79B9_7F4A_7C15)
            | 1; // xorshift state must be non-zero
        SystemJitter {
            state: AtomicU64::new(seed),
        }
    }

    fn next_u64(&self) -> u64 {
        let mut x = self.state.load(Ordering::Relaxed);
        loop {
            let mut n = x;
            n ^= n << 13;
            n ^= n >> 7;
            n ^= n << 17;
            match self
                .state
                .compare_exchange_weak(x, n, Ordering::Relaxed, Ordering::Relaxed)
            {
                Ok(_) => return n.wrapping_mul(0x2545_F491_4F6C_DD1D),
                Err(cur) => x = cur,
            }
        }
    }
}

impl Default for SystemJitter {
    fn default() -> Self {
        Self::new()
    }
}

impl Jitter for SystemJitter {
    fn jitter(&self, max_ms: u64) -> u64 {
        if max_ms == 0 {
            0
        } else {
            self.next_u64() % (max_ms + 1)
        }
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

    /// The next (un-jittered) delay: the capped exponential base.
    pub fn next_delay(&mut self) -> Duration {
        self.current_ms = if self.current_ms == 0 {
            self.min_ms
        } else {
            (self.current_ms * 2).min(self.max_ms)
        };
        Duration::from_millis(self.current_ms)
    }

    /// The next delay with full jitter applied: a random value in
    /// `[0, capped_base]`, which avoids a thundering herd of agents retrying in
    /// lockstep. The exponential base is advanced (and 5-min cap honored) exactly
    /// as `next_delay`, then `jitter` picks a point in `[0, base]`.
    pub fn next_delay_jittered(&mut self, jitter: &dyn Jitter) -> Duration {
        let base_ms = self.next_delay().as_millis() as u64;
        Duration::from_millis(jitter.jitter(base_ms))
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

    /// A deterministic jitter source for tests: always asks for `want` ms,
    /// clamped by the caller to the capped base.
    struct FixedJitter(u64);
    impl Jitter for FixedJitter {
        fn jitter(&self, max_ms: u64) -> u64 {
            self.0.min(max_ms)
        }
    }

    #[test]
    fn full_jitter_is_bounded_by_the_capped_base_delay() {
        let mut b = Backoff::new();
        // Full jitter never exceeds the exponential base (here 1 s).
        assert_eq!(b.next_delay_jittered(&FixedJitter(u64::MAX)).as_secs(), 1);
        // Zero jitter means retry immediately-ish (0 ms).
        assert_eq!(b.next_delay_jittered(&FixedJitter(0)).as_millis(), 0);
    }

    #[test]
    fn jitter_keeps_the_five_minute_cap() {
        let mut b = Backoff::new();
        for _ in 0..20 {
            b.next_delay(); // climb to the cap
        }
        // Even a maximal jitter request is clamped to the 300 s cap.
        assert_eq!(b.next_delay_jittered(&FixedJitter(u64::MAX)).as_secs(), 300);
    }

    #[test]
    fn system_jitter_stays_within_bounds() {
        let j = SystemJitter::new();
        for _ in 0..1000 {
            assert!(j.jitter(1000) <= 1000);
        }
        assert_eq!(j.jitter(0), 0);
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
