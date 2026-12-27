use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
};
pub fn sensitive_name(name: &str) -> bool {
    let name = name.to_uppercase();
    ["KEY", "PASSWORD", "SECRET", "TOKEN"]
        .iter()
        .any(|part| name.contains(part))
}
pub fn read_secret(path: &Path, name: &str) -> Result<String> {
    let text = std::fs::read_to_string(path)
        .map_err(|_| KernelError::runtime(format!("Environment has no such secret: {name}")))?;
    for line in text.lines() {
        if let Some((key, value)) = line.split_once('=')
            && key.trim() == name
        {
            let value = value.trim().trim_matches('\'').trim_matches('"');
            if !value.is_empty() {
                return Ok(value.into());
            }
        }
    }
    Err(KernelError::runtime(format!(
        "Environment has no such secret: {name}"
    )))
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IdentityDoor {
    pub pid: i64,
    pub capability_id: String,
    pub access_mode: String,
    pub secret_file: String,
    pub secret_names: Vec<String>,
}
impl IdentityDoor {
    pub fn resolve_secret(&self, name: &str) -> Result<String> {
        if !self.secret_names.iter().any(|n| n == name) {
            return Err(KernelError::runtime(format!(
                "Environment has no such secret: {name}"
            )));
        }
        read_secret(Path::new(&self.secret_file), name)
    }
    pub fn scrub_env(&self) -> BTreeMap<String, String> {
        std::env::vars()
            .filter(|(name, _)| !sensitive_name(name))
            .collect()
    }
}
pub fn copy_named_secrets(source: &Path, names: &[String], dest: &Path) -> Result<PathBuf> {
    let mut text = String::new();
    for name in names {
        let value = read_secret(source, name)?;
        text.push_str(&format!("{name}={value}\n"));
    }
    if let Some(parent) = dest.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(dest, text)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(dest, std::fs::Permissions::from_mode(0o600))?;
    }
    Ok(dest.into())
}
