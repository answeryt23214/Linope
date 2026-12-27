//! Owned native process handle; no capability protocol or interpreter launcher.
use super::lifecycle::ProcessStatus;
use crate::{Result, process::process_creat::activation::ProcessActivation};
use std::{path::PathBuf, process::Child, time::Instant};
pub struct CapabilityProcess {
    pub activation: ProcessActivation,
    pub status: ProcessStatus,
    pub child: Child,
    pub secret_copy: Option<PathBuf>,
    pub started: Instant,
}
impl CapabilityProcess {
    pub fn pid(&self) -> i64 {
        self.activation.pid
    }
    pub fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None)) && self.status != ProcessStatus::Stopped
    }
    pub fn stop(&mut self) -> Result<()> {
        if self.status == ProcessStatus::Stopped {
            return Ok(());
        }
        self.status = ProcessStatus::Stopping;
        if self.child.try_wait()?.is_none() {
            self.child.kill()?;
        }
        self.child.wait()?;
        if let Some(path) = self.secret_copy.take() {
            let _ = std::fs::remove_file(path);
        }
        self.status = ProcessStatus::Stopped;
        Ok(())
    }
}
impl Drop for CapabilityProcess {
    fn drop(&mut self) {
        let _ = self.stop();
    }
}
