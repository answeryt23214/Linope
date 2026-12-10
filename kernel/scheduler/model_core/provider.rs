use super::model::{ModelCard, ModelDriver, Notice};
use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Command, Stdio},
};
pub struct ProviderDriver {
    pub root: PathBuf,
}
impl ProviderDriver {
    fn request(
        &self,
        request: Value,
        on_notice: Option<Notice>,
        secret: Option<&str>,
    ) -> Result<Value> {
        let mut command = if let Ok(driver) = std::env::var("LINOPE_MODEL_DRIVER") {
            let argv: Vec<String> = serde_json::from_str(&driver)?;
            let (program, args) = argv
                .split_first()
                .ok_or_else(|| KernelError::value("Empty model driver"))?;
            let mut cmd = Command::new(program);
            cmd.args(args);
            cmd
        } else {
            let mut cmd = Command::new(crate::environment::sandbox_vocab::python());
            cmd.args([
                "-u",
                "-m",
                "capability.model.model_runtime.model_main",
                "--kernel-bridge",
            ]);
            cmd
        };
        command
            .current_dir(&self.root)
            .env_clear()
            .envs(std::env::vars().filter(|(name, _)| {
                !crate::environment::identity::sensitive_name(name) || Some(name.as_str()) == secret
            }))
            .env(
                "PYTHONPATH",
                crate::environment::sandbox_vocab::python_path(&self.root),
            )
            .env("PYTHONIOENCODING", "utf-8")
            .env("LINOPE_ROOT", &self.root)
            .env(
                "LINOPE_KERNEL",
                std::env::var_os("LINOPE_KERNEL")
                    .map(std::path::PathBuf::from)
                    .unwrap_or(std::env::current_exe()?),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        crate::environment::compute::hide_window(&mut command);
        let mut child = command.spawn()?;
        let input = child.stdin.take().unwrap();
        {
            let mut input = input;
            writeln!(input, "{request}")?;
        }
        let stderr = child.stderr.take().unwrap();
        let diagnostics = std::thread::spawn(move || {
            for line in BufReader::new(stderr)
                .lines()
                .map_while(std::result::Result::ok)
            {
                eprintln!("{line}");
            }
        });
        let mut result = None;
        for line in BufReader::new(child.stdout.take().unwrap()).lines() {
            let line = line?;
            if line.trim().is_empty() {
                continue;
            }
            let frame: Value = match serde_json::from_str(&line) {
                Ok(v) => v,
                Err(error) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(error.into());
                }
            };
            match frame["event"].as_str() {
                Some("notice") => {
                    if let Some(notice) = &on_notice {
                        notice(frame["notice"].clone());
                    }
                }
                Some("result") => {
                    result = Some(Ok(frame["result"].clone()));
                    break;
                }
                Some("error") => {
                    result = Some(Err(KernelError::new(
                        frame["error_type"].as_str().unwrap_or("RuntimeError"),
                        frame["error"].as_str().unwrap_or("provider_failed"),
                    )));
                    break;
                }
                _ => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(KernelError::runtime("invalid provider frame"));
                }
            }
        }
        let status = child.wait()?;
        let _ = diagnostics.join();
        if !status.success() && result.is_none() {
            return Err(KernelError::runtime("provider_worker_closed"));
        }
        result.unwrap_or_else(|| Err(KernelError::runtime("provider_worker_closed")))
    }
}
impl ModelDriver for ProviderDriver {
    fn resolve_card(
        &self,
        capability: &str,
        changes: &[(String, String)],
        env_file: &str,
    ) -> Result<ModelCard> {
        let value=self.request(json!({"operation":"resolve","capability":capability,"changes":changes,"env_file":env_file}),None,None)?;
        Ok(serde_json::from_value(value)?)
    }
    fn run(&self, card: &ModelCard, body: &Value, on_notice: Option<Notice>) -> Result<Value> {
        self.request(
            json!({"operation":"run","card":card,"body":body}),
            on_notice,
            Some(&card.api_key_env),
        )
    }
}
