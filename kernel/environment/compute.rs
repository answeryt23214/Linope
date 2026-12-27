use super::room::KernelEnvironment;
use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    io::Read,
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant},
};
pub fn hide_window(command: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    #[cfg(not(windows))]
    {
        let _ = command;
    }
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommandPermit {
    pub argv: Vec<String>,
    pub cwd: String,
    pub env: BTreeMap<String, String>,
    pub timeout_seconds: Option<f64>,
    pub enforcement: Option<String>,
    pub denial_signatures: Vec<String>,
    pub runner_failure_rules: Vec<Value>,
}
pub fn prepare(
    room: &KernelEnvironment,
    root: &Path,
    argv: &[String],
    cwd: &str,
    timeout: Option<f64>,
) -> Result<CommandPermit> {
    if argv.is_empty() {
        return Err(KernelError::value("Command must not be empty"));
    }
    let write = room.filesystem.access_mode != "read-only";
    let cwd = room.filesystem.locate(Path::new(cwd), write)?;
    if !cwd.is_dir() {
        return Err(KernelError::value(format!(
            "Command directory does not exist: {}",
            cwd.display()
        )));
    }
    if timeout.is_some_and(|t| !t.is_finite() || t <= 0.) {
        return Err(KernelError::value("Command timeout must be greater than 0"));
    }
    let wrapped =
        super::confine::host_isolator(root, argv, &cwd.to_string_lossy(), &room.filesystem.policy)?;
    Ok(CommandPermit {
        argv: wrapped["argv"]
            .as_array()
            .map(|xs| {
                xs.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_owned)
                    .collect()
            })
            .unwrap_or_else(|| argv.to_vec()),
        cwd: cwd.to_string_lossy().into(),
        env: room.identity.scrub_env(),
        timeout_seconds: timeout,
        enforcement: wrapped["enforcement"].as_str().map(str::to_owned),
        denial_signatures: serde_json::from_value(wrapped["denial_signatures"].clone())
            .unwrap_or_default(),
        runner_failure_rules: wrapped["runner_failure_rules"]
            .as_array()
            .cloned()
            .unwrap_or_default(),
    })
}
pub fn run(permit: &CommandPermit) -> Result<Value> {
    let output = capture(
        &permit.argv,
        Path::new(&permit.cwd),
        &permit.env,
        permit.timeout_seconds,
    )?;
    if let Some(detail) = super::confine::runner_failure_detail(
        output["returncode"].as_i64().unwrap_or(-1) as i32,
        output["stderr"].as_str().unwrap_or(""),
        &permit.runner_failure_rules,
    ) {
        return Err(KernelError::runtime(format!(
            "sandbox runner is unavailable: {detail}"
        )));
    }
    Ok(output)
}
pub fn capture(
    argv: &[String],
    cwd: &Path,
    env: &BTreeMap<String, String>,
    timeout: Option<f64>,
) -> Result<Value> {
    let (program, args) = argv
        .split_first()
        .ok_or_else(|| KernelError::value("Command must not be empty"))?;
    let mut cmd = Command::new(program);
    cmd.args(args)
        .current_dir(cwd)
        .env_clear()
        .envs(env)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_window(&mut cmd);
    let mut child = cmd.spawn()?;
    let mut stdout = child.stdout.take().unwrap();
    let mut stderr = child.stderr.take().unwrap();
    let out = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        stdout.read_to_end(&mut bytes).map(|_| bytes)
    });
    let err = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        stderr.read_to_end(&mut bytes).map(|_| bytes)
    });
    let start = Instant::now();
    let status = loop {
        if let Some(status) = child.try_wait()? {
            break status;
        }
        if timeout.is_some_and(|limit| start.elapsed().as_secs_f64() >= limit) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(KernelError::new(
                "TimeoutError",
                format!(
                    "command timed out after {}ms",
                    (timeout.unwrap() * 1000.) as u64
                ),
            ));
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    let stdout = out
        .join()
        .map_err(|_| KernelError::runtime("stdout reader failed"))??;
    let stderr = err
        .join()
        .map_err(|_| KernelError::runtime("stderr reader failed"))??;
    Ok(
        json!({"returncode":status.code().unwrap_or(-1),"stdout":String::from_utf8_lossy(&stdout),"stderr":String::from_utf8_lossy(&stderr)}),
    )
}
