use crate::Result;
use std::path::{Component, Path, PathBuf};
/// Expand the caller's home before applying a session-relative base.
pub fn from_base(base: &Path, path: &Path) -> Result<PathBuf> {
    if path.strip_prefix("~").is_ok() {
        canonical(path)
    } else {
        canonical(&base.join(path))
    }
}
pub fn canonical(path: &Path) -> Result<PathBuf> {
    let expanded = if let Ok(rest) = path.strip_prefix("~") {
        PathBuf::from(
            std::env::var_os("USERPROFILE")
                .or_else(|| std::env::var_os("HOME"))
                .unwrap_or_default(),
        )
        .join(rest)
    } else {
        path.to_path_buf()
    };
    let full = if expanded.is_absolute() {
        expanded
    } else {
        std::env::current_dir()?.join(expanded)
    };
    let mut resolved = PathBuf::new();
    for part in full.components() {
        match part {
            Component::ParentDir => {
                resolved.pop();
            }
            Component::CurDir => {}
            _ => {
                resolved.push(part.as_os_str());
                if resolved.exists() {
                    resolved = clean_prefix(resolved.canonicalize()?);
                }
            }
        }
    }
    Ok(resolved)
}

pub fn clean_prefix(path: PathBuf) -> PathBuf {
    #[cfg(windows)]
    {
        let text = path.to_string_lossy();
        if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
            return PathBuf::from(format!(r"\\{rest}"));
        }
        if let Some(rest) = text.strip_prefix(r"\\?\") {
            return PathBuf::from(rest);
        }
    }
    path
}
pub fn inside(root: &Path, path: &Path) -> bool {
    #[cfg(windows)]
    {
        let root = root.to_string_lossy().to_lowercase();
        let path = path.to_string_lossy().to_lowercase();
        Path::new(&path).starts_with(&root)
    }
    #[cfg(not(windows))]
    {
        path.starts_with(root)
    }
}
pub fn blocked(path: &Path, mode: &str, policy: &serde_json::Value) -> bool {
    if mode == "danger-full-access" {
        return false;
    }
    let names = policy["blocked_names"].as_array();
    let parts = policy["blocked_parts"].as_array();
    let suffixes = policy["blocked_suffixes"].as_array();
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let lower = name.to_lowercase();
    if name == ".env" || name.starts_with(".env.") {
        return true;
    }
    let defaults = ["id_rsa", "id_ed25519", "credentials.json"];
    if names.map_or_else(
        || defaults.contains(&name.as_ref()),
        |ns| ns.iter().any(|v| v.as_str() == Some(&name)),
    ) {
        return true;
    }
    if path.components().any(|part| {
        let part = part.as_os_str().to_string_lossy();
        parts.map_or_else(
            || [".git", ".ssh", ".aws"].contains(&part.as_ref()),
            |ps| ps.iter().any(|v| v.as_str() == Some(&part)),
        )
    }) {
        return true;
    }
    suffixes.map_or_else(
        || {
            [".pem", ".key", ".p12", ".pfx"]
                .iter()
                .any(|s| lower.ends_with(s))
        },
        |ss| {
            ss.iter()
                .filter_map(|v| v.as_str())
                .any(|s| lower.ends_with(s))
        },
    )
}
