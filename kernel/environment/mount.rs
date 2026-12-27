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
    let matches = |key: &str, test: &dyn Fn(&str) -> bool| {
        policy[key]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|x| x.as_str())
            .any(test)
    };
    let name = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    matches("blocked_names", &|n| name == n.to_lowercase())
        || matches("blocked_prefixes", &|s| name.starts_with(&s.to_lowercase()))
        || matches("blocked_parts", &|p| {
            path.components()
                .any(|s| s.as_os_str().eq_ignore_ascii_case(p))
        })
        || matches("blocked_suffixes", &|s| name.ends_with(&s.to_lowercase()))
}
