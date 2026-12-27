use crate::Result;
use serde::{Deserialize, Serialize};
use std::process::Child;
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ProcessStatus {
    Created,
    Starting,
    Running,
    Stopping,
    Stopped,
    Failed,
}

pub fn finish(mut child: Child) -> Result<std::process::ExitStatus> {
    if child.try_wait()?.is_none() {
        let _ = child.kill();
    }
    Ok(child.wait()?)
}
