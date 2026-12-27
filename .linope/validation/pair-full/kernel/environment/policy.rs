use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct HostExecutionPolicy {
    pub startup_timeout_seconds: f64,
    pub graceful_shutdown_timeout_seconds: f64,
    pub max_runtime_seconds: Option<f64>,
    pub max_memory_bytes: Option<u64>,
    pub heartbeat_interval_seconds: Option<f64>,
    pub heartbeat_timeout_seconds: f64,
    pub max_restarts: usize,
    pub restart_window_seconds: f64,
}
impl Default for HostExecutionPolicy {
    fn default() -> Self {
        Self {
            startup_timeout_seconds: 10.,
            graceful_shutdown_timeout_seconds: 5.,
            max_runtime_seconds: None,
            max_memory_bytes: None,
            heartbeat_interval_seconds: None,
            heartbeat_timeout_seconds: 2.,
            max_restarts: 0,
            restart_window_seconds: 60.,
        }
    }
}
impl HostExecutionPolicy {
    pub fn validate(&self) -> Result<()> {
        for (name, value) in [
            (
                "startup_timeout_seconds",
                Some(self.startup_timeout_seconds),
            ),
            (
                "graceful_shutdown_timeout_seconds",
                Some(self.graceful_shutdown_timeout_seconds),
            ),
            ("max_runtime_seconds", self.max_runtime_seconds),
            (
                "heartbeat_interval_seconds",
                self.heartbeat_interval_seconds,
            ),
            (
                "heartbeat_timeout_seconds",
                Some(self.heartbeat_timeout_seconds),
            ),
        ] {
            if value.is_some_and(|v| !v.is_finite() || v < 0.) {
                return Err(KernelError::value(format!("{name} cannot be negative")));
            }
        }
        Ok(())
    }
}
