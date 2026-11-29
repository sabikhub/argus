//! Keystroke block aggregation.
//!
//! Windows delivers individual key events; the server stores *blocks* of typed
//! text grouped by window. This module owns the grouping rules, which are pure
//! logic so they are tested without any input hook:
//!
//! - A block belongs to one `(app, title, url)` window.
//! - A block is closed when the window changes, when 60 s elapse, when the text
//!   reaches the server's character cap, or when the user goes idle.
//! - While the focused control is a password field, or the window is on the
//!   privacy list, nothing at all is accumulated. The caller passes
//!   `suppressed: true`; this module never guesses.
//!
//! Closing on a *privacy transition* is important: keys typed just before focus
//! moved into a password field must not be flushed into the next block.

use chrono::{DateTime, Duration, Utc};
use uuid::Uuid;

use crate::protocol::{clip_chars, KeystrokeBlock, MAX_KEYSTROKE_TEXT_CHARS};

/// Longest a block stays open without a window change, matching design §4.
pub const BLOCK_MAX_SECONDS: i64 = 60;

/// The window a key went to.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WindowKey {
    pub app: String,
    pub title: String,
    pub url: String,
}

impl WindowKey {
    pub fn new(app: impl Into<String>, title: impl Into<String>, url: impl Into<String>) -> Self {
        WindowKey {
            app: app.into(),
            title: title.into(),
            url: url.into(),
        }
    }
}

struct Open {
    key: WindowKey,
    start: DateTime<Utc>,
    end: DateTime<Utc>,
    text: String,
}

pub struct KeystrokeAggregator {
    open: Option<Open>,
}

impl Default for KeystrokeAggregator {
    fn default() -> Self {
        Self::new()
    }
}

impl KeystrokeAggregator {
    pub fn new() -> Self {
        KeystrokeAggregator { open: None }
    }

    pub fn is_open(&self) -> bool {
        self.open.is_some()
    }

    /// Record one translated character at `at`, for window `key`.
    ///
    /// `suppressed` means the current focus is a password field or the window is
    /// private: the character is dropped and any open block is closed first, so
    /// a secret never joins a block of ordinary text.
    ///
    /// Returns any blocks completed by this call.
    pub fn push(
        &mut self,
        at: DateTime<Utc>,
        key: &WindowKey,
        text: &str,
        suppressed: bool,
    ) -> Vec<KeystrokeBlock> {
        let mut done = Vec::new();

        if suppressed {
            if let Some(open) = self.open.take() {
                done.push(finish(open, at));
            }
            return done;
        }

        // A different window, or a block that reached its time or size limit,
        // closes the current block before the new text is added. The block ends
        // at the moment of change, not at the last character typed, so a pause
        // before switching windows is attributed to the window the user left.
        if let Some(open) = &self.open {
            let changed = &open.key != key;
            let too_long =
                at.signed_duration_since(open.start) >= Duration::seconds(BLOCK_MAX_SECONDS);
            let too_big = open.text.chars().count() >= MAX_KEYSTROKE_TEXT_CHARS;
            if changed || too_long || too_big {
                if let Some(open) = self.open.take() {
                    done.push(finish(open, at));
                }
            }
        }

        match &mut self.open {
            Some(open) => {
                // Clamp a backward clock so a block never ends before it starts.
                open.end = at.max(open.start);
                open.text.push_str(text);
            }
            None => {
                self.open = Some(Open {
                    key: key.clone(),
                    start: at,
                    end: at,
                    text: text.to_string(),
                });
            }
        }
        done
    }

    /// Close the open block with a fresh UUIDv7, if any.
    pub fn flush(&mut self) -> Vec<KeystrokeBlock> {
        let Some(open) = self.open.take() else {
            return Vec::new();
        };
        let end = open.end;
        vec![finish(open, end)]
    }
}

/// Turn an open block into a finished one, ending at `end` but never before the
/// block's own start (a backward clock must not invert the span).
fn finish(open: Open, end: DateTime<Utc>) -> KeystrokeBlock {
    KeystrokeBlock {
        event_id: Uuid::now_v7(),
        start: open.start,
        end: end.max(open.start),
        app: open.key.app,
        title: clip_chars(&open.key.title, crate::protocol::MAX_TITLE_CHARS),
        url: clip_chars(&open.key.url, crate::protocol::MAX_URL_CHARS),
        text: clip_chars(&open.text, MAX_KEYSTROKE_TEXT_CHARS),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    fn dt(secs: i64) -> DateTime<Utc> {
        Utc.timestamp_opt(1_764_000_000 + secs, 0).unwrap()
    }

    fn key(app: &str) -> WindowKey {
        WindowKey::new(app, "Title", "https://example.test")
    }

    #[test]
    fn same_window_accumulates_until_flush() {
        let mut a = KeystrokeAggregator::new();
        assert!(a.push(dt(0), &key("a.exe"), "h", false).is_empty());
        assert!(a.push(dt(1), &key("a.exe"), "i", false).is_empty());
        let blocks = a.flush();
        assert_eq!(blocks.len(), 1);
        assert_eq!(blocks[0].text, "hi");
        assert_eq!(blocks[0].start, dt(0));
        assert_eq!(blocks[0].end, dt(1));
        assert_eq!(blocks[0].app, "a.exe");
    }

    #[test]
    fn window_change_closes_the_previous_block() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(0), &key("a.exe"), "abc", false);
        let done = a.push(dt(5), &key("b.exe"), "x", false);
        assert_eq!(done.len(), 1);
        assert_eq!(done[0].text, "abc");
        assert_eq!(done[0].app, "a.exe");
        assert_eq!(done[0].end, dt(5), "closed at the moment of change");
        assert_eq!(a.flush()[0].text, "x");
    }

    #[test]
    fn title_change_within_same_app_starts_a_new_block() {
        let mut a = KeystrokeAggregator::new();
        a.push(
            dt(0),
            &WindowKey::new("chrome.exe", "Tab 1", ""),
            "a",
            false,
        );
        let done = a.push(
            dt(1),
            &WindowKey::new("chrome.exe", "Tab 2", ""),
            "b",
            false,
        );
        assert_eq!(done.len(), 1);
        assert_eq!(done[0].title, "Tab 1");
    }

    #[test]
    fn block_closes_after_sixty_seconds() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(0), &key("a.exe"), "first", false);
        let done = a.push(dt(60), &key("a.exe"), "second", false);
        assert_eq!(done.len(), 1);
        assert_eq!(done[0].text, "first");
        assert_eq!(a.flush()[0].text, "second");
    }

    #[test]
    fn suppressed_input_is_dropped_and_closes_the_block() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(0), &key("browser.exe"), "user", false);
        let done = a.push(dt(1), &key("browser.exe"), "SECRET", true);
        assert_eq!(done.len(), 1);
        assert_eq!(
            done[0].text, "user",
            "secret characters never enter a block"
        );
        assert!(a.flush().is_empty(), "nothing accumulated while suppressed");
    }

    #[test]
    fn suppressed_input_with_no_open_block_is_a_noop() {
        let mut a = KeystrokeAggregator::new();
        assert!(a.push(dt(0), &key("a.exe"), "x", true).is_empty());
        assert!(!a.is_open());
    }

    #[test]
    fn secret_never_joins_text_typed_after_the_password_field() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(0), &key("browser.exe"), "before", false);
        a.push(dt(1), &key("browser.exe"), "hunter2", true);
        a.push(dt(2), &key("browser.exe"), "after", false);
        let text = a.flush().into_iter().map(|b| b.text).collect::<Vec<_>>();
        assert_eq!(text, vec!["after".to_string()]);
        assert!(!text.join("").contains("hunter2"));
    }

    #[test]
    fn block_is_clipped_to_the_server_cap() {
        let mut a = KeystrokeAggregator::new();
        let big = "x".repeat(MAX_KEYSTROKE_TEXT_CHARS + 100);
        a.push(dt(0), &key("a.exe"), &big, false);
        let block = a.flush().pop().unwrap();
        assert_eq!(block.text.chars().count(), MAX_KEYSTROKE_TEXT_CHARS);
    }

    #[test]
    fn a_full_block_closes_before_more_text_is_added() {
        let mut a = KeystrokeAggregator::new();
        let big = "x".repeat(MAX_KEYSTROKE_TEXT_CHARS);
        a.push(dt(0), &key("a.exe"), &big, false);
        let done = a.push(dt(1), &key("a.exe"), "y", false);
        assert_eq!(done.len(), 1, "cap reached, so the block closes");
        assert_eq!(a.flush()[0].text, "y");
    }

    #[test]
    fn backward_clock_never_produces_end_before_start() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(10), &key("a.exe"), "a", false);
        a.push(dt(5), &key("a.exe"), "b", false);
        let block = a.flush().pop().unwrap();
        assert!(block.end >= block.start);
    }

    #[test]
    fn flush_on_empty_is_empty() {
        let mut a = KeystrokeAggregator::new();
        assert!(a.flush().is_empty());
    }

    #[test]
    fn block_gets_a_uuid_v7_id() {
        let mut a = KeystrokeAggregator::new();
        a.push(dt(0), &key("a.exe"), "a", false);
        let block = a.flush().pop().unwrap();
        assert_eq!(block.event_id.get_version_num(), 7);
    }
}
