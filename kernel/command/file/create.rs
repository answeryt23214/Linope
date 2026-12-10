use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn run(runtime: &KernelRuntime, args: &[String]) -> Result<Value> {
    let split = args.iter().position(|s| s == "--").unwrap_or(args.len());
    if split != 1 || args.len().saturating_sub(split + 1) > 1 {
        return Err(usage("usage: create <path> [-- name=value]"));
    }
    let path = crate::environment::mount::from_base(&runtime.cwd, std::path::Path::new(&args[0]))?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    if let Some(raw) = args.get(split + 1) {
        let (key, value) = raw
            .split_once('=')
            .ok_or_else(|| usage("usage: create <path> [-- name=value]"))?;
        let key = key.trim();
        if key.is_empty() || key.contains('\0') || value.contains('\0') {
            return Err(usage("Invalid assignment"));
        }
        let text = if path.is_file() {
            std::fs::read_to_string(&path)?
        } else {
            String::new()
        };
        let mut replaced = false;
        let mut lines = Vec::new();
        for line in text.lines() {
            if line
                .split_once('=')
                .is_some_and(|(name, _)| name.trim() == key)
            {
                lines.push(format!("{key}={value}"));
                replaced = true;
            } else {
                lines.push(line.into());
            }
        }
        if !replaced {
            lines.push(format!("{key}={value}"));
        }
        std::fs::write(&path, lines.join("\n") + "\n")?;
    } else if !path.exists() {
        std::fs::write(&path, "")?;
    }
    Ok(json!({"path":path}))
}
