//! Native installation lookup and host-supplied process identity.
use crate::{KernelError, Result, process::declaration::ProcessDeclaration};
use std::path::{Path, PathBuf};
#[derive(Debug, Clone)]
pub struct CapabilityDefinition {
    pub instance_id: String,
}
pub fn repo_root() -> Result<PathBuf> {
    let root = std::env::var_os("LINOPE_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .unwrap()
                .into()
        });
    crate::environment::mount::canonical(&root)
}
pub fn described(
    _root: &Path,
    _name: &str,
    _changes: &[(String, String)],
) -> Result<(ProcessDeclaration, CapabilityDefinition)> {
    Err(KernelError::new("CapabilityNotConnected", "能力未连接"))
}
