use super::{
    events::{EventSink, KernelEvent},
    runtime::KernelRuntime,
};
use crate::Result;
use serde_json::{Value, json};
use std::{
    io::{BufRead, Write},
    path::PathBuf,
    sync::{Arc, Mutex, mpsc},
    time::Duration,
};
pub struct JsonlSink {
    write: Mutex<std::io::Stdout>,
}
impl Default for JsonlSink {
    fn default() -> Self {
        Self {
            write: Mutex::new(std::io::stdout()),
        }
    }
}
impl EventSink for JsonlSink {
    fn emit(&self, event: KernelEvent) {
        let mut output = self.write.lock().unwrap();
        if let Ok(text) = serde_json::to_string(&event) {
            let _ = writeln!(output, "{text}");
            let _ = output.flush();
        }
    }
}
pub fn serve(root: PathBuf, cwd: PathBuf) -> Result<()> {
    let mut runtime = KernelRuntime::new(root, cwd, Arc::new(JsonlSink::default()))?;
    runtime.background_services = true;
    runtime.emit("session.started", json!({"cwd":runtime.cwd}), None, "");
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    let mut leaving = false;
    loop {
        runtime.step();
        if leaving && !runtime.drive.busy() {
            break;
        }
        match rx.recv_timeout(Duration::from_millis(20)) {
            Ok(Ok(line)) => {
                if line.trim().is_empty() {
                    continue;
                }
                let request = serde_json::from_str::<Value>(&line);
                let request = request.and_then(|request| {
                    if request.is_object() {
                        Ok(request)
                    } else {
                        Err(serde_json::Error::io(std::io::Error::other(
                            "request must be an object",
                        )))
                    }
                });
                match request {
                    Ok(request) => {
                        let error = if request["command"].as_str().is_none_or(|text| text.trim().is_empty()) {
                            Some("request must include command")
                        } else if request.get("id").is_some_and(|value| !value.is_string()) {
                            Some("request id must be a string")
                        } else { None };
                        if let Some(message) = error {
                            runtime.request_id = request["id"].as_str().unwrap_or("").into();
                            runtime.emit("command.failed", json!({"command":line,"error":{"code":"ValueError","message":message}}), None, "");
                            runtime.request_id.clear();
                        } else {
                            leaving = runtime.command(request["command"].as_str().unwrap(), request["id"].as_str().unwrap_or(""));
                        }
                    }
                    Err(error) => runtime.emit("command.failed", json!({"command":line,"error":{"code":"ValueError","message":error.to_string()}}), None, ""),
                }
            }
            Ok(Err(error)) => return Err(error.into()),
            Err(mpsc::RecvTimeoutError::Disconnected) => leaving = true,
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
    }
    runtime.close();
    runtime.emit("session.closed", json!({}), None, "");
    Ok(())
}
