//! Cooperative, interruptible service shutdown.

use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;

#[derive(Clone, Default)]
pub struct StopSignal {
    inner: Arc<(Mutex<bool>, Condvar)>,
}

impl StopSignal {
    pub fn stop(&self) {
        let (lock, wake) = &*self.inner;
        *lock.lock().unwrap_or_else(|e| e.into_inner()) = true;
        wake.notify_all();
    }

    pub fn is_stopped(&self) -> bool {
        let (lock, _) = &*self.inner;
        *lock.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Wait for a normal work interval, returning early when stopped.
    pub fn wait(&self, duration: Duration) {
        let (lock, wake) = &*self.inner;
        let stopped = lock.lock().unwrap_or_else(|e| e.into_inner());
        if *stopped {
            return;
        }
        let _ = wake.wait_timeout(stopped, duration);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stop_is_visible_to_every_clone() {
        let signal = StopSignal::default();
        let clone = signal.clone();
        assert!(!signal.is_stopped());
        clone.stop();
        assert!(signal.is_stopped());
    }

    #[test]
    fn stop_wakes_a_waiting_thread() {
        let signal = StopSignal::default();
        let waiting = signal.clone();
        let thread = std::thread::spawn(move || waiting.wait(Duration::from_secs(60)));
        std::thread::sleep(Duration::from_millis(10));
        signal.stop();
        thread.join().unwrap();
    }
}
