//! Durable on-disk FIFO queue. Events are never dropped; pending media is capped
//! (default 2 GB) and dropped oldest-video-first, then oldest-screenshot, exactly
//! as `docs/.../argus-phase1-design.md` §8 specifies.

use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::error::CoreError;
use crate::protocol::{Event, MediaKind, SessionInfo, UploadTrigger};

pub const DEFAULT_CAP_BYTES: u64 = 2 * 1024 * 1024 * 1024;

/// One queued event carries its session so the uploader can group a batch.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct QueuedEvent {
    pub session: SessionInfo,
    pub event: Event,
}

/// A captured media file awaiting the upload-url -> PUT -> upload-done flow.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct MediaDescriptor {
    pub kind: MediaKind,
    pub client_session_id: Uuid,
    pub start: DateTime<Utc>,
    #[serde(default)]
    pub end: Option<DateTime<Utc>>,
    pub monitor: u8,
    pub size: u64,
    pub sha256: String,
    pub trigger: UploadTrigger,
    /// Local file holding the bytes to upload.
    pub file_path: PathBuf,
}

pub struct Queue {
    events_dir: PathBuf,
    media_dir: PathBuf,
    rejected_dir: PathBuf,
    cap_bytes: u64,
    next_seq: u64,
}

fn seq_name(seq: u64) -> String {
    format!("{seq:020}.json")
}

/// A committed queue record is `<seq>.json`. A `<seq>.tmp` is a half-written
/// record from a crash mid-rename and must never be parsed as a real record
/// (it would deserialize-fail and brick the queue), so both scanners accept
/// only the `.json` extension.
fn is_json_extension(path: &Path) -> bool {
    path.extension().and_then(|e| e.to_str()) == Some("json")
}

/// Parse `<seq>.json` into its sequence number, ignoring any other file.
fn seq_of(path: &Path) -> Option<u64> {
    if !is_json_extension(path) {
        return None;
    }
    path.file_stem()
        .and_then(|s| s.to_str())
        .and_then(|stem| stem.parse::<u64>().ok())
}

/// Delete any stray `*.tmp` left by a crash mid-write, so the cap and scanners
/// never account for half-written records.
fn clean_tmp(dir: &Path) -> Result<(), CoreError> {
    if dir.exists() {
        for entry in std::fs::read_dir(dir)? {
            let path = entry?.path();
            if path.extension().and_then(|e| e.to_str()) == Some("tmp") {
                remove_if_exists(&path)?;
            }
        }
    }
    Ok(())
}

/// Highest sequence used across both dirs, so a single counter orders everything.
fn scan_max_seq(dirs: &[&Path]) -> Result<u64, CoreError> {
    let mut max = 0u64;
    for dir in dirs {
        if !dir.exists() {
            continue;
        }
        for entry in std::fs::read_dir(dir)? {
            if let Some(n) = seq_of(&entry?.path()) {
                max = max.max(n);
            }
        }
    }
    Ok(max)
}

fn read_dir_sorted(dir: &Path) -> Result<Vec<(u64, PathBuf)>, CoreError> {
    let mut out = Vec::new();
    if dir.exists() {
        for entry in std::fs::read_dir(dir)? {
            let path = entry?.path();
            if let Some(n) = seq_of(&path) {
                out.push((n, path));
            }
        }
    }
    out.sort_by_key(|(n, _)| *n);
    Ok(out)
}

impl Queue {
    pub fn open(root: &Path, cap_bytes: u64) -> Result<Self, CoreError> {
        let events_dir = root.join("events");
        let media_dir = root.join("media");
        let rejected_dir = root.join("rejected");
        std::fs::create_dir_all(&events_dir)?;
        std::fs::create_dir_all(&media_dir)?;
        std::fs::create_dir_all(&rejected_dir)?;
        // Drop any half-written `*.tmp` from a crash before scanning.
        clean_tmp(&events_dir)?;
        clean_tmp(&media_dir)?;
        // `rejected/` is a dead-letter holding area, never re-scanned into the
        // live queue, so quarantined records don't affect the seq counter.
        let next_seq = scan_max_seq(&[&events_dir, &media_dir])? + 1;
        Ok(Queue {
            events_dir,
            media_dir,
            rejected_dir,
            cap_bytes,
            next_seq,
        })
    }

    fn take_seq(&mut self) -> u64 {
        let s = self.next_seq;
        self.next_seq += 1;
        s
    }

    fn write_record<T: Serialize>(dir: &Path, seq: u64, value: &T) -> Result<(), CoreError> {
        let path = dir.join(seq_name(seq));
        // Durable write: fsync the record and the directory so a "pushed"
        // record cannot be lost or truncated on power loss.
        crate::durable::write_durable(&path, &serde_json::to_vec(value)?, None)
    }

    /// Events are never dropped.
    pub fn push_event(&mut self, ev: &QueuedEvent) -> Result<(), CoreError> {
        let seq = self.take_seq();
        Self::write_record(&self.events_dir, seq, ev)
    }

    pub fn events(&self) -> Result<Vec<(u64, QueuedEvent)>, CoreError> {
        let mut out = Vec::new();
        for (seq, path) in read_dir_sorted(&self.events_dir)? {
            out.push((seq, serde_json::from_slice(&std::fs::read(&path)?)?));
        }
        Ok(out)
    }

    /// Remove an event after it has been uploaded.
    pub fn ack_event(&self, seq: u64) -> Result<(), CoreError> {
        remove_if_exists(&self.events_dir.join(seq_name(seq)))
    }

    /// Dead-letter seam: move a single server-rejected event out of the main
    /// queue into `rejected/` and return it, so one permanently-rejected event
    /// can be quarantined instead of blocking the FIFO forever. Returns
    /// `Ok(None)` if no event with that seq exists.
    ///
    /// Plan 6's uploader calls this only on a *permanent* 4xx for an events
    /// batch (never on a transient/5xx, which must be retried). This crate
    /// provides the mechanism only; the orchestrator loop that decides when to
    /// call it is Plan 6.
    pub fn quarantine_event(&self, seq: u64) -> Result<Option<QueuedEvent>, CoreError> {
        let src = self.events_dir.join(seq_name(seq));
        let bytes = match std::fs::read(&src) {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(e.into()),
        };
        let rec: QueuedEvent = serde_json::from_slice(&bytes)?;
        std::fs::rename(&src, self.rejected_dir.join(seq_name(seq)))?;
        Ok(Some(rec))
    }

    fn media_entries(&self) -> Result<Vec<(u64, MediaDescriptor)>, CoreError> {
        let mut out = Vec::new();
        for (seq, path) in read_dir_sorted(&self.media_dir)? {
            out.push((seq, serde_json::from_slice(&std::fs::read(&path)?)?));
        }
        Ok(out)
    }

    pub fn media_pending(&self) -> Result<Vec<(u64, MediaDescriptor)>, CoreError> {
        self.media_entries()
    }

    /// Total bytes of pending media (what the cap governs).
    pub fn media_bytes(&self) -> Result<u64, CoreError> {
        Ok(self.media_entries()?.iter().map(|(_, m)| m.size).sum())
    }

    /// Remove a media descriptor and its referenced file after successful upload.
    pub fn ack_media(&self, seq: u64) -> Result<(), CoreError> {
        if let Some(m) = self
            .media_entries()?
            .into_iter()
            .find(|(s, _)| *s == seq)
            .map(|(_, m)| m)
        {
            remove_if_exists(&m.file_path)?;
        }
        remove_if_exists(&self.media_dir.join(seq_name(seq)))
    }

    /// Enqueue a media descriptor, dropping oldest video then oldest screenshot to
    /// stay within the cap. Returns the descriptors that were dropped (their files
    /// already deleted). If the new descriptor alone exceeds the cap even after
    /// dropping everything droppable, it is not stored and is returned as dropped.
    pub fn push_media(
        &mut self,
        desc: &MediaDescriptor,
    ) -> Result<Vec<MediaDescriptor>, CoreError> {
        let mut dropped = Vec::new();
        // Read the pending set and its byte total once, then drive eviction from
        // this in-memory view (sorted by seq ascending = oldest first), instead
        // of re-reading the whole dir on every loop iteration (was O(k·n)).
        let mut entries = self.media_entries()?;
        let mut total: u64 = entries.iter().map(|(_, m)| m.size).sum();

        // Drop videos (oldest first), then screenshots (oldest first), until it fits.
        for pass in [MediaKind::Video, MediaKind::Screenshot] {
            let mut from = 0usize;
            while total + desc.size > self.cap_bytes {
                match entries[from..].iter().position(|(_, m)| m.kind == pass) {
                    Some(offset) => {
                        let idx = from + offset;
                        let (seq, m) = entries.remove(idx);
                        remove_if_exists(&m.file_path)?;
                        remove_if_exists(&self.media_dir.join(seq_name(seq)))?;
                        total -= m.size;
                        dropped.push(m);
                        // Entries before idx are all the other kind; keep scanning from here.
                        from = idx;
                    }
                    None => break,
                }
            }
        }
        if total + desc.size > self.cap_bytes {
            // Still does not fit (single file larger than cap): refuse to store it.
            dropped.push(desc.clone());
            return Ok(dropped);
        }
        let seq = self.take_seq();
        Self::write_record(&self.media_dir, seq, desc)?;
        Ok(dropped)
    }
}

fn remove_if_exists(path: &Path) -> Result<(), CoreError> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{ActivityEvent, Event, SessionInfo};
    use chrono::{DateTime, Utc};
    use std::path::Path;
    use uuid::Uuid;

    fn dt(s: &str) -> DateTime<Utc> {
        s.parse().unwrap()
    }

    fn session() -> SessionInfo {
        SessionInfo {
            client_session_id: Uuid::nil(),
            sid: "S-1".into(),
            username: "alice".into(),
            domain: String::new(),
            started_at: dt("2026-11-24T09:00:00Z"),
            ended_at: None,
        }
    }

    fn activity(id: u128) -> QueuedEvent {
        QueuedEvent {
            session: session(),
            event: Event::Activity(ActivityEvent {
                event_id: Uuid::from_u128(id),
                start: dt("2026-11-24T09:00:00Z"),
                end: dt("2026-11-24T09:00:10Z"),
                app: "a.exe".into(),
                title: String::new(),
                url: String::new(),
                idle: false,
            }),
        }
    }

    /// Create a media descriptor whose backing file exists on disk.
    fn media(dir: &Path, kind: MediaKind, size: u64, tag: &str) -> MediaDescriptor {
        let file_path = dir.join(format!("{tag}.bin"));
        std::fs::write(&file_path, vec![0u8; 1]).unwrap();
        MediaDescriptor {
            kind,
            client_session_id: Uuid::nil(),
            start: dt("2026-11-24T09:00:00Z"),
            end: None,
            monitor: 0,
            size,
            sha256: "0".repeat(64),
            trigger: UploadTrigger::Interval,
            file_path,
        }
    }

    #[test]
    fn stray_tmp_file_does_not_poison_queue_and_is_cleaned() {
        let dir = tempfile::tempdir().unwrap();
        {
            let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
            q.push_event(&activity(1)).unwrap();
        }
        // Simulate a mid-write crash: partial `*.tmp` files left in both dirs.
        // With `file_stem` parsing these would read as seq 2 / seq 3 and then
        // fail to deserialize, bricking the whole queue.
        let events_dir = dir.path().join("events");
        let media_dir = dir.path().join("media");
        let stray_ev = events_dir.join("00000000000000000002.tmp");
        let stray_media = media_dir.join("00000000000000000003.tmp");
        std::fs::write(&stray_ev, b"{partial").unwrap();
        std::fs::write(&stray_media, b"garbage").unwrap();

        let q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        let evs = q.events().unwrap();
        assert_eq!(evs.len(), 1);
        assert_eq!(evs[0].1, activity(1));
        assert_eq!(q.media_pending().unwrap().len(), 0);
        assert_eq!(q.media_bytes().unwrap(), 0);
        // Stray tmp files are cleaned up on open.
        assert!(!stray_ev.exists(), "stray events/*.tmp must be removed");
        assert!(!stray_media.exists(), "stray media/*.tmp must be removed");
    }

    #[test]
    fn pushed_event_is_durable_and_leaves_no_tmp() {
        // The fsync itself (true power-loss survival) isn't unit-testable; we
        // confirm the durable write path commits a complete, readable record
        // and leaves no half-written `*.tmp` behind.
        let dir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        q.push_event(&activity(7)).unwrap();
        let reopened = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        assert_eq!(reopened.events().unwrap()[0].1, activity(7));
        let leftover: Vec<_> = std::fs::read_dir(dir.path().join("events"))
            .unwrap()
            .filter_map(|e| e.ok())
            .filter(|e| e.path().extension().and_then(|x| x.to_str()) == Some("tmp"))
            .collect();
        assert!(leftover.is_empty(), "no *.tmp may remain after a push");
    }

    #[test]
    fn events_are_fifo_and_survive_reopen() {
        let dir = tempfile::tempdir().unwrap();
        {
            let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
            q.push_event(&activity(1)).unwrap();
            q.push_event(&activity(2)).unwrap();
        }
        let q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        let evs = q.events().unwrap();
        assert_eq!(evs.len(), 2);
        assert_eq!(evs[0].1, activity(1));
        assert_eq!(evs[1].1, activity(2));
    }

    #[test]
    fn quarantine_event_moves_it_out_of_the_main_queue() {
        let dir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        q.push_event(&activity(1)).unwrap();
        q.push_event(&activity(2)).unwrap();
        let seq = q.events().unwrap()[0].0;

        let moved = q.quarantine_event(seq).unwrap().unwrap();
        assert_eq!(moved, activity(1));

        // Only the second event remains live.
        let remaining = q.events().unwrap();
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].1, activity(2));

        // The quarantined record lives under rejected/ and is not re-scanned.
        assert!(dir.path().join("rejected").join(seq_name(seq)).exists());
        let q2 = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        assert_eq!(q2.events().unwrap().len(), 1);

        // Quarantining a nonexistent seq is a no-op.
        assert!(q.quarantine_event(987654).unwrap().is_none());
    }

    #[test]
    fn ack_event_removes_it() {
        let dir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(dir.path(), DEFAULT_CAP_BYTES).unwrap();
        q.push_event(&activity(1)).unwrap();
        let seq = q.events().unwrap()[0].0;
        q.ack_event(seq).unwrap();
        assert!(q.events().unwrap().is_empty());
    }

    #[test]
    fn media_drops_oldest_video_before_any_screenshot() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();

        q.push_media(&media(files.path(), MediaKind::Video, 500, "v1"))
            .unwrap();
        q.push_media(&media(files.path(), MediaKind::Screenshot, 400, "s1"))
            .unwrap();
        // 900 used; adding a 400 video needs 300 freed -> drop oldest VIDEO (v1=500).
        let dropped = q
            .push_media(&media(files.path(), MediaKind::Video, 400, "v2"))
            .unwrap();
        assert_eq!(dropped.len(), 1);
        assert_eq!(dropped[0].kind, MediaKind::Video);
        assert_eq!(dropped[0].size, 500);

        // Pending now: s1 (400) + v2 (400) = 800. The screenshot was kept.
        let pending: Vec<_> = q
            .media_pending()
            .unwrap()
            .into_iter()
            .map(|(_, m)| m)
            .collect();
        assert_eq!(q.media_bytes().unwrap(), 800);
        assert!(pending
            .iter()
            .any(|m| m.kind == MediaKind::Screenshot && m.size == 400));
    }

    #[test]
    fn push_media_evicts_multiple_oldest_videos_in_order_in_one_call() {
        // Guards the drop order and cap after the single-read refactor: one push
        // that needs several evictions drops the oldest videos first, in order.
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();
        q.push_media(&media(files.path(), MediaKind::Video, 300, "v1"))
            .unwrap();
        q.push_media(&media(files.path(), MediaKind::Video, 300, "v2"))
            .unwrap();
        q.push_media(&media(files.path(), MediaKind::Screenshot, 300, "s1"))
            .unwrap();
        // 900 used; a 700 video needs >=600 freed -> drop v1 then v2 (not s1).
        let dropped = q
            .push_media(&media(files.path(), MediaKind::Video, 700, "v3"))
            .unwrap();
        assert_eq!(
            dropped.iter().map(|m| m.size).collect::<Vec<_>>(),
            vec![300, 300],
            "oldest videos dropped first, in order"
        );
        assert!(dropped.iter().all(|m| m.kind == MediaKind::Video));
        assert_eq!(q.media_bytes().unwrap(), 1000); // s1 (300) + v3 (700)
        let kinds: Vec<_> = q
            .media_pending()
            .unwrap()
            .into_iter()
            .map(|(_, m)| m.kind)
            .collect();
        assert!(kinds.contains(&MediaKind::Screenshot), "screenshot kept");
    }

    #[test]
    fn media_drops_screenshot_only_when_no_video_left() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();

        q.push_media(&media(files.path(), MediaKind::Screenshot, 500, "s1"))
            .unwrap();
        q.push_media(&media(files.path(), MediaKind::Screenshot, 400, "s2"))
            .unwrap();
        // 900 used, no videos; adding 400 screenshot -> drop oldest SCREENSHOT (s1).
        let dropped = q
            .push_media(&media(files.path(), MediaKind::Screenshot, 400, "s3"))
            .unwrap();
        assert_eq!(dropped.len(), 1);
        assert_eq!(dropped[0].kind, MediaKind::Screenshot);
        assert_eq!(dropped[0].size, 500);
        assert_eq!(q.media_bytes().unwrap(), 800);
    }

    #[test]
    fn dropped_media_files_are_deleted_from_disk() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();
        let v1 = media(files.path(), MediaKind::Video, 900, "v1");
        let v1_path = v1.file_path.clone();
        q.push_media(&v1).unwrap();
        q.push_media(&media(files.path(), MediaKind::Video, 900, "v2"))
            .unwrap();
        assert!(
            !v1_path.exists(),
            "dropped media file must be deleted to reclaim space"
        );
    }

    #[test]
    fn events_never_dropped_even_under_media_pressure() {
        let files = tempfile::tempdir().unwrap();
        let qdir = tempfile::tempdir().unwrap();
        let mut q = Queue::open(qdir.path(), 1000).unwrap();
        q.push_event(&activity(1)).unwrap();
        for i in 0..5 {
            q.push_media(&media(
                files.path(),
                MediaKind::Video,
                900,
                &format!("v{i}"),
            ))
            .unwrap();
        }
        assert_eq!(q.events().unwrap().len(), 1, "events are never dropped");
    }
}
