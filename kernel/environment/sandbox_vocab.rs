use crate::{KernelError, Result};
pub const READ_ONLY: &str = "read-only";
pub const WORKSPACE_WRITE: &str = "workspace-write";
pub const DANGER_FULL_ACCESS: &str = "danger-full-access";
pub fn check_mode(mode: &str) -> Result<&str> {
    if [READ_ONLY, WORKSPACE_WRITE, DANGER_FULL_ACCESS].contains(&mode) {
        Ok(mode)
    } else {
        Err(KernelError::value(
            "File mode must be read-only, workspace-write, or skip wrapping",
        ))
    }
}
pub fn confines(mode: &str) -> bool {
    mode != DANGER_FULL_ACCESS
}
