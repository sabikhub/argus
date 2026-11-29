//! Screenshot scheduling.
//!
//! Decides when the next screenshot is due. Pure logic so the timing rules are
//! tested without a capture engine or a screen.
//!
//! Rules (design §4):
//! - The interval comes from server config (`screenshot_interval_s`, 60–3600).
//! - An alert trigger fires one extra capture immediately, without resetting the
//!   interval clock, so a burst of alerts cannot starve the regular cadence.
//! - Alerts are throttled: at most one extra capture per `alert_cooldown` so a
//!   flapping alert rule cannot fill the disk.
//! - Nothing fires while the user is locked or the session is inactive; the
//!   scheduler is simply not polled then.

use chrono::{DateTime, Duration, Utc};

/// Server-enforced bounds for the interval, matching the capture settings form.
pub const MIN_INTERVAL_SECONDS: i64 = 60;
pub const MAX_INTERVAL_SECONDS: i64 = 3600;

/// Default spacing between alert-triggered captures.
pub const DEFAULT_ALERT_COOLDOWN_SECONDS: i64 = 30;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trigger {
    Interval,
    Alert,
}

impl Trigger {
    /// Wire value accepted by `/api/agent/upload-url`.
    pub fn as_str(self) -> &'static str {
        match self {
            Trigger::Interval => "interval",
            Trigger::Alert => "alert",
        }
    }
}

#[derive(Debug, Clone)]
pub struct ScreenshotSchedule {
    interval: Duration,
    alert_cooldown: Duration,
    next_due: Option<DateTime<Utc>>,
    last_alert: Option<DateTime<Utc>>,
}

impl ScreenshotSchedule {
    /// Build a schedule, clamping the configured interval into the server's
    /// accepted range so a bad config value cannot disable capture entirely or
    /// flood the queue.
    pub fn new(interval_seconds: u32) -> Self {
        Self::with_alert_cooldown(interval_seconds, DEFAULT_ALERT_COOLDOWN_SECONDS as u32)
    }

    pub fn with_alert_cooldown(interval_seconds: u32, alert_cooldown_seconds: u32) -> Self {
        let secs = (interval_seconds as i64).clamp(MIN_INTERVAL_SECONDS, MAX_INTERVAL_SECONDS);
        ScreenshotSchedule {
            interval: Duration::seconds(secs),
            alert_cooldown: Duration::seconds(alert_cooldown_seconds as i64),
            next_due: None,
            last_alert: None,
        }
    }

    pub fn interval(&self) -> Duration {
        self.interval
    }

    /// The first capture happens immediately: returning `None` until a full
    /// interval had elapsed would delay the first screenshot by up to an hour.
    pub fn next_due(&mut self, now: DateTime<Utc>) -> DateTime<Utc> {
        *self.next_due.get_or_insert(now)
    }

    /// Ask for a capture now. Returns the trigger that fired, or `None`.
    ///
    /// `alert` is a hint that an alert wants evidence; it is honoured only when
    /// the cooldown allows it. The interval path always wins so the regular
    /// cadence is never skipped.
    pub fn poll(&mut self, now: DateTime<Utc>, alert: bool) -> Option<Trigger> {
        let due = self.next_due(now);
        if now >= due {
            // Advance from `due`, not from `now`, so a slow capture loop does not
            // drift the cadence forward.
            let mut next = due + self.interval;
            while next <= now {
                next += self.interval;
            }
            self.next_due = Some(next);
            return Some(Trigger::Interval);
        }
        if alert && self.alert_allowed(now) {
            self.last_alert = Some(now);
            return Some(Trigger::Alert);
        }
        None
    }

    fn alert_allowed(&self, now: DateTime<Utc>) -> bool {
        match self.last_alert {
            None => true,
            Some(last) => now.signed_duration_since(last) >= self.alert_cooldown,
        }
    }

    /// Re-base after a config change or a resume from lock.
    pub fn reset(&mut self, now: DateTime<Utc>) {
        self.next_due = Some(now);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn t(secs: i64) -> DateTime<Utc> {
        Utc.timestamp_opt(1_764_000_000 + secs, 0).unwrap()
    }

    #[test]
    fn first_poll_captures_immediately() {
        let mut s = ScreenshotSchedule::new(300);
        assert_eq!(s.poll(t(0), false), Some(Trigger::Interval));
    }

    #[test]
    fn captures_on_the_configured_interval() {
        let mut s = ScreenshotSchedule::new(300);
        assert_eq!(s.poll(t(0), false), Some(Trigger::Interval));
        assert_eq!(s.poll(t(299), false), None);
        assert_eq!(s.poll(t(300), false), Some(Trigger::Interval));
        assert_eq!(s.poll(t(599), false), None);
        assert_eq!(s.poll(t(600), false), Some(Trigger::Interval));
    }

    #[test]
    fn a_long_gap_captures_once_and_does_not_burst() {
        let mut s = ScreenshotSchedule::new(300);
        assert_eq!(s.poll(t(0), false), Some(Trigger::Interval));
        // Machine was suspended for an hour; do not emit 12 catch-up screenshots.
        assert_eq!(s.poll(t(3600), false), Some(Trigger::Interval));
        assert_eq!(s.poll(t(3601), false), None);
        assert_eq!(s.poll(t(3900), false), Some(Trigger::Interval));
    }

    #[test]
    fn alert_captures_do_not_reset_the_interval() {
        let mut s = ScreenshotSchedule::new(300);
        s.poll(t(0), false);
        assert_eq!(s.poll(t(10), true), Some(Trigger::Alert));
        assert_eq!(
            s.poll(t(300), false),
            Some(Trigger::Interval),
            "cadence intact"
        );
    }

    #[test]
    fn alerts_are_throttled_by_the_cooldown() {
        let mut s = ScreenshotSchedule::with_alert_cooldown(300, 30);
        s.poll(t(0), false);
        assert_eq!(s.poll(t(10), true), Some(Trigger::Alert));
        assert_eq!(s.poll(t(20), true), None, "within cooldown");
        assert_eq!(
            s.poll(t(40), true),
            Some(Trigger::Alert),
            "cooldown elapsed"
        );
    }

    #[test]
    fn interval_takes_priority_over_alert() {
        let mut s = ScreenshotSchedule::new(300);
        s.poll(t(0), false);
        // Both are due at the same moment; the interval trigger wins.
        assert_eq!(s.poll(t(300), true), Some(Trigger::Interval));
    }

    #[test]
    fn configured_interval_is_clamped_into_the_server_range() {
        assert_eq!(
            ScreenshotSchedule::new(5).interval(),
            Duration::seconds(MIN_INTERVAL_SECONDS)
        );
        assert_eq!(
            ScreenshotSchedule::new(99_999).interval(),
            Duration::seconds(MAX_INTERVAL_SECONDS)
        );
        assert_eq!(
            ScreenshotSchedule::new(300).interval(),
            Duration::seconds(300)
        );
    }

    #[test]
    fn reset_rebases_to_now() {
        let mut s = ScreenshotSchedule::new(300);
        s.poll(t(0), false);
        assert_eq!(s.poll(t(10), false), None);
        s.reset(t(10));
        assert_eq!(s.poll(t(10), false), Some(Trigger::Interval));
    }

    #[test]
    fn trigger_wire_values_match_the_server() {
        assert_eq!(Trigger::Interval.as_str(), "interval");
        assert_eq!(Trigger::Alert.as_str(), "alert");
    }

    #[test]
    fn slow_loop_does_not_drift_the_cadence() {
        let mut s = ScreenshotSchedule::new(300);
        s.poll(t(0), false);
        // Polled 50 s late; the next capture is still anchored to the 300 s grid.
        assert_eq!(s.poll(t(350), false), Some(Trigger::Interval));
        assert_eq!(s.poll(t(599), false), None);
        assert_eq!(s.poll(t(600), false), Some(Trigger::Interval));
    }
}
