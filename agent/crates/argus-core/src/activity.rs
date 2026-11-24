//! Pure activity aggregation. The real Windows window/idle source is Plan 6; here
//! we define the `WindowSource` trait and the tracker, tested with a fake source.

use chrono::{DateTime, Duration, Utc};
use uuid::Uuid;

use crate::protocol::{clip_chars, ActivityEvent, MAX_APP_CHARS, MAX_TITLE_CHARS, MAX_URL_CHARS};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WindowInfo {
    pub app: String,
    pub title: String,
    pub url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Observation {
    pub at: DateTime<Utc>,
    pub window: WindowInfo,
    pub idle: bool,
}

/// A completed stretch of activity. `event_id` is assigned later (at enqueue).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ActivitySpan {
    pub start: DateTime<Utc>,
    pub end: DateTime<Utc>,
    pub app: String,
    pub title: String,
    pub url: String,
    pub idle: bool,
}

impl ActivitySpan {
    pub fn into_event(self, event_id: Uuid) -> ActivityEvent {
        ActivityEvent {
            event_id,
            start: self.start,
            end: self.end,
            app: self.app,
            title: self.title,
            url: self.url,
            idle: self.idle,
        }
    }

    /// Assign a fresh UUIDv7 and convert. (Convenience for the uploader.)
    pub fn into_event_v7(self) -> ActivityEvent {
        self.into_event(Uuid::now_v7())
    }
}

/// The source of foreground-window/idle observations. Windows impl is Plan 6.
pub trait WindowSource {
    fn poll(&mut self) -> Option<Observation>;
}

pub struct ActivityTracker {
    max_span: Duration,
    current: Option<ActivitySpan>,
}

impl ActivityTracker {
    pub fn new(max_span_secs: i64) -> Self {
        ActivityTracker {
            max_span: Duration::seconds(max_span_secs),
            current: None,
        }
    }

    fn key_differs(span: &ActivitySpan, obs: &Observation) -> bool {
        span.app != obs.window.app
            || span.title != obs.window.title
            || span.url != obs.window.url
            || span.idle != obs.idle
    }

    fn start_span(obs: &Observation) -> ActivitySpan {
        // Clip user text to the server field maxima at construction, so a single
        // over-long title/app/url can never 400 (and then poison) the queue.
        ActivitySpan {
            start: obs.at,
            end: obs.at,
            app: clip_chars(&obs.window.app, MAX_APP_CHARS),
            title: clip_chars(&obs.window.title, MAX_TITLE_CHARS),
            url: clip_chars(&obs.window.url, MAX_URL_CHARS),
            idle: obs.idle,
        }
    }

    /// Feed one observation. Returns any spans completed by this observation
    /// (0, 1, or more if a long same-window stretch had to be split at 900 s).
    pub fn observe(&mut self, obs: Observation) -> Vec<ActivitySpan> {
        match self.current.take() {
            None => {
                self.current = Some(Self::start_span(&obs));
                Vec::new()
            }
            Some(mut span) if Self::key_differs(&span, &obs) => {
                // Window changed: close the old span at the moment of change.
                // A non-monotonic clock can report an `at` before the span start;
                // clamp so we never emit a span with end < start.
                span.end = obs.at.max(span.start);
                let end = span.end;
                let out = Self::split(span, self.max_span);
                // Don't let a backward clock push the next span before the one
                // we just closed: clamp the new span's start to that end.
                let mut next = Self::start_span(&obs);
                next.start = next.start.max(end);
                next.end = next.start;
                self.current = Some(next);
                out
            }
            Some(mut span) => {
                // Same window: extend, emitting full 900 s chunks, keeping the tail open.
                // Clamp a backward `at` to the span start (no negative-length span).
                span.end = obs.at.max(span.start);
                let mut completed = Vec::new();
                while span.end - span.start > self.max_span {
                    let cut = span.start + self.max_span;
                    let mut chunk = span.clone();
                    chunk.end = cut;
                    completed.push(chunk);
                    span.start = cut;
                }
                self.current = Some(span);
                completed
            }
        }
    }

    /// Emit the in-progress span (e.g. at a batch flush), splitting if needed.
    pub fn flush(&mut self) -> Vec<ActivitySpan> {
        match self.current.take() {
            Some(span) => Self::split(span, self.max_span),
            None => Vec::new(),
        }
    }

    /// Split a completed span into pieces no longer than `max`.
    fn split(span: ActivitySpan, max: Duration) -> Vec<ActivitySpan> {
        let mut out = Vec::new();
        let mut span = span;
        while span.end - span.start > max {
            let cut = span.start + max;
            let mut chunk = span.clone();
            chunk.end = cut;
            out.push(chunk);
            span.start = cut;
        }
        out.push(span);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dt(secs: i64) -> DateTime<Utc> {
        use chrono::TimeZone;
        Utc.timestamp_opt(1_764_000_000 + secs, 0).unwrap()
    }

    fn obs(secs: i64, app: &str, idle: bool) -> Observation {
        Observation {
            at: dt(secs),
            window: WindowInfo {
                app: app.into(),
                title: String::new(),
                url: String::new(),
            },
            idle,
        }
    }

    /// A fake source that replays a scripted list of observations.
    struct FakeSource {
        items: std::collections::VecDeque<Observation>,
    }
    impl FakeSource {
        fn new(items: Vec<Observation>) -> Self {
            FakeSource {
                items: items.into(),
            }
        }
    }
    impl WindowSource for FakeSource {
        fn poll(&mut self) -> Option<Observation> {
            self.items.pop_front()
        }
    }

    #[test]
    fn same_window_folds_into_one_span_on_flush() {
        let mut t = ActivityTracker::new(900);
        let mut src = FakeSource::new(vec![
            obs(0, "a.exe", false),
            obs(10, "a.exe", false),
            obs(20, "a.exe", false),
        ]);
        let mut completed = Vec::new();
        while let Some(o) = src.poll() {
            completed.extend(t.observe(o));
        }
        assert!(
            completed.is_empty(),
            "no change, nothing completed mid-stream"
        );
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].start, dt(0));
        assert_eq!(flushed[0].end, dt(20));
        assert_eq!(flushed[0].app, "a.exe");
    }

    #[test]
    fn window_change_closes_previous_span_at_change_moment() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        let completed = t.observe(obs(30, "b.exe", false));
        assert_eq!(completed.len(), 1);
        assert_eq!(completed[0].app, "a.exe");
        assert_eq!(completed[0].start, dt(0));
        assert_eq!(completed[0].end, dt(30));
        // The new window's span is in progress.
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].app, "b.exe");
        assert_eq!(flushed[0].start, dt(30));
    }

    #[test]
    fn idle_transition_starts_a_new_span() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        let completed = t.observe(obs(200, "a.exe", true)); // same app, now idle
        assert_eq!(completed.len(), 1);
        assert!(!completed[0].idle);
        let flushed = t.flush();
        assert!(flushed[0].idle);
    }

    #[test]
    fn long_same_window_is_split_at_900_seconds() {
        let mut t = ActivityTracker::new(900);
        assert!(t.observe(obs(0, "a.exe", false)).is_empty());
        // Jump 950 s later, same window: one full 900 s chunk completes, 50 s stays open.
        let completed = t.observe(obs(950, "a.exe", false));
        assert_eq!(completed.len(), 1);
        assert_eq!(completed[0].start, dt(0));
        assert_eq!(completed[0].end, dt(900));
        assert_eq!((completed[0].end - completed[0].start).num_seconds(), 900);
        let flushed = t.flush();
        assert_eq!(flushed.len(), 1);
        assert_eq!(flushed[0].start, dt(900));
        assert_eq!(flushed[0].end, dt(950));
    }

    #[test]
    fn no_span_ever_exceeds_the_limit() {
        let mut t = ActivityTracker::new(900);
        t.observe(obs(0, "a.exe", false));
        let mut all = t.observe(obs(2500, "a.exe", false)); // 2500 s same window
        all.extend(t.flush());
        assert!(all.iter().all(|s| (s.end - s.start).num_seconds() <= 900));
        // 2500 = 900 + 900 + 700.
        assert_eq!(all.len(), 3);
    }

    #[test]
    fn backward_clock_never_emits_end_before_start() {
        // A non-monotonic (backward-stepping) clock must never produce a span
        // with end < start: the server rejects end < start and 400s the whole batch.
        let mut t = ActivityTracker::new(900);
        let mut all = Vec::new();
        all.extend(t.observe(obs(100, "a.exe", false)));
        all.extend(t.observe(obs(50, "b.exe", false))); // window change, time went back
        all.extend(t.observe(obs(10, "b.exe", false))); // same window, further back
        all.extend(t.observe(obs(5, "c.exe", false))); // another change, still back
        all.extend(t.flush());
        assert!(!all.is_empty(), "spans should have been emitted");
        for s in &all {
            assert!(s.end >= s.start, "emitted span has end < start: {s:?}");
            assert!(
                (s.end - s.start).num_seconds() >= 0,
                "negative-length span: {s:?}"
            );
        }
    }

    #[test]
    fn over_long_window_fields_are_clipped_to_server_maxima() {
        let mut t = ActivityTracker::new(900);
        let obs = Observation {
            at: dt(0),
            window: WindowInfo {
                app: "a".repeat(400),
                title: "t".repeat(5000),
                url: "u".repeat(5000),
            },
            idle: false,
        };
        t.observe(obs);
        let span = t.flush().pop().unwrap();
        assert_eq!(span.app.chars().count(), MAX_APP_CHARS);
        assert_eq!(span.title.chars().count(), MAX_TITLE_CHARS);
        assert_eq!(span.url.chars().count(), MAX_URL_CHARS);
    }

    #[test]
    fn span_converts_to_event_with_assigned_id() {
        let mut t = ActivityTracker::new(900);
        t.observe(obs(0, "chrome.exe", false));
        let span = t.flush().pop().unwrap();
        let id = Uuid::from_u128(7);
        let ev = span.into_event(id);
        assert_eq!(ev.event_id, id);
        assert_eq!(ev.app, "chrome.exe");
    }
}
