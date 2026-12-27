//! Native CLI, with no external capability installation or PATH.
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
        if self.0.join(".linope/access.key").exists() {
            let _ = run(self, &["stop"]);
            for _ in 0..100 {
                if std::fs::File::open(self.0.join(".linope/kernel.lock"))
                    .is_ok_and(|f| f.try_lock().is_ok())
                {
                    break;
                }
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
        }
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn run(root: &Temp, args: &[&str]) -> std::process::Output {
    let mut command = Command::new(env!("CARGO_BIN_EXE_linope-kernel"));
    command
        .args(args)
        .current_dir(&root.0)
        .env("LINOPE_ROOT", &root.0)
        .env_remove("LINOPE_WORKSPACE")
        .env("PATH", "");
    linope_kernel::environment::compute::hide_window(&mut command);
    use std::{sync::mpsc, thread, time::Duration};
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(command.output());
    });
    rx.recv_timeout(Duration::from_secs(15))
        .expect("native CLI output pipe remained open")
        .unwrap()
}

fn call(root: &Temp, args: &[&str]) -> Value {
    let result = run(root, args);
    assert!(
        result.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&result.stderr)
    );
    serde_json::from_slice(&result.stdout).unwrap()
}
#[test]
fn native_cli_without_a_manifest_starts_and_reuses_the_workspace_kernel() {
    let temp = Temp::new();
    assert!(!run(&temp, &["status"]).status.success());
    assert!(!run(&temp, &["stop"]).status.success());
    assert!(!temp.0.join(".linope/kernel.json").exists());
    let created = call(&temp, &["create", "different.txt"]);
    assert!(created["path"].as_str().unwrap().ends_with("different.txt"));
    assert!(temp.0.join("different.txt").is_file());
    let first = call(&temp, &["status"]);
    assert_eq!(first["pong"], true);
    assert_eq!(call(&temp, &["process", "list"]), serde_json::json!([]));
    assert_eq!(first["epoch"], call(&temp, &["status"])["epoch"]);
    assert!(!run(&temp, &["create", ".linope/private"]).status.success());
    assert!(!temp.0.join(".linope/private").exists());
}
#[test]
fn invalid_command_and_missing_capability_fail_without_fallback() {
    let temp = Temp::new();
    assert_eq!(run(&temp, &["server"]).status.code(), Some(2));
    let first = call(&temp, &["status"]);
    let error = run(&temp, &["process", "start", "tools.read"]);
    assert_eq!(error.status.code(), Some(2));
    assert!(!error.stderr.is_empty());
    assert_eq!(first, call(&temp, &["status"]));
}
