use crate::Result;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessEnvironment {
    pub pid: i64,
    pub capability_id: String,
    pub cwd: String,
    pub argv: Vec<String>,
    pub env: BTreeMap<String, String>,
    pub env_file: String,
    pub env_file_keys: Vec<String>,
    pub inherit_parent_env: bool,
}
impl ProcessEnvironment {
    pub fn current(pid: i64, capability_id: &str, cwd: &std::path::Path) -> Result<Self> {
        Ok(Self {
            pid,
            capability_id: capability_id.into(),
            cwd: super::mount::canonical(cwd)?.to_string_lossy().into(),
            argv: Vec::new(),
            env: BTreeMap::new(),
            env_file: String::new(),
            env_file_keys: Vec::new(),
            inherit_parent_env: false,
        })
    }
}
