use super::mount::{blocked, canonical, inside};
use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::path::{Path, PathBuf};
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FilesystemRoot {
    pub name: String,
    pub path: String,
    pub writable: bool,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FilesystemView {
    pub roots: Vec<FilesystemRoot>,
    pub access_mode: String,
    pub scope: String,
    pub policy: Value,
}
impl FilesystemView {
    pub fn from_policy(policy: Value, packages: &[String], pid: i64) -> Result<Self> {
        let mode = policy["mode"]
            .as_str()
            .unwrap_or("workspace-write")
            .to_owned();
        let scope = policy["scope"].as_str().unwrap_or("host").to_owned();
        let cwd = canonical(Path::new(policy["cwd"].as_str().unwrap_or(".")))?;
        let writable: Vec<PathBuf> = policy["writable_roots"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str())
            .map(|p| canonical(Path::new(p)))
            .collect::<Result<_>>()?;
        let mut roots = Vec::new();
        let mut add = |name: String, path: PathBuf, force_read: bool| {
            let write = !force_read
                && (mode == "danger-full-access"
                    || writable.iter().any(|root| inside(root, &path)));
            roots.push(FilesystemRoot {
                name,
                path: path.to_string_lossy().into(),
                writable: write,
            });
        };
        add("workspace".into(), cwd.clone(), false);
        for (index, raw) in policy["roots"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str())
            .enumerate()
        {
            let path = canonical(Path::new(raw))?;
            if path != cwd {
                add(format!("host-{index}"), path, false);
            }
        }
        let temp = Path::new(policy["temp_root"].as_str().unwrap_or(""))
            .join(".linope")
            .join(if pid == 0 {
                "session".into()
            } else {
                pid.to_string()
            });
        add("temp".into(), canonical(&temp)?, false);
        for raw in packages {
            let path = Path::new(raw);
            let folder = if path.is_dir() {
                path
            } else {
                path.parent().unwrap_or(path)
            };
            if folder.is_dir() {
                add("package".into(), canonical(folder)?, true);
            }
        }
        Ok(Self {
            roots,
            access_mode: mode,
            scope,
            policy,
        })
    }
    pub fn root_path(&self, name: &str) -> Result<PathBuf> {
        self.roots
            .iter()
            .find(|r| r.name == name)
            .map(|r| PathBuf::from(&r.path))
            .ok_or_else(|| KernelError::new("KeyError", name))
    }
    pub fn locate(&self, path: &Path, write: bool) -> Result<PathBuf> {
        let resolved = canonical(path)?;
        if blocked(path, &self.access_mode, &self.policy)
            || blocked(&resolved, &self.access_mode, &self.policy)
        {
            return Err(KernelError::permission(
                "This path is not in an allowed location",
            ));
        }
        let own_temp = self.root_path("temp")?;
        if resolved.components().any(|c| c.as_os_str() == ".linope")
            && resolved.starts_with(std::env::temp_dir().join(".linope"))
            && !inside(&own_temp, &resolved)
        {
            return Err(KernelError::permission(
                "This path is not in an allowed location",
            ));
        }
        if self.access_mode == "danger-full-access" {
            return Ok(resolved);
        }
        let found = self
            .roots
            .iter()
            .filter(|root| inside(Path::new(&root.path), &resolved))
            .max_by_key(|root| (root.path.len(), !root.writable));
        let root = found
            .ok_or_else(|| KernelError::permission("This path is not in an allowed location"))?;
        if write && !root.writable {
            return Err(KernelError::permission("This path is read-only"));
        }
        Ok(resolved)
    }
    pub fn restricted(&self, constraints: &crate::Object) -> Self {
        let mut view = self.clone();
        if let Some(blocked) = constraints.get("blocked") {
            for field in ["names", "parts", "prefixes", "suffixes"] {
                view.policy[format!("blocked_{field}")] = blocked[field].clone();
            }
        }
        if constraints.get("mode").is_some_and(|v| v == "read-only") {
            for root in &mut view.roots {
                root.writable = false;
            }
        }
        view
    }
    pub fn local(cwd: &Path, mode: &str) -> Result<Self> {
        Self::from_policy(
            json!({"mode":mode,"scope":"workspace","cwd":cwd,"roots":[cwd],"writable_roots":if mode=="workspace-write"{json!([cwd])}else{json!([])},"temp_root":std::env::temp_dir()}),
            &[],
            0,
        )
    }
}
