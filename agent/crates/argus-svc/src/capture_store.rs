//! Shared durable intake for session-helper captures.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use argus_core::error::CoreError;
use argus_core::protocol::{MediaKind, SessionInfo};
use argus_core::queue::{MediaDescriptor, Queue, QueuedEvent};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::pipe_protocol::{AckStatus, ScreenshotMetadata};

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq, Eq)]
pub struct SessionRecord {
    pub session: SessionInfo,
    pub registered: bool,
}

struct Inner {
    queue: Mutex<Queue>,
    sessions: Mutex<HashMap<Uuid, SessionRecord>>,
    session_dir: PathBuf,
    files_dir: PathBuf,
}

#[derive(Clone)]
pub struct CaptureStore {
    inner: Arc<Inner>,
}

impl CaptureStore {
    pub fn open(root: &Path, cap_bytes: u64) -> Result<Self, CoreError> {
        let queue = Queue::open(root, cap_bytes)?;
        let session_dir = root.join("sessions");
        let files_dir = root.join("files");
        std::fs::create_dir_all(&session_dir)?;
        std::fs::create_dir_all(&files_dir)?;

        let referenced: HashSet<PathBuf> = queue
            .media_pending()?
            .into_iter()
            .map(|(_, media)| media.file_path)
            .collect();
        clean_orphans(&files_dir, &referenced)?;
        let sessions = load_sessions(&session_dir)?;
        Ok(Self {
            inner: Arc::new(Inner {
                queue: Mutex::new(queue),
                sessions: Mutex::new(sessions),
                session_dir,
                files_dir,
            }),
        })
    }

    pub fn register_session(&self, session: &SessionInfo) -> Result<(), CoreError> {
        if session.client_session_id.is_nil() {
            return Err(CoreError::Other("client session ID must not be nil".into()));
        }
        let mut sessions = self.lock_sessions()?;
        if let Some(existing) = sessions.get(&session.client_session_id) {
            if &existing.session != session {
                return Err(CoreError::Other(
                    "client session ID was reused with different identity".into(),
                ));
            }
            return Ok(());
        }
        let record = SessionRecord {
            session: session.clone(),
            registered: false,
        };
        self.persist_session(&record)?;
        sessions.insert(session.client_session_id, record);
        Ok(())
    }

    pub fn end_session(
        &self,
        client_session_id: Uuid,
        ended_at: DateTime<Utc>,
    ) -> Result<(), CoreError> {
        let mut sessions = self.lock_sessions()?;
        let record = sessions
            .get_mut(&client_session_id)
            .ok_or_else(|| CoreError::Other("cannot end an unknown session".into()))?;
        let mut updated = record.clone();
        updated.session.ended_at = Some(ended_at);
        updated.registered = false;
        self.persist_session(&updated)?;
        *record = updated;
        Ok(())
    }

    pub fn session(&self, client_session_id: Uuid) -> Result<Option<SessionRecord>, CoreError> {
        Ok(self.lock_sessions()?.get(&client_session_id).cloned())
    }

    pub fn mark_session_registered(&self, client_session_id: Uuid) -> Result<(), CoreError> {
        let mut sessions = self.lock_sessions()?;
        let record = sessions
            .get_mut(&client_session_id)
            .ok_or_else(|| CoreError::Other("cannot register an unknown session".into()))?;
        if record.registered {
            return Ok(());
        }
        let mut updated = record.clone();
        updated.registered = true;
        self.persist_session(&updated)?;
        *record = updated;
        Ok(())
    }

    pub fn ingest_screenshot(
        &self,
        metadata: &ScreenshotMetadata,
        payload: &[u8],
    ) -> Result<AckStatus, CoreError> {
        if self.session(metadata.client_session_id)?.is_none() {
            return Err(CoreError::Other(
                "screenshot arrived before its session announcement".into(),
            ));
        }
        let file_path = self.capture_path(metadata.capture_id);
        let descriptor = MediaDescriptor {
            kind: MediaKind::Screenshot,
            client_session_id: metadata.client_session_id,
            start: metadata.taken_at,
            end: None,
            monitor: metadata.monitor,
            size: metadata.size,
            sha256: metadata.sha256.clone(),
            trigger: metadata.trigger,
            file_path: file_path.clone(),
        };
        let mut queue = self.lock_queue()?;
        if let Some((_, existing)) = queue
            .media_pending()?
            .into_iter()
            .find(|(_, media)| media.file_path == file_path)
        {
            if existing == descriptor {
                return Ok(AckStatus::Duplicate);
            }
            return Err(CoreError::Other(
                "capture ID was reused with different metadata".into(),
            ));
        }

        crate::identity::write_durable(&file_path, payload)?;
        let dropped = queue.push_media(&descriptor)?;
        if dropped.iter().any(|media| media.file_path == file_path) {
            let _ = std::fs::remove_file(&file_path);
            return Err(CoreError::Other(
                "screenshot exceeds the durable media cap".into(),
            ));
        }
        for media in dropped {
            tracing::warn!(
                kind = ?media.kind,
                capture = %media.file_path.display(),
                "dropped old media to enforce the queue cap"
            );
        }
        Ok(AckStatus::Queued)
    }

    pub fn push_event(&self, event: &QueuedEvent) -> Result<(), CoreError> {
        self.lock_queue()?.push_event(event)
    }

    pub fn events(&self) -> Result<Vec<(u64, QueuedEvent)>, CoreError> {
        self.lock_queue()?.events()
    }

    pub fn ack_event(&self, seq: u64) -> Result<(), CoreError> {
        self.lock_queue()?.ack_event(seq)
    }

    pub fn quarantine_event(&self, seq: u64) -> Result<Option<QueuedEvent>, CoreError> {
        self.lock_queue()?.quarantine_event(seq)
    }

    pub fn media_pending(&self) -> Result<Vec<(u64, MediaDescriptor)>, CoreError> {
        self.lock_queue()?.media_pending()
    }

    pub fn ack_media(&self, seq: u64) -> Result<(), CoreError> {
        self.lock_queue()?.ack_media(seq)
    }

    fn capture_path(&self, capture_id: Uuid) -> PathBuf {
        self.inner.files_dir.join(format!("{capture_id}.webp"))
    }

    fn persist_session(&self, record: &SessionRecord) -> Result<(), CoreError> {
        let path = self
            .inner
            .session_dir
            .join(format!("{}.json", record.session.client_session_id));
        crate::identity::write_durable(&path, &serde_json::to_vec(record)?)
    }

    fn lock_queue(&self) -> Result<std::sync::MutexGuard<'_, Queue>, CoreError> {
        self.inner
            .queue
            .lock()
            .map_err(|_| CoreError::Other("capture queue lock poisoned".into()))
    }

    fn lock_sessions(
        &self,
    ) -> Result<std::sync::MutexGuard<'_, HashMap<Uuid, SessionRecord>>, CoreError> {
        self.inner
            .sessions
            .lock()
            .map_err(|_| CoreError::Other("capture session lock poisoned".into()))
    }
}

fn load_sessions(dir: &Path) -> Result<HashMap<Uuid, SessionRecord>, CoreError> {
    let mut sessions = HashMap::new();
    for entry in std::fs::read_dir(dir)? {
        let path = entry?.path();
        if path.extension().and_then(|value| value.to_str()) != Some("json") {
            continue;
        }
        let record: SessionRecord = serde_json::from_slice(&std::fs::read(path)?)?;
        if sessions
            .insert(record.session.client_session_id, record)
            .is_some()
        {
            return Err(CoreError::Other(
                "duplicate persisted client session record".into(),
            ));
        }
    }
    Ok(sessions)
}

fn clean_orphans(dir: &Path, referenced: &HashSet<PathBuf>) -> Result<(), CoreError> {
    for entry in std::fs::read_dir(dir)? {
        let path = entry?.path();
        let extension = path.extension().and_then(|value| value.to_str());
        if matches!(extension, Some("webp" | "tmp")) && !referenced.contains(&path) {
            std::fs::remove_file(path)?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use argus_core::protocol::UploadTrigger;
    use chrono::TimeZone;
    use sha2::{Digest, Sha256};

    use super::*;
    use crate::pipe_protocol::CaptureBackend;

    fn session(id: u128) -> SessionInfo {
        SessionInfo {
            client_session_id: Uuid::from_u128(id),
            sid: "S-1".into(),
            username: "alice".into(),
            domain: "ESTE".into(),
            started_at: Utc.timestamp_opt(1_764_000_000, 0).unwrap(),
            ended_at: None,
        }
    }

    fn screenshot(capture_id: u128, session_id: u128) -> (ScreenshotMetadata, Vec<u8>) {
        let payload = b"RIFF\x04\x00\x00\x00WEBP".to_vec();
        (
            ScreenshotMetadata {
                capture_id: Uuid::from_u128(capture_id),
                client_session_id: Uuid::from_u128(session_id),
                taken_at: Utc.timestamp_opt(1_764_000_100, 0).unwrap(),
                monitor: 0,
                trigger: UploadTrigger::Interval,
                width: 1920,
                height: 1080,
                backend: CaptureBackend::Dxgi,
                size: payload.len() as u64,
                sha256: format!("{:x}", Sha256::digest(&payload)),
            },
            payload,
        )
    }

    #[test]
    fn session_and_registration_state_survive_reopen() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        store.register_session(&session(1)).unwrap();
        store.mark_session_registered(Uuid::from_u128(1)).unwrap();
        drop(store);

        let reopened = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        let record = reopened.session(Uuid::from_u128(1)).unwrap().unwrap();
        assert_eq!(record.session, session(1));
        assert!(record.registered);
    }

    #[test]
    fn session_id_cannot_be_reused_with_another_identity() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        store.register_session(&session(1)).unwrap();
        let mut changed = session(1);
        changed.username = "mallory".into();
        assert!(store.register_session(&changed).is_err());
    }

    #[test]
    fn screenshot_is_durable_and_capture_retry_is_idempotent() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        store.register_session(&session(2)).unwrap();
        let (metadata, payload) = screenshot(1, 2);

        assert_eq!(
            store.ingest_screenshot(&metadata, &payload).unwrap(),
            AckStatus::Queued
        );
        assert_eq!(
            store.ingest_screenshot(&metadata, &payload).unwrap(),
            AckStatus::Duplicate
        );
        let pending = store.media_pending().unwrap();
        assert_eq!(pending.len(), 1);
        assert_eq!(std::fs::read(&pending[0].1.file_path).unwrap(), payload);
        drop(store);

        let reopened = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        assert_eq!(
            reopened.ingest_screenshot(&metadata, &payload).unwrap(),
            AckStatus::Duplicate
        );
        assert_eq!(reopened.media_pending().unwrap().len(), 1);
    }

    #[test]
    fn capture_id_cannot_be_reused_with_different_metadata() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        store.register_session(&session(2)).unwrap();
        let (mut metadata, payload) = screenshot(1, 2);
        store.ingest_screenshot(&metadata, &payload).unwrap();
        metadata.monitor = 1;
        assert!(store.ingest_screenshot(&metadata, &payload).is_err());
        assert_eq!(store.media_pending().unwrap().len(), 1);
    }

    #[test]
    fn screenshot_requires_an_announced_session() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        let (metadata, payload) = screenshot(1, 99);
        assert!(store.ingest_screenshot(&metadata, &payload).is_err());
        assert!(store.media_pending().unwrap().is_empty());
    }

    #[test]
    fn startup_removes_only_unreferenced_capture_files() {
        let dir = tempfile::tempdir().unwrap();
        let store = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        store.register_session(&session(2)).unwrap();
        let (metadata, payload) = screenshot(1, 2);
        store.ingest_screenshot(&metadata, &payload).unwrap();
        let pending_path = store.media_pending().unwrap()[0].1.file_path.clone();
        let orphan = dir.path().join("files/orphan.webp");
        let temp = dir.path().join("files/orphan.tmp");
        std::fs::write(&orphan, b"orphan").unwrap();
        std::fs::write(&temp, b"partial").unwrap();
        drop(store);

        let reopened = CaptureStore::open(dir.path(), 1024 * 1024).unwrap();
        assert!(pending_path.exists());
        assert!(!orphan.exists());
        assert!(!temp.exists());
        assert_eq!(reopened.media_pending().unwrap().len(), 1);
    }
}
