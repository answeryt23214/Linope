//! Live context for one instance and request, sealed before Git sees it.

use super::message::{FileMessage, Provenance, decode_message};
use super::paths::{live_dir, records_dir, safe_key};
use crate::scheduler::memory_space::ContextRef;
use crate::trace::context::{CallLink, ExecutionContext};
use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SealedContext {
    pub pid: i64,
    pub instance_id: String,
    pub kernel_epoch: String,
    pub task_ids: Vec<String>,
    pub request_id: String,
    pub status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub caller: Option<CallLink>,
    pub input: Value,
    pub reads: Vec<ContextRef>,
    pub calls: Vec<CallLink>,
    pub output: Value,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub started_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dispatched_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wait_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rtt_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub duration_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub input_record_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub output_record_id: Option<String>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub root_request_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub reply_status: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub business_status: String,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub reused: bool,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub user_wait_ended: bool,
}

impl SealedContext {
    pub fn from_execution(context: &ExecutionContext, input: Value) -> Self {
        Self {
            pid: context.pid,
            instance_id: context.instance_id.clone(),
            kernel_epoch: context.kernel_epoch.clone(),
            task_ids: vec![context.task_id.clone()],
            request_id: context.request_id.clone(),
            status: "running".into(),
            caller: context.caller.clone(),
            input,
            reads: Vec::new(),
            calls: Vec::new(),
            output: Value::Null,
            started_at: None,
            dispatched_at: None,
            finished_at: None,
            wait_ms: None,
            rtt_ms: None,
            duration_ms: None,
            input_record_id: None,
            output_record_id: None,
            root_request_id: String::new(),
            reply_status: String::new(),
            business_status: String::new(),
            reused: false,
            user_wait_ended: false,
        }
    }
}

pub fn note_reads(sealed: &mut SealedContext, reads: Vec<ContextRef>) {
    sealed.reads.extend(reads);
}

pub fn finish(sealed: &mut SealedContext, task_id: &str, status: &str, output: Value) {
    sealed.status = status.into();
    sealed.output = output;
    if !sealed.task_ids.iter().any(|task| task == task_id) {
        sealed.task_ids.push(task_id.into());
    }
}

pub fn seal(root: &Path, sealed: &SealedContext) -> Result<std::path::PathBuf> {
    if safe_key(&sealed.instance_id).contains("..") || safe_key(&sealed.request_id).contains("..") {
        return Err(KernelError::value("The archive key is not a file name"));
    }
    let dir = live_dir(root, &sealed.instance_id, &sealed.request_id);
    fs::create_dir_all(&dir)?;
    let path = dir.join("manifest.json");
    let tmp = dir.join("manifest.json.tmp");
    fs::write(&tmp, serde_json::to_string_pretty(sealed)?)?;
    fs::rename(&tmp, &path)?;
    Ok(path)
}

pub fn manifest_body(sealed: &SealedContext) -> Value {
    json!({
        "pid": sealed.pid,
        "instance_id": sealed.instance_id,
        "kernel_epoch": sealed.kernel_epoch,
        "task_ids": sealed.task_ids,
        "request_id": sealed.request_id,
        "status": sealed.status,
        "caller": sealed.caller,
        "input": sealed.input,
        "reads": sealed.reads,
        "calls": sealed.calls,
        "output": sealed.output,
        "started_at": sealed.started_at,
        "dispatched_at": sealed.dispatched_at,
        "finished_at": sealed.finished_at,
        "wait_ms": sealed.wait_ms,
        "rtt_ms": sealed.rtt_ms,
        "duration_ms": sealed.duration_ms,
        "input_record_id": sealed.input_record_id,
        "output_record_id": sealed.output_record_id,
        "root_request_id": sealed.root_request_id,
        "reply_status": sealed.reply_status,
        "business_status": sealed.business_status,
        "reused": sealed.reused,
        "user_wait_ended": sealed.user_wait_ended,
    })
}

pub fn classify_business(output: &Value) -> &'static str {
    if output.is_null() {
        return "unknown";
    }
    if let Some(text) = output.as_str() {
        if let Ok(parsed) = serde_json::from_str::<Value>(text) {
            return classify_business(&parsed);
        }
        return "unknown";
    }
    if output.get("ok") == Some(&Value::Bool(false))
        || output.get("completed") == Some(&Value::Bool(false))
        || output.get("success") == Some(&Value::Bool(false))
        || output.get("error").is_some()
    {
        return "failed";
    }
    if output.get("completed") == Some(&Value::Bool(true))
        && let Some(inner) = output.get("result")
    {
        let nested = classify_business(inner);
        if nested != "unknown" {
            return nested;
        }
    }
    if output.get("ok") == Some(&Value::Bool(true))
        || output.get("completed") == Some(&Value::Bool(true))
        || output.get("success") == Some(&Value::Bool(true))
    {
        return "ok";
    }
    "unknown"
}

pub const INLINE_BODY_LIMIT: usize = 8192;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoredRecord {
    pub id: String,
    pub message: FileMessage,
    pub producer: Provenance,
    pub depends_on: Vec<Provenance>,
    pub status: String,
    pub revision: String,
    pub relative: String,
}

pub fn spill_body(root: &Path, message: &mut FileMessage) -> Result<()> {
    let snapshot = message.encode()?;
    if snapshot.len() <= INLINE_BODY_LIMIT {
        return Ok(());
    }
    let hash = sha256(snapshot.as_bytes());
    let dir = records_dir(root).join("bodies");
    fs::create_dir_all(&dir)?;
    write_atomic(&dir.join(format!("{hash}.json")), &snapshot)?;
    message.body_ref = Some(hash.clone());
    if message.result.is_some() {
        message.result = Some(json!({"body_ref": hash}));
    } else {
        message.params = json!({"body_ref": hash});
    }
    Ok(())
}

pub fn materialize(root: &Path, message: &FileMessage) -> Result<FileMessage> {
    let Some(hash) = &message.body_ref else {
        return Ok(message.clone());
    };
    let path = records_dir(root)
        .join("bodies")
        .join(format!("{hash}.json"));
    if !path.is_file() {
        return Ok(message.clone());
    }
    let mut full = decode_message(&fs::read_to_string(path)?)?;
    full.revision = message.revision.clone();
    full.producer = message.producer.clone();
    full.depends_on = message.depends_on.clone();
    full.body_ref = message.body_ref.clone();
    Ok(full)
}

pub fn write_stored(root: &Path, record: &StoredRecord) -> Result<PathBuf> {
    let path = records_dir(root).join(&record.relative);
    write_atomic(&path, &serde_json::to_string_pretty(record)?)?;
    Ok(path)
}

pub fn read_stored(path: &Path) -> Result<StoredRecord> {
    let record: StoredRecord = serde_json::from_str(&fs::read_to_string(path)?)
        .map_err(|error| KernelError::value(error.to_string()))?;
    Ok(record)
}

/// Results already owned by an active tool call. No scheduler state or
/// completion decisions live here.
#[derive(Default)]
pub(crate) struct PendingWrites {
    pub records: Vec<StoredRecord>,
    pub requests: Vec<SealedContext>,
}

/// The directory rename is the publication point for both HTTP and recovery.
/// Only the catalog exposes live manifests. The receipt lets recovery rebuild
/// that catalog even if the kernel stopped immediately after the rename.
pub(crate) fn publish(root: &Path, writes: &mut PendingWrites) -> Result<()> {
    let name = format!("batch_{}", crate::resource::lease::random_hex(8));
    let staging = root.join("runtime").join(&name);
    let dir = records_dir(&staging).join(&name);
    fs::create_dir_all(&dir)?;
    let result = (|| {
        for (order, record) in writes.records.iter_mut().enumerate() {
            spill_body(root, &mut record.message)?;
            record.relative = format!("{name}/{order:08}/{}.json", record.id);
            write_stored(&staging, record)?;
        }
        let mut manifests = Vec::new();
        for sealed in &writes.requests {
            seal(root, sealed)?;
            manifests.push((
                &sealed.kernel_epoch,
                &sealed.instance_id,
                &sealed.request_id,
            ));
        }
        fs::write(dir.join(".batch"), serde_json::to_vec(&manifests)?)?;
        fs::create_dir_all(records_dir(root))?;
        fs::rename(&dir, records_dir(root).join(&name))?;
        Ok(())
    })();
    let _ = fs::remove_dir_all(staging);
    result
}

pub(crate) fn read_manifest(
    root: &Path,
    epoch: &str,
    instance: &str,
    request: &str,
) -> Result<SealedContext> {
    let path = live_dir(root, instance, request).join("manifest.json");
    let sealed: SealedContext = serde_json::from_slice(&fs::read(path)?)?;
    if sealed.kernel_epoch != epoch
        || sealed.instance_id != instance
        || sealed.request_id != request
    {
        return Err(KernelError::value("Archive manifest identity mismatch"));
    }
    Ok(sealed)
}

/// Skip previously indexed files by name. This avoids decoding the full history
/// at startup. Only published directories can contain new records.
pub(crate) fn records_to_index(
    root: &Path,
    known: &std::collections::BTreeSet<&str>,
) -> Result<Vec<StoredRecord>> {
    let mut found = Vec::new();
    let dir = records_dir(root);
    if dir.is_dir() {
        walk_records(&dir, &dir, known, &mut found)?;
    }
    found.sort_by(|a, b| a.relative.cmp(&b.relative));
    Ok(found)
}

fn walk_records(
    root: &Path,
    dir: &Path,
    known: &std::collections::BTreeSet<&str>,
    found: &mut Vec<StoredRecord>,
) -> Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let path = entry.path();
        let kind = entry.file_type()?;
        if kind.is_dir() {
            if entry.file_name() != "bodies" {
                walk_records(root, &path, known, found)?;
            }
        } else if kind.is_file()
            && path.extension().is_some_and(|ext| ext == "json")
            && let Some(id) = path.file_stem().and_then(|s| s.to_str())
            && !known.contains(id)
            && let Ok(record) = read_stored(&path)
            && record.id == id
            && root.join(&record.relative) == path
        {
            found.push(record);
        }
    }
    Ok(())
}

pub fn record_relative(instance_id: &str, request_id: &str, id: &str) -> String {
    format!(
        "{}/{}/{id}.json",
        safe_key(instance_id),
        safe_key(request_id)
    )
}

fn sha256(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn write_atomic(path: &Path, text: &str) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, text)?;
    fs::rename(&tmp, path)?;
    Ok(())
}
