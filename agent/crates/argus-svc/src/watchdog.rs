//! Crash-recovery restart policy. Pure: no clock, no process handles. The policy
//! backs off so a helper that crashes on start doesn't spin, and gives up after a
//! ceiling so a persistently broken build doesn't hammer the machine.
//!
//! This is explicitly not tamper-resistance: a controlled stop or an
//! administrator's service stop must never be restarted by this policy.

use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Exit {
    /// The helper exited without being asked to — candidate for restart.
    Crashed,
    /// We asked it to stop (session ended, service stopping, admin stop).
    Requested,
}

#[derive(Debug, Clone)]
pub struct Policy {
    pub base_delay: Duration,
    pub max_delay: Duration,
    pub max_restarts: u32,
}

impl Default for Policy {
    fn default() -> Self {
        Policy {
            base_delay: Duration::from_millis(500),
            max_delay: Duration::from_secs(30),
            max_restarts: 20,
        }
    }
}

#[derive(Debug)]
pub struct Watchdog {
    policy: Policy,
    restarts: u32,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Action {
    /// Restart after this delay.
    Restart(Duration),
    /// Do not restart.
    Stop,
}

impl Watchdog {
    pub fn new(policy: Policy) -> Self {
        Watchdog {
            policy,
            restarts: 0,
        }
    }

    pub fn restarts(&self) -> u32 {
        self.restarts
    }

    pub fn on_exit(&mut self, kind: Exit) -> Action {
        match kind {
            Exit::Requested => Action::Stop,
            Exit::Crashed => {
                if self.restarts >= self.policy.max_restarts {
                    return Action::Stop;
                }
                self.restarts += 1;
                let exp = self
                    .policy
                    .base_delay
                    .saturating_mul(1 << (self.restarts - 1).min(16));
                Action::Restart(exp.min(self.policy.max_delay))
            }
        }
    }

    /// Called when the helper has stayed up long enough (60 s). Resets the counter
    /// so an occasionally-crashing helper isn't permanently locked out.
    pub fn note_healthy(&mut self) {
        self.restarts = 0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn policy() -> Policy {
        Policy {
            base_delay: Duration::from_millis(100),
            max_delay: Duration::from_millis(1000),
            max_restarts: 5,
        }
    }

    #[test]
    fn requested_stop_is_never_restarted() {
        let mut w = Watchdog::new(policy());
        assert_eq!(w.on_exit(Exit::Requested), Action::Stop);
        assert_eq!(w.restarts(), 0);
    }

    #[test]
    fn crash_backs_off_exponentially_then_caps() {
        let mut w = Watchdog::new(policy());
        let delays: Vec<_> = (0..4)
            .map(|_| match w.on_exit(Exit::Crashed) {
                Action::Restart(d) => d.as_millis(),
                Action::Stop => panic!("should restart"),
            })
            .collect();
        assert_eq!(delays, vec![100, 200, 400, 800]);
        assert_eq!(
            w.on_exit(Exit::Crashed),
            Action::Restart(Duration::from_millis(1000))
        );
    }

    #[test]
    fn gives_up_after_max_restarts() {
        let mut w = Watchdog::new(policy());
        for _ in 0..5 {
            assert!(matches!(w.on_exit(Exit::Crashed), Action::Restart(_)));
        }
        assert_eq!(w.on_exit(Exit::Crashed), Action::Stop);
    }

    #[test]
    fn healthy_resets_the_budget() {
        let mut w = Watchdog::new(policy());
        for _ in 0..5 {
            w.on_exit(Exit::Crashed);
        }
        assert_eq!(w.on_exit(Exit::Crashed), Action::Stop);
        w.note_healthy();
        assert!(matches!(w.on_exit(Exit::Crashed), Action::Restart(_)));
    }

    #[test]
    fn first_restart_is_prompt() {
        let mut w = Watchdog::new(Policy::default());
        assert_eq!(
            w.on_exit(Exit::Crashed),
            Action::Restart(Duration::from_millis(500))
        );
    }
}
