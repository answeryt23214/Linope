//! Standalone native commands remain usable without any capability transport.
use serde_json::Value;
use std::{path::PathBuf, process::Command};
struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "linope-offline-{}",
            linope_kernel::resource::lease::random_hex(12)
        ));
        std::fs::create_dir_all(&path).unwrap();
        Self(path)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn run(root: &Temp, args: &[&str]) -> std::process::Output {
    let mut command = Command::new(env!("CARGO_BIN_EXE_linope-kernel"));
    command
        .args(args)
        .current_dir(&root.0)
        .env("LINOPE_ROOT", &root.0)
        .env("PATH", "");
    linope_kernel::environment::compute::hide_window(&mut command);
    command.output().unwrap()
}
#[test]
fn one_shot_commands_work_without_python_or_a_capability_table() {
    let temp = Temp::new();
    let result = run(&temp, &["create", "different.txt"]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stdout)
    );
    let value: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(value["ok"], true);
    assert!(temp.0.join("different.txt").is_file());
}
#[test]
fn removed_server_and_disconnected_capabilities_fail_explicitly() {
    let temp = Temp::new();
    assert_eq!(run(&temp, &["server"]).status.code(), Some(2));
    let result = run(&temp, &["process", "start", "tools.read"]);
    assert_eq!(result.status.code(), Some(2));
    let payload: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(payload["error"]["code"], "CapabilityNotConnected");
}
