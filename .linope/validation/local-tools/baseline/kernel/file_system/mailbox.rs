//! Atomic JSON mailboxes. Consumers read only renamed files.

use super::message::{FileMessage, decode_message};
use crate::{
    KernelError, Result,
    communication::channel::{Channel, ServiceChannel},
};
use serde_json::Value;
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

pub const BUSINESS_QUEUE: usize = 32;
const STREAM_WINDOW: Duration = Duration::from_millis(50);
static SEQ: AtomicU64 = AtomicU64::new(1);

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
pub fn runtime_dir(root: &Path, epoch: &str) -> PathBuf {
    root.join("runtime").join(safe_key(epoch))
}
pub fn ingress_dir(root: &Path, epoch: &str) -> PathBuf {
    runtime_dir(root, epoch).join("ingress")
}
pub fn replies_dir(root: &Path, epoch: &str, client_key: &str) -> PathBuf {
    runtime_dir(root, epoch)
        .join("replies")
        .join(safe_key(client_key))
}
pub fn session_dir(root: &Path, epoch: &str, connection_id: &str, incoming: bool) -> PathBuf {
    runtime_dir(root, epoch)
        .join("sessions")
        .join(safe_key(connection_id))
        .join(if incoming { "to_kernel" } else { "from_kernel" })
}
pub fn boot_path(root: &Path, epoch: &str, credential: &str) -> PathBuf {
    runtime_dir(root, epoch)
        .join("boot")
        .join(format!("{}.json", safe_key(credential)))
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
pub fn model_calls_dir(root: &Path, epoch: &str) -> PathBuf {
    runtime_dir(root, epoch).join("model-calls")
}
pub fn model_results_dir(root: &Path, epoch: &str) -> PathBuf {
    runtime_dir(root, epoch).join("model-results")
}
pub fn diagnostics_dir(root: &Path, epoch: &str) -> PathBuf {
    root.join("diagnostics").join(safe_key(epoch))
}
pub fn diagnostic_inbox(root: &Path, epoch: &str, connection_id: &str) -> PathBuf {
    session_dir(root, epoch, connection_id, true).join("diagnostics")
}

fn next_name() -> String {
    let n = SEQ.fetch_add(1, Ordering::Relaxed);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    format!("{nanos:020}-{n:06}")
}

pub fn business_waiting(dir: &Path) -> Result<usize> {
    if !dir.is_dir() {
        return Ok(0);
    }
    let mut count = 0;
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if !name.ends_with(".json") {
            continue;
        }
        let text = fs::read_to_string(entry.path())?;
        if let Ok(message) = decode_message(&text)
            && !message.is_control()
        {
            count += 1;
        }
    }
    Ok(count)
}

pub fn post(dir: &Path, message: &FileMessage) -> Result<String> {
    fs::create_dir_all(dir)?;
    if message.method.as_deref() == Some("stream.delta")
        && let Some(name) = merge_stream(dir, message)?
    {
        return Ok(name);
    }
    if !message.is_control() && business_waiting(dir)? >= BUSINESS_QUEUE {
        return Err(KernelError::runtime(
            "The connection cannot accept another write",
        ));
    }
    let name = format!("{}.json", next_name());
    let final_path = dir.join(&name);
    let tmp = dir.join(format!("{name}.tmp"));
    {
        let mut file = fs::File::create(&tmp)?;
        file.write_all(message.encode()?.as_bytes())?;
        file.sync_all()?;
    }
    fs::rename(&tmp, &final_path)?;
    Ok(name)
}

fn merge_stream(dir: &Path, message: &FileMessage) -> Result<Option<String>> {
    let Some(name) = newest_json(dir)? else {
        return Ok(None);
    };
    let path = dir.join(&name);
    let modified = fs::metadata(&path)?
        .modified()
        .unwrap_or(SystemTime::UNIX_EPOCH);
    if modified.elapsed().unwrap_or(STREAM_WINDOW) > STREAM_WINDOW {
        return Ok(None);
    }
    let mut previous = decode_message(&fs::read_to_string(&path)?)?;
    if previous.method.as_deref() != Some("stream.delta")
        || previous.request_id != message.request_id
    {
        return Ok(None);
    }
    let left = previous.params["text"].as_str().unwrap_or("");
    let right = message.params["text"].as_str().unwrap_or("");
    previous.params["text"] = Value::String(format!("{left}{right}"));
    let tmp = dir.join(format!("{name}.tmp"));
    {
        let mut file = fs::File::create(&tmp)?;
        file.write_all(previous.encode()?.as_bytes())?;
        file.sync_all()?;
    }
    fs::rename(&tmp, &path)?;
    Ok(Some(name))
}

fn newest_json(dir: &Path) -> Result<Option<String>> {
    if !dir.is_dir() {
        return Ok(None);
    }
    let mut names = Vec::new();
    for entry in fs::read_dir(dir)? {
        let name = entry?.file_name().to_string_lossy().into_owned();
        if name.ends_with(".json") {
            names.push(name);
        }
    }
    names.sort();
    Ok(names.pop())
}

pub enum Polled {
    Message(String, Box<FileMessage>),
    Damaged(String, String),
}

pub fn poll(dir: &Path) -> Result<Vec<Polled>> {
    if !dir.is_dir() {
        return Ok(Vec::new());
    }
    let mut names = Vec::new();
    for entry in fs::read_dir(dir)? {
        let name = entry?.file_name().to_string_lossy().into_owned();
        if name.ends_with(".json") && !name.ends_with(".tmp") {
            names.push(name);
        }
    }
    names.sort();
    let mut out = Vec::new();
    for name in names {
        let path = dir.join(&name);
        match fs::read_to_string(&path) {
            Ok(text) => match decode_message(&text) {
                Ok(message) => out.push(Polled::Message(name, Box::new(message))),
                Err(error) => {
                    let _ = fs::rename(&path, dir.join(format!("{name}.bad")));
                    out.push(Polled::Damaged(name, error.message));
                }
            },
            Err(error) => out.push(Polled::Damaged(name, error.to_string())),
        }
    }
    Ok(out)
}

pub fn consume(dir: &Path, name: &str) -> Result<()> {
    // Queue copies only. The canonical record under records/ stays after delivery.
    if dir.ends_with("records") || dir.components().any(|part| part.as_os_str() == "records") {
        return Err(KernelError::value(
            "The mailbox cannot delete a canonical context record",
        ));
    }
    match fs::remove_file(dir.join(name)) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(e.into()),
    }
}

pub fn write_boot(root: &Path, epoch: &str, credential: &str, fs_root: &Path) -> Result<PathBuf> {
    let path = boot_path(root, epoch, credential);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let body = serde_json::json!({
        "transport": "file_system",
        "credential": credential,
        "root": fs_root,
        "epoch": epoch,
    });
    let tmp = path.with_extension("json.tmp");
    {
        let mut file = fs::File::create(&tmp)?;
        file.write_all(body.to_string().as_bytes())?;
        file.sync_all()?;
    }
    fs::rename(&tmp, &path)?;
    Ok(path)
}

pub fn post_model_call(root: &Path, epoch: &str, request_id: &str, params: &Value) -> Result<()> {
    let mut message = FileMessage::request(
        Value::String(request_id.into()),
        "model.run",
        params.clone(),
    );
    message.request_id = request_id.into();
    message.params["transport"] = Value::String("file_system".into());
    post(&model_calls_dir(root, epoch), &message)?;
    Ok(())
}

pub fn wait_model_result(
    root: &Path,
    epoch: &str,
    request_id: &str,
    timeout: Duration,
) -> Result<Value> {
    let dir = model_results_dir(root, epoch);
    let start = std::time::Instant::now();
    while start.elapsed() < timeout {
        for item in poll(&dir)? {
            if let Polled::Message(name, message) = item {
                let matches = message.request_id == request_id
                    || message.id.as_ref().and_then(Value::as_str) == Some(request_id);
                if !matches {
                    continue;
                }
                consume(&dir, &name)?;
                if let Some(error) = message.error {
                    return Err(KernelError::runtime(error.message));
                }
                return Ok(message.result.unwrap_or(Value::Null));
            }
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    Err(KernelError::runtime("The model call timed out"))
}

pub fn complete_model_call(
    root: &Path,
    epoch: &str,
    request_id: &str,
    result: Result<Value>,
) -> Result<()> {
    let message = match result {
        Ok(value) => {
            let mut message = FileMessage::success(Some(Value::String(request_id.into())), value);
            message.request_id = request_id.into();
            message
        }
        Err(error) => {
            let mut message = FileMessage::failure(
                Some(Value::String(request_id.into())),
                -32000,
                error.message,
            );
            message.request_id = request_id.into();
            message
        }
    };
    post(&model_results_dir(root, epoch), &message)?;
    Ok(())
}

pub struct FileChannel {
    pub root: PathBuf,
    pub epoch: String,
    pub by_pid: std::collections::BTreeMap<String, String>,
}

impl Channel for FileChannel {
    fn send(&mut self, to: &str, message: Value, sender: &str) -> Result<String> {
        let connection = self.by_pid.get(to).cloned().ok_or_else(|| {
            KernelError::new("LookupError", format!("No such open process: {to}"))
        })?;
        let request_id = message["call_id"]
            .as_str()
            .or_else(|| message["request_id"].as_str())
            .unwrap_or("")
            .to_string();
        let method = message["method"].as_str().unwrap_or("tool").to_string();
        let mut file = FileMessage::request(Value::String(request_id.clone()), &method, message);
        file.request_id = request_id.clone();
        file.kernel_epoch = self.epoch.clone();
        file.instance_id = sender.into();
        post(
            &session_dir(&self.root, &self.epoch, &connection, false),
            &file,
        )?;
        Ok(request_id)
    }
    fn receive(&mut self, me: &str, _after: u64) -> Result<Vec<Value>> {
        let connection = self.by_pid.get(me).map(String::as_str).unwrap_or(me);
        let mut values = Vec::new();
        for item in poll(&session_dir(&self.root, &self.epoch, connection, true))? {
            if let Polled::Message(_, message) = item {
                values.push(serde_json::to_value(message)?);
            }
        }
        Ok(values)
    }
    fn close(&mut self) -> Result<()> {
        Ok(())
    }
}

impl ServiceChannel for FileChannel {
    fn publish(&mut self, topic: &str, message: Value, sender: &str) -> Result<()> {
        let mut body = message;
        if !body.is_object() {
            body = serde_json::json!({"payload": body});
        }
        body["topic"] = Value::String(topic.into());
        body["method"] = Value::String("event".into());
        self.send(sender, body, sender)?;
        Ok(())
    }
}

pub struct FileClient {
    root: PathBuf,
    epoch: String,
    client_key: String,
    session: Option<String>,
    next_id: u64,
}

impl FileClient {
    pub fn open(workspace: &Path) -> Result<Self> {
        let text = fs::read_to_string(workspace.join(".linope/kernel.json"))
            .map_err(|_| KernelError::runtime("The workspace kernel is not running"))?;
        let value: Value = serde_json::from_str(&text)?;
        if value["transport"] != "file_system" || value["protocol"] != super::message::PROTOCOL {
            return Err(KernelError::value("Unsupported protocol version"));
        }
        let pid = value["pid"].as_i64().unwrap_or(0);
        if !crate::process::process_manager::liveness::process_matches(pid, "") {
            return Err(KernelError::runtime("The workspace kernel is not running"));
        }
        let epoch = value["epoch"]
            .as_str()
            .filter(|s| !s.is_empty() && safe_key(s) == *s)
            .ok_or_else(|| KernelError::value("Invalid kernel epoch"))?
            .to_string();
        let root = root_for(workspace);
        if value["root"].as_str().map(Path::new) != Some(root.as_path()) {
            return Err(KernelError::permission("Unexpected workspace mailbox"));
        }
        Ok(Self {
            root,
            epoch,
            client_key: format!("admin{}", crate::resource::lease::random_hex(12)),
            session: None,
            next_id: 1,
        })
    }
    pub(crate) fn epoch(&self) -> &str {
        &self.epoch
    }
    pub(crate) fn close(&mut self) {
        if let Some(session) = self.session.take() {
            let mut msg = FileMessage::request(Value::Null, "session.close", serde_json::json!({}));
            msg.id = None;
            msg.kernel_epoch = self.epoch.clone();
            let _ = post(&session_dir(&self.root, &self.epoch, &session, true), &msg);
        }
    }
    pub fn call(&mut self, method: &str, mut params: Value) -> Result<Value> {
        if !params.is_object() {
            params = serde_json::json!({});
        }
        let id = self.next_id;
        self.next_id += 1;
        if self.session.is_none() {
            params["client_key"] = Value::String(self.client_key.clone());
        }
        let mut message = FileMessage::request(serde_json::json!(id), method, params);
        message.kernel_epoch = self.epoch.clone();
        let dir = if let Some(session) = &self.session {
            session_dir(&self.root, &self.epoch, session, true)
        } else {
            ingress_dir(&self.root, &self.epoch)
        };
        post(&dir, &message)?;
        let reply_dir = if let Some(session) = &self.session {
            session_dir(&self.root, &self.epoch, session, false)
        } else {
            replies_dir(&self.root, &self.epoch, &self.client_key)
        };
        let start = std::time::Instant::now();
        let args = message.params["argv"].as_array();
        let long_call = method == "command.execute"
            && args.is_some_and(|a| {
                a.first().is_some_and(|v| v == "ask")
                    || a.first().is_some_and(|v| v == "load")
                        && a.get(1).is_some_and(|v| v != "env")
                    || a.first().is_some_and(|v| v == "service")
                        && a.get(1).is_some_and(|v| v == "load")
                    || a.first().is_some_and(|v| v == "model")
                        && a.get(1).is_some_and(|v| v == "run")
            });
        let timeout = if long_call {
            Duration::from_secs(330)
        } else if method == "command.execute" {
            Duration::from_secs(30)
        } else {
            Duration::from_secs(8)
        };
        while start.elapsed() < timeout {
            for item in poll(&reply_dir)? {
                let Polled::Message(name, reply) = item else {
                    continue;
                };
                if reply.id.as_ref().and_then(Value::as_u64) != Some(id)
                    && reply.id.as_ref().and_then(Value::as_i64) != Some(id as i64)
                {
                    continue;
                }
                consume(&reply_dir, &name)?;
                if let Some(error) = reply.error {
                    return Err(KernelError::runtime(error.message));
                }
                let result = reply.result.unwrap_or(Value::Null);
                if self.session.is_none()
                    && let Some(connection) = result["connection_id"].as_str()
                {
                    self.session = Some(connection.to_string());
                }
                return Ok(result);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        Err(KernelError::runtime("The file call timed out"))
    }
}
