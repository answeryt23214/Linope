use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::{
    io::Write,
    path::Path,
    process::{Command, Stdio},
};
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
pub fn python() -> String {
    std::env::var("LINOPE_PYTHON")
        .or_else(|_| std::env::var("PYTHON"))
        .unwrap_or("python".into())
}
pub fn gate(root: &Path, payload: &Value) -> Result<Value> {
    let mut command = if let Ok(gate) = std::env::var("LINOPE_SANDBOX_GATE") {
        let argv: Vec<String> = serde_json::from_str(&gate).or_else(|_| {
            shlex::split(&gate).ok_or_else(|| {
                serde_json::Error::io(std::io::Error::other("invalid sandbox command"))
            })
        })?;
        let (program, args) = argv
            .split_first()
            .ok_or_else(|| KernelError::value("Empty sandbox command"))?;
        let mut command = Command::new(program);
        command.args(args);
        command
    } else {
        let mut command = Command::new(python());
        command.args(["-u", "-m", "capability.sandbox.gate"]);
        command
    };
    command
        .current_dir(root)
        .env(
            "PYTHONPATH",
            crate::environment::sandbox_vocab::python_path(root),
        )
        .env("PYTHONIOENCODING", "utf-8")
        .env("LINOPE_ROOT", root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    super::compute::hide_window(&mut command);
    let mut child = command.spawn()?;
    child
        .stdin
        .take()
        .unwrap()
        .write_all(serde_json::to_string(payload)?.as_bytes())?;
    let output = child.wait_with_output()?;
    if !output.status.success() {
        return Err(KernelError::runtime(
            String::from_utf8_lossy(&output.stderr).trim(),
        ));
    }
    Ok(serde_json::from_slice(&output.stdout)?)
}
pub fn resolve_policy(root: &Path, mode: &str, scope: &str, cwd: &Path) -> Result<Value> {
    check_mode(mode)?;
    gate(
        root,
        &json!({"op":"resolve-policy","request":{"mode":mode,"scope":scope,"cwd":cwd}}),
    )
}

pub fn python_path(root: &Path) -> std::ffi::OsString {
    let mut paths = vec![root.to_path_buf()];
    if let Some(current) = std::env::var_os("PYTHONPATH") {
        paths.extend(std::env::split_paths(&current));
    }
    std::env::join_paths(paths).unwrap_or_else(|_| root.as_os_str().to_owned())
}
