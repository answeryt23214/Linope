use super::lifecycle::ProcessStatus;
use crate::{KernelError, Result, process::process_creat::activation::ProcessActivation};
use serde_json::{Value, json};
use std::{
    collections::VecDeque,
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdin, Command, Stdio},
    sync::mpsc::{self, Receiver, RecvTimeoutError},
    time::{Duration, Instant},
};
pub struct CapabilityProcess {
    pub activation: ProcessActivation,
    pub status: ProcessStatus,
    pub accepts_threads: bool,
    pub child: Child,
    input: ChildStdin,
    frames: Receiver<Result<Value>>,
    buffered: VecDeque<Value>,
    pub secret_copy: Option<PathBuf>,
    pub started: Instant,
    pub exchanges: usize,
}
impl CapabilityProcess {
    pub fn spawn(
        argv: &[String],
        cwd: &Path,
        root: &Path,
    ) -> Result<(Child, ChildStdin, Receiver<Result<Value>>)> {
        let (program, args) = argv
            .split_first()
            .ok_or_else(|| KernelError::runtime("This capability has no command"))?;
        let program =
            if ["python", "python.exe", "python3", "python3.exe"].contains(&program.as_str()) {
                crate::environment::sandbox_vocab::python()
            } else {
                program.clone()
            };
        let mut cmd = Command::new(program);
        cmd.args(args)
            .current_dir(cwd)
            .env_clear()
            .envs(
                std::env::vars()
                    .filter(|(name, _)| !crate::environment::identity::sensitive_name(name)),
            )
            .env(
                "PYTHONPATH",
                crate::environment::sandbox_vocab::python_path(root),
            )
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .env("LINOPE_COMMAND_DOOR", "1")
            .env("LINOPE_ROOT", root)
            .env(
                "LINOPE_KERNEL",
                std::env::var_os("LINOPE_KERNEL")
                    .map(std::path::PathBuf::from)
                    .unwrap_or(std::env::current_exe()?),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        crate::environment::compute::hide_window(&mut cmd);
        let mut child = cmd.spawn()?;
        let input = child.stdin.take().unwrap();
        let stdout = child.stdout.take().unwrap();
        let stderr = child.stderr.take().unwrap();
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut line = String::new();
                match reader.read_line(&mut line) {
                    Ok(0) => {
                        let _ = tx.send(Ok(json!({"event":"closed"})));
                        break;
                    }
                    Ok(_) => {
                        if line.trim().is_empty() {
                            continue;
                        }
                        let frame = serde_json::from_str::<Value>(&line)
                            .map_err(KernelError::from)
                            .and_then(|v| {
                                if v.is_object() {
                                    Ok(v)
                                } else {
                                    Err(KernelError::value("capability frame must be an object"))
                                }
                            });
                        if tx.send(frame).is_err() {
                            break;
                        }
                    }
                    Err(error) => {
                        let _ = tx.send(Err(error.into()));
                        break;
                    }
                }
            }
        });
        std::thread::spawn(move || {
            for line in BufReader::new(stderr)
                .lines()
                .map_while(std::result::Result::ok)
            {
                eprintln!("{line}");
            }
        });
        Ok((child, input, rx))
    }
    pub fn new(
        child: Child,
        input: ChildStdin,
        frames: Receiver<Result<Value>>,
        activation: ProcessActivation,
    ) -> Self {
        Self {
            activation,
            status: ProcessStatus::Starting,
            accepts_threads: false,
            child,
            input,
            frames,
            buffered: VecDeque::new(),
            secret_copy: None,
            started: Instant::now(),
            exchanges: 0,
        }
    }
    pub fn pid(&self) -> i64 {
        self.activation.pid
    }
    pub fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None)) && self.status != ProcessStatus::Stopped
    }
    pub fn send(&mut self, frame: &Value) -> Result<()> {
        writeln!(self.input, "{}", serde_json::to_string(frame)?)?;
        self.input.flush()?;
        Ok(())
    }
    pub fn begin_exchange(&mut self, frame: &Value) -> Result<()> {
        if self.exchanges > 0 && !self.accepts_threads {
            return Err(KernelError::runtime("This process is already being asked"));
        }
        self.send(frame)?;
        self.exchanges += 1;
        Ok(())
    }
    pub fn end_exchange(&mut self) {
        self.exchanges = self.exchanges.saturating_sub(1);
    }
    pub fn next(&mut self, timeout: Duration) -> Result<Option<Value>> {
        if let Some(frame) = self.buffered.pop_front() {
            return Ok(Some(frame));
        }
        match self.frames.recv_timeout(timeout) {
            Ok(frame) => frame.map(Some),
            Err(RecvTimeoutError::Timeout) => Ok(None),
            Err(RecvTimeoutError::Disconnected) => Ok(Some(json!({"event":"closed"}))),
        }
    }
    /// Only result/error frames belong to a particular exchange. Notifications and
    /// reverse commands must remain dispatchable while another thread is waiting.
    pub fn next_for(
        &mut self,
        thread: &str,
        ping: bool,
        timeout: Duration,
    ) -> Result<Option<Value>> {
        let belongs = |frame: &Value| {
            !matches!(frame["event"].as_str(), Some("result" | "error"))
                || (!ping
                    && frame["thread"]
                        .as_str()
                        .is_none_or(|value| value.is_empty() || value == thread))
        };
        if let Some(index) = self.buffered.iter().position(belongs) {
            return Ok(self.buffered.remove(index));
        }
        let start = Instant::now();
        loop {
            match self
                .frames
                .recv_timeout(timeout.saturating_sub(start.elapsed()))
            {
                Ok(frame) => {
                    let frame = frame?;
                    if belongs(&frame) {
                        return Ok(Some(frame));
                    }
                    self.buffered.push_back(frame);
                }
                Err(RecvTimeoutError::Timeout) => return Ok(None),
                Err(RecvTimeoutError::Disconnected) => return Ok(Some(json!({"event":"closed"}))),
            }
        }
    }
    pub fn open_program(&mut self) -> Result<()> {
        let payload = self.activation.payload()?;
        self.send(&json!({"activation":payload}))?;
        let timeout =
            Duration::from_secs_f64(self.activation.room.policy.startup_timeout_seconds.max(0.));
        let frame = self
            .next(timeout)?
            .ok_or_else(|| KernelError::runtime("This capability's program is not ready"))?;
        if frame["event"] != "ready" {
            return Err(KernelError::runtime(
                frame["error"]
                    .as_str()
                    .unwrap_or("This capability's program is not ready"),
            ));
        }
        self.accepts_threads = frame["threads"] == true;
        self.status = ProcessStatus::Running;
        Ok(())
    }
    pub fn stop(&mut self) -> Result<()> {
        if self.status == ProcessStatus::Stopped {
            return Ok(());
        }
        self.status = ProcessStatus::Stopping;
        let _ = self.send(&json!({"operation":"shutdown"}));
        let limit = self
            .activation
            .room
            .policy
            .graceful_shutdown_timeout_seconds;
        let start = Instant::now();
        while self.child.try_wait()?.is_none() {
            if start.elapsed().as_secs_f64() >= limit.min(2.) {
                self.child.kill()?;
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        let _ = self.child.wait();
        self.status = ProcessStatus::Stopped;
        if let Some(path) = self.secret_copy.take() {
            let _ = std::fs::remove_file(path);
        }
        Ok(())
    }
}
impl Drop for CapabilityProcess {
    fn drop(&mut self) {
        let _ = self.stop();
    }
}
