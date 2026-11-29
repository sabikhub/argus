//! Input counting: keystrokes and mouse events per minute.
//!
//! The Windows hook counts raw events; this module decides how they are bucketed
//! and reported. Counts are aggregate only — no key identities, no coordinates —
//! so they are safe to compute even while keystroke text is suppressed.
//!
//! Buckets are aligned to whole minutes of UTC time so the server can aggregate
//! without knowing when the agent started counting.

use chrono::{DateTime, Duration, Timelike, Utc};

/// One minute's counts.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct MinuteCounts {
    pub keystrokes: u32,
    pub mouse_events: u32,
}

impl MinuteCounts {
    pub fn is_empty(&self) -> bool {
        self.keystrokes == 0 && self.mouse_events == 0
    }
}

/// A completed bucket, stamped at the minute it counts.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InputBucket {
    /// Start of the minute (seconds truncated).
    pub minute: DateTime<Utc>,
    pub counts: MinuteCounts,
}

/// Accumulates input events into minute buckets.
pub struct InputCounter {
    current_minute: Option<DateTime<Utc>>,
    current: MinuteCounts,
}

impl Default for InputCounter {
    fn default() -> Self {
        Self::new()
    }
}

impl InputCounter {
    pub fn new() -> Self {
        InputCounter {
            current_minute: None,
            current: MinuteCounts::default(),
        }
    }

    /// Count one keystroke at `at`. Returns a finished bucket when the minute rolls.
    pub fn key(&mut self, at: DateTime<Utc>) -> Option<InputBucket> {
        let mut done = self.roll(at);
        self.current.keystrokes = self.current.keystrokes.saturating_add(1);
        done.take()
    }

    /// Count one mouse event at `at`.
    pub fn mouse(&mut self, at: DateTime<Utc>) -> Option<InputBucket> {
        let mut done = self.roll(at);
        self.current.mouse_events = self.current.mouse_events.saturating_add(1);
        done.take()
    }

    /// Ensure the current bucket belongs to `at`'s minute, returning the previous
    /// bucket if one was open.
    fn roll(&mut self, at: DateTime<Utc>) -> Option<InputBucket> {
        let minute = truncate_to_minute(at);
        match self.current_minute {
            Some(current) if current == minute => None,
            _ => {
                let previous = self.current_minute.map(|m| InputBucket {
                    minute: m,
                    counts: self.current,
                });
                self.current_minute = Some(minute);
                self.current = MinuteCounts::default();
                // Drop an entirely idle minute rather than reporting zeros forever.
                previous.filter(|b| !b.counts.is_empty())
            }
        }
    }

    /// Close the open bucket, if it recorded anything.
    pub fn flush(&mut self) -> Option<InputBucket> {
        let minute = self.current_minute.take()?;
        let counts = std::mem::take(&mut self.current);
        if counts.is_empty() {
            None
        } else {
            Some(InputBucket { minute, counts })
        }
    }
}

fn truncate_to_minute(at: DateTime<Utc>) -> DateTime<Utc> {
    at.with_second(0)
        .and_then(|t| t.with_nanosecond(0))
        .unwrap_or(at - Duration::seconds(at.second() as i64))
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn t(min: i64, sec: i64) -> DateTime<Utc> {
        Utc.timestamp_opt(1_764_000_000 + min * 60 + sec, 0)
            .unwrap()
    }

    #[test]
    fn counts_events_within_a_minute() {
        let mut c = InputCounter::new();
        c.key(t(0, 1));
        c.key(t(0, 2));
        c.mouse(t(0, 3));
        let b = c.flush().unwrap();
        assert_eq!(
            b.counts,
            MinuteCounts {
                keystrokes: 2,
                mouse_events: 1
            }
        );
        assert_eq!(b.minute, t(0, 0), "stamped at the start of the minute");
    }

    #[test]
    fn rolling_into_a_new_minute_emits_the_previous_bucket() {
        let mut c = InputCounter::new();
        c.key(t(0, 30));
        let done = c.key(t(1, 5)).expect("previous minute closes");
        assert_eq!(done.minute, t(0, 0));
        assert_eq!(done.counts.keystrokes, 1);
        assert_eq!(c.flush().unwrap().counts.keystrokes, 1);
    }

    #[test]
    fn empty_minutes_are_not_reported() {
        let mut c = InputCounter::new();
        c.key(t(0, 10));
        // Five idle minutes pass, then typing resumes.
        let done = c.key(t(5, 10));
        assert_eq!(done.unwrap().minute, t(0, 0), "only the minute with input");
        assert_eq!(c.flush().unwrap().minute, t(5, 0));
    }

    #[test]
    fn flush_with_no_input_is_none() {
        let mut c = InputCounter::new();
        assert!(c.flush().is_none());
    }

    #[test]
    fn flush_twice_does_not_double_report() {
        let mut c = InputCounter::new();
        c.key(t(0, 1));
        assert!(c.flush().is_some());
        assert!(c.flush().is_none());
    }

    #[test]
    fn backward_clock_into_an_earlier_minute_starts_a_new_bucket() {
        let mut c = InputCounter::new();
        c.key(t(5, 10));
        let done = c.key(t(4, 10)).expect("bucket closes on a backward jump");
        assert_eq!(done.minute, t(5, 0));
        assert_eq!(c.flush().unwrap().minute, t(4, 0));
    }

    #[test]
    fn counts_saturate_instead_of_overflowing() {
        let mut c = InputCounter::new();
        c.current = MinuteCounts {
            keystrokes: u32::MAX,
            mouse_events: u32::MAX,
        };
        c.current_minute = Some(t(0, 0));
        c.key(t(0, 1));
        c.mouse(t(0, 1));
        let b = c.flush().unwrap();
        assert_eq!(b.counts.keystrokes, u32::MAX);
        assert_eq!(b.counts.mouse_events, u32::MAX);
    }

    #[test]
    fn bucket_minute_is_always_whole() {
        let mut c = InputCounter::new();
        c.key(t(3, 47));
        let b = c.flush().unwrap();
        assert_eq!(b.minute.timestamp() % 60, 0);
    }
}
