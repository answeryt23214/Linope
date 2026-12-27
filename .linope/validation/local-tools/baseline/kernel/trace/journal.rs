use crate::communication::events::{EventSink, KernelEvent};
use crate::{KernelError, Object, Result};
use serde_json::{Value, json};
use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{BufRead, BufReader, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

pub fn journal_path(folder: &Path) -> PathBuf {
    folder.join(".linope/log/session.jsonl")
}
pub fn journal_beside(ledger: &Path) -> PathBuf {
    ledger
        .parent()
        .unwrap_or(Path::new("."))
        .join("log/session.jsonl")
}
#[derive(Debug, Clone)]
pub struct Journal {
    pub path: PathBuf,
}
impl Journal {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        Self { path: path.into() }
    }
    pub fn append_context(
        &self,
        mut event: Object,
        context: &super::context::ExecutionContext,
    ) -> Result<()> {
        event.insert("pid".into(), Value::from(context.pid));
        event.insert(
            "instance_id".into(),
            Value::String(context.instance_id.clone()),
        );
        event.insert("task_id".into(), Value::String(context.task_id.clone()));
        event.insert(
            "request_id".into(),
            Value::String(context.request_id.clone()),
        );
        self.append(event)
    }
    pub fn append(&self, event: Object) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut line = Object::new();
        line.insert(
            "time".into(),
            Value::String(crate::resource::memory::runtime::now()),
        );
        line.extend(event);
        let mut file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.path)?;
        writeln!(file, "{}", serde_json::to_string(&line)?)?;
        Ok(())
    }
    pub fn rows(&self) -> Result<Vec<Object>> {
        if !self.path.is_file() {
            return Ok(Vec::new());
        }
        fs::read_to_string(&self.path)?
            .lines()
            .filter(|line| !line.trim().is_empty())
            .map(|line| {
                serde_json::from_str::<Value>(line)?
                    .as_object()
                    .cloned()
                    .ok_or_else(|| KernelError::value("journal row is not an object"))
            })
            .collect()
    }
}

pub fn read(workspace: &Path, target: Option<(i64, &str)>) -> Result<serde_json::Value> {
    let journal = Journal::new(journal_path(workspace));
    if !journal.path.is_file() {
        return Err(KernelError::new("FileNotFoundError", "No turn log yet"));
    }
    let rows: Vec<_> = journal
        .rows()?
        .into_iter()
        .filter(|row| {
            target.is_none_or(|(pid, instance)| {
                row.get("pid").and_then(serde_json::Value::as_i64) == Some(pid)
                    && row.get("instance_id").and_then(serde_json::Value::as_str) == Some(instance)
            })
        })
        .collect();
    if rows.is_empty()
        && let Some((pid, _)) = target
    {
        return Err(KernelError::new(
            "LookupError",
            format!("Turn log has no such pid: {pid}"),
        ));
    }
    Ok(serde_json::json!(rows))
}

pub fn encode_line(event: Object) -> Result<String> {
    let mut line = Object::new();
    line.insert(
        "time".into(),
        Value::String(crate::resource::memory::runtime::now()),
    );
    line.extend(event);
    Ok(serde_json::to_string(&line)?)
}

pub fn read_range(
    path: &Path,
    offset: u64,
    max_bytes: u64,
    max_rows: usize,
) -> Result<(Vec<Object>, u64, bool, bool)> {
    if !path.is_file() {
        return Ok((Vec::new(), offset, false, true));
    }
    let mut file = File::open(path)?;
    file.seek(SeekFrom::Start(offset))?;
    let mut reader = BufReader::new(file);
    let mut rows = Vec::new();
    let mut consumed = 0u64;
    let mut damaged = false;
    loop {
        if rows.len() >= max_rows || consumed >= max_bytes {
            break;
        }
        let mut raw = String::new();
        let n = reader.read_line(&mut raw)?;
        if n == 0 {
            break;
        }
        consumed += n as u64;
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            continue;
        }
        match serde_json::from_str::<Value>(trimmed) {
            Ok(Value::Object(row)) => rows.push(row),
            _ => {
                damaged = true;
                break;
            }
        }
    }
    Ok((rows, offset + consumed, damaged, false))
}

const DEFAULT_VOLUME: u64 = 64 * 1024 * 1024;
const QUEUE_LIMIT: usize = 4096;
const QUEUE_BYTES: usize = 2 * 1024 * 1024;

pub struct DiagnosticLog {
    dir: PathBuf,
    epoch: String,
    volume_limit: u64,
    inner: Mutex<DiagnosticState>,
}
struct DiagnosticState {
    file: Option<File>,
    volume: u32,
    bytes: u64,
    seq: u64,
    queue: VecDeque<Object>,
    queued_bytes: usize,
    dropped: u64,
    last_error: Option<String>,
    paused: bool,
}
impl DiagnosticLog {
    pub fn open(fs_root: &Path, epoch: &str) -> Result<Arc<Self>> {
        Self::open_with_limit(fs_root, epoch, DEFAULT_VOLUME)
    }
    pub fn open_with_limit(fs_root: &Path, epoch: &str, volume_limit: u64) -> Result<Arc<Self>> {
        let dir = crate::file_system::mailbox::diagnostics_dir(fs_root, epoch);
        fs::create_dir_all(&dir)?;
        let log = Arc::new(Self {
            dir,
            epoch: epoch.into(),
            volume_limit: volume_limit.max(256),
            inner: Mutex::new(DiagnosticState {
                file: None,
                volume: 0,
                bytes: 0,
                seq: 0,
                queue: VecDeque::new(),
                queued_bytes: 0,
                dropped: 0,
                last_error: None,
                paused: false,
            }),
        });
        log.record(
            "info",
            "kernel",
            "kernel.started",
            json!({"epoch": epoch}).as_object().unwrap().clone(),
        );
        Ok(log)
    }
    pub fn sink(self: &Arc<Self>) -> DiagnosticSink {
        DiagnosticSink { log: self.clone() }
    }
    pub fn record(&self, level: &str, source: &str, event: &str, mut data: Object) {
        data.insert("level".into(), json!(level));
        data.insert("source".into(), json!(source));
        data.insert("event".into(), json!(event));
        data.insert("epoch".into(), json!(self.epoch));
        self.enqueue(data, matches!(level, "error" | "warn"));
        let _ = self.flush();
    }
    pub fn enqueue(&self, event: Object, critical: bool) {
        let Ok(mut state) = self.inner.lock() else {
            return;
        };
        let size = serde_json::to_string(&event).map(|s| s.len()).unwrap_or(0);
        if state.queue.len() >= QUEUE_LIMIT || state.queued_bytes + size > QUEUE_BYTES {
            if critical {
                if let Some(old) = state.queue.pop_front() {
                    state.queued_bytes = state
                        .queued_bytes
                        .saturating_sub(serde_json::to_string(&old).map(|s| s.len()).unwrap_or(0));
                    state.dropped += 1;
                }
            } else {
                state.dropped += 1;
                return;
            }
        }
        state.queued_bytes += size;
        state.queue.push_back(event);
    }
    pub fn flush(&self) -> Result<()> {
        let mut state = self.inner.lock().expect("diagnostic log poisoned");
        if state.paused {
            return Ok(());
        }
        while let Some(event) = state.queue.pop_front() {
            let size = serde_json::to_string(&event).map(|s| s.len()).unwrap_or(0);
            state.queued_bytes = state.queued_bytes.saturating_sub(size);
            state.seq += 1;
            let mut line = event;
            line.insert("seq".into(), json!(state.seq));
            let encoded = encode_line(line)?;
            if state.file.is_none() || state.bytes + encoded.len() as u64 + 1 > self.volume_limit {
                if let Some(file) = state.file.as_mut() {
                    let _ = file.flush();
                }
                state.volume += 1;
                state.bytes = 0;
                let path = self.volume_path(state.volume);
                if path.exists() {
                    state.last_error = Some("diagnostic volume already exists".into());
                    state.paused = true;
                    return Ok(());
                }
                match OpenOptions::new().create_new(true).append(true).open(&path) {
                    Ok(file) => state.file = Some(file),
                    Err(error) => {
                        state.last_error = Some(error.to_string());
                        state.paused = true;
                        return Ok(());
                    }
                }
            }
            if let Some(file) = state.file.as_mut() {
                if let Err(error) = writeln!(file, "{encoded}") {
                    state.last_error = Some(error.to_string());
                    state.paused = true;
                    return Ok(());
                }
                state.bytes += encoded.len() as u64 + 1;
            }
        }
        Ok(())
    }
    pub fn status(&self) -> Value {
        let state = self.inner.lock().expect("diagnostic log poisoned");
        json!({
            "epoch": self.epoch,
            "volume": state.volume,
            "dropped": state.dropped,
            "queued": state.queue.len(),
            "paused": state.paused,
            "last_error": state.last_error,
        })
    }
    pub fn volumes(&self) -> Result<Vec<PathBuf>> {
        if !self.dir.is_dir() {
            return Ok(Vec::new());
        }
        let mut paths: Vec<_> = fs::read_dir(&self.dir)?
            .filter_map(|entry| entry.ok().map(|e| e.path()))
            .filter(|path| path.extension().is_some_and(|ext| ext == "jsonl"))
            .collect();
        paths.sort();
        Ok(paths)
    }
    fn volume_path(&self, volume: u32) -> PathBuf {
        self.dir.join(format!(
            "{}-{:04}.jsonl",
            crate::file_system::mailbox::safe_key(&self.epoch),
            volume
        ))
    }
}
pub struct DiagnosticSink {
    log: Arc<DiagnosticLog>,
}
impl EventSink for DiagnosticSink {
    fn emit(&self, event: KernelEvent) {
        let mut data = Object::new();
        data.insert("kind".into(), json!(event.kind));
        if let Some(pid) = event.pid {
            data.insert("pid".into(), json!(pid));
        }
        if !event.instance_id.is_empty() {
            data.insert("instance_id".into(), json!(event.instance_id));
        }
        if !event.task_id.is_empty() {
            data.insert("task_id".into(), json!(event.task_id));
        }
        if !event.request_id.is_empty() {
            data.insert("request_id".into(), json!(event.request_id));
        }
        if event.kind == "task.step" {
            if let Some(pc) = event.data.get("pc") {
                data.insert("pc".into(), pc.clone());
            }
            if let Some(state) = event.data.get("state") {
                data.insert("state".into(), state.clone());
            }
        } else if event.kind == "model.slot" {
            for key in ["busy", "busy_cores", "count", "cores"] {
                if let Some(value) = event.data.get(key) {
                    data.insert(key.into(), value.clone());
                }
            }
        } else {
            for (key, value) in event.data {
                if matches!(
                    key.as_str(),
                    "registers" | "text" | "body" | "params" | "result" | "command" | "question"
                ) {
                    continue;
                }
                data.insert(key, value);
            }
        }
        let level = if event.kind.contains("error") || event.kind.contains("fail") {
            "error"
        } else {
            "debug"
        };
        self.log.record(level, "kernel", &event.kind, data);
    }
}

pub fn redact_diagnostic(text: &str, limit: usize) -> (String, bool) {
    let mut out = text.to_string();
    for key in [
        "credential",
        "api_key",
        "token",
        "password",
        "secret",
        "authorization",
    ] {
        let pattern = format!("{key}=");
        if let Some(at) = out.to_ascii_lowercase().find(&pattern) {
            let rest = &out[at + pattern.len()..];
            let end = rest
                .find(|ch: char| ch.is_whitespace())
                .unwrap_or(rest.len());
            out.replace_range(at + pattern.len()..at + pattern.len() + end, "[redacted]");
        }
    }
    if out.len() > limit {
        out.truncate(limit);
        (out, true)
    } else {
        (out, false)
    }
}
