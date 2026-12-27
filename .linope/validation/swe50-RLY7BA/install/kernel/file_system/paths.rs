//! Local paths for archives and diagnostics.
use std::path::{Path, PathBuf};

pub fn root_for(workspace: &Path) -> PathBuf {
    workspace.join(".linope/file_system")
}
pub fn safe_key(raw: &str) -> String {
    let mut out = String::new();
    for ch in raw.chars() {
        if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
            out.push(ch);
        } else {
            out.push('_');
        }
        if out.len() >= 120 {
            break;
        }
    }
    if out.is_empty() || out == "." || out == ".." {
        "unnamed".into()
    } else {
        out
    }
}
pub fn live_dir(root: &Path, instance_id: &str, request_id: &str) -> PathBuf {
    root.join("live")
        .join(safe_key(instance_id))
        .join(safe_key(request_id))
}
pub fn history_dir(root: &Path) -> PathBuf {
    root.join("history")
}
pub fn records_dir(root: &Path) -> PathBuf {
    root.join("records")
}
pub fn index_path(root: &Path) -> PathBuf {
    root.join("index").join("catalog.json")
}
pub fn diagnostics_dir(root: &Path, epoch: &str) -> PathBuf {
    root.join("diagnostics").join(safe_key(epoch))
}
