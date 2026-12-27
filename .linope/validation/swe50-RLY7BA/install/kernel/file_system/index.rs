//! PID points at the newest instance in the current kernel epoch.

use super::context::StoredRecord;
use super::message::Provenance;
use super::paths::index_path;
use crate::scheduler::memory_space::ContextRef;
use crate::trace::context::CallLink;
use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{collections::BTreeMap, fs, path::PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IndexedRequest {
    pub pid: i64,
    pub instance_id: String,
    pub kernel_epoch: String,
    pub task_ids: Vec<String>,
    pub request_id: String,
    pub status: String,
    pub archive: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub caller: Option<CallLink>,
    #[serde(default)]
    pub reads: Vec<ContextRef>,
    #[serde(default)]
    pub calls: Vec<CallLink>,
    pub order: u64,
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
    #[serde(default)]
    pub reused: bool,
    #[serde(default)]
    pub user_wait_ended: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IndexedMessage {
    pub id: String,
    pub pid: i64,
    pub instance_id: String,
    pub kernel_epoch: String,
    pub request_id: String,
    pub task_id: String,
    pub method: String,
    pub role: String,
    pub capability: String,
    pub producer_kind: String,
    pub revision: String,
    pub status: String,
    pub relative: String,
    pub order: u64,
    #[serde(default)]
    pub depends_on: Vec<Provenance>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ContextIndex {
    pub path: PathBuf,
    #[serde(default)]
    pub next_order: u64,
    #[serde(default)]
    pub requests: Vec<IndexedRequest>,
    #[serde(default)]
    pub messages: Vec<IndexedMessage>,
}

impl ContextIndex {
    pub fn load(path: PathBuf) -> Result<Self> {
        if !path.is_file() {
            return Ok(Self {
                path,
                next_order: 0,
                requests: Vec::new(),
                messages: Vec::new(),
            });
        }
        let mut index: Self = serde_json::from_str(&fs::read_to_string(&path)?)
            .map_err(|error| KernelError::value(error.to_string()))?;
        index.path = path;
        for row in &mut index.requests {
            for r in &mut row.reads {
                r.content = String::new();
            }
        }
        Ok(index)
    }
    pub fn open(root: &std::path::Path) -> Result<Self> {
        Self::load(index_path(root))
    }
    pub fn save(&self) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)?;
        }
        let tmp = self.path.with_extension("json.tmp");
        fs::write(&tmp, serde_json::to_string_pretty(self)?)?;
        fs::rename(&tmp, &self.path)?;
        Ok(())
    }
    pub fn upsert(&mut self, mut record: IndexedRequest) {
        if let Some(found) = self.requests.iter_mut().find(|item| {
            item.kernel_epoch == record.kernel_epoch
                && item.instance_id == record.instance_id
                && item.request_id == record.request_id
        }) {
            record.order = found.order;
            *found = record;
            return;
        }
        self.next_order += 1;
        record.order = self.next_order;
        self.requests.push(record);
    }
    pub fn latest_instance(&self, epoch: &str, pid: i64) -> Option<&IndexedRequest> {
        self.requests
            .iter()
            .filter(|item| item.kernel_epoch == epoch && item.pid == pid)
            .max_by_key(|item| item.order)
    }
    pub fn search(
        &self,
        epoch: &str,
        pid: i64,
        instance_id: Option<&str>,
        task_id: Option<&str>,
        request_id: Option<&str>,
        include_history: bool,
    ) -> Vec<IndexedRequest> {
        let mut rows: Vec<IndexedRequest> = if let Some(instance_id) =
            instance_id.filter(|v| !v.is_empty())
        {
            self.requests
                .iter()
                .filter(|item| {
                    item.pid == pid
                        && item.instance_id == instance_id
                        && (include_history || item.kernel_epoch == epoch)
                })
                .cloned()
                .collect()
        } else if include_history {
            self.requests
                .iter()
                .filter(|item| item.pid == pid)
                .cloned()
                .collect()
        } else {
            let Some(latest) = self.latest_instance(epoch, pid) else {
                return Vec::new();
            };
            let instance = latest.instance_id.clone();
            self.requests
                .iter()
                .filter(|item| {
                    item.pid == pid && item.instance_id == instance && item.kernel_epoch == epoch
                })
                .cloned()
                .collect()
        };
        // Apply the epoch boundary to every lookup, including exact instances.
        // Only an explicit administrator history request may span epochs.
        if !include_history {
            rows.retain(|item| item.kernel_epoch == epoch);
        }
        if let Some(task_id) = task_id.filter(|v| !v.is_empty()) {
            rows.retain(|item| item.task_ids.iter().any(|task| task == task_id));
        }
        if let Some(request_id) = request_id.filter(|v| !v.is_empty()) {
            rows.retain(|item| item.request_id == request_id);
        }
        rows.sort_by_key(|item| item.order);
        rows
    }
    pub fn find_request(
        &self,
        epoch: &str,
        request_id: &str,
        include_history: bool,
    ) -> Vec<IndexedRequest> {
        let mut rows: Vec<_> = self
            .requests
            .iter()
            .filter(|item| item.request_id == request_id || item.root_request_id == request_id)
            .filter(|item| include_history || item.kernel_epoch == epoch)
            .cloned()
            .collect();
        rows.sort_by_key(|item| item.order);
        rows
    }
    pub fn note_message(&mut self, record: &StoredRecord) {
        let role = if record.message.error.is_some() {
            "error"
        } else if record.message.method.is_some() {
            "request"
        } else {
            "result"
        };
        let row = IndexedMessage {
            id: record.id.clone(),
            pid: record.message.pid.unwrap_or(record.producer.pid),
            instance_id: record.producer.instance_id.clone(),
            kernel_epoch: record.message.kernel_epoch.clone(),
            request_id: record.producer.request_id.clone(),
            task_id: record.message.task_id.clone(),
            method: record.message.method.clone().unwrap_or_default(),
            role: role.into(),
            capability: record.producer.capability.clone(),
            producer_kind: record.producer.kind.clone(),
            revision: record.revision.clone(),
            status: record.status.clone(),
            relative: record.relative.clone(),
            order: 0,
            depends_on: record.depends_on.clone(),
        };
        self.upsert_message(row);
    }
    pub(crate) fn upsert_message(&mut self, mut row: IndexedMessage) {
        if let Some(found) = self.messages.iter_mut().find(|item| item.id == row.id) {
            row.order = found.order;
            *found = row;
            return;
        }
        self.next_order += 1;
        row.order = self.next_order;
        self.messages.push(row);
    }
}

pub fn group_search(rows: &[IndexedRequest]) -> Value {
    let mut groups: BTreeMap<(&str, &str), Vec<&IndexedRequest>> = BTreeMap::new();
    for row in rows {
        groups
            .entry((&row.kernel_epoch, &row.instance_id))
            .or_default()
            .push(row);
    }
    let instances = groups
        .into_iter()
        .map(|((_,instance_id), items)| {
            json!({
                "instance_id": instance_id,
                "pid": items.first().map(|item| item.pid).unwrap_or(0),
                "kernel_epoch": items.first().map(|item| item.kernel_epoch.clone()).unwrap_or_default(),
                "requests": items.into_iter().map(request_view).collect::<Vec<_>>(),
            })
        })
        .collect::<Vec<_>>();
    json!({ "instances": instances })
}

fn request_view(item: &IndexedRequest) -> Value {
    json!({
        "request_id": item.request_id,
        "task_ids": item.task_ids,
        "status": item.status,
        "archive": item.archive,
        "caller": item.caller,
        "reads": item.reads.iter().map(|item| json!({
            "resource_id": item.resource_id,
            "real_record_id": item.real_record_id,
            "version": item.version,
            "address": item.address,
        })).collect::<Vec<_>>(),
        "calls": item.calls,
        "started_at": item.started_at,
        "dispatched_at": item.dispatched_at,
        "finished_at": item.finished_at,
        "wait_ms": item.wait_ms,
        "rtt_ms": item.rtt_ms,
        "duration_ms": item.duration_ms,
        "input_record_id": item.input_record_id,
        "output_record_id": item.output_record_id,
        "root_request_id": item.root_request_id,
        "reply_status": item.reply_status,
        "business_status": item.business_status,
        "reused": item.reused,
        "user_wait_ended": item.user_wait_ended,
    })
}

impl IndexedRequest {
    pub fn from_sealed(sealed: &super::context::SealedContext, archive: &str) -> Self {
        Self {
            pid: sealed.pid,
            instance_id: sealed.instance_id.clone(),
            kernel_epoch: sealed.kernel_epoch.clone(),
            task_ids: sealed.task_ids.clone(),
            request_id: sealed.request_id.clone(),
            status: sealed.status.clone(),
            archive: archive.into(),
            caller: sealed.caller.clone(),
            reads: sealed
                .reads
                .iter()
                .map(|r| crate::scheduler::memory_space::ContextRef {
                    content: String::new(),
                    ..r.clone()
                })
                .collect(),
            calls: sealed.calls.clone(),
            order: 0,
            started_at: sealed.started_at.clone(),
            dispatched_at: sealed.dispatched_at.clone(),
            finished_at: sealed.finished_at.clone(),
            wait_ms: sealed.wait_ms,
            rtt_ms: sealed.rtt_ms,
            duration_ms: sealed.duration_ms,
            input_record_id: sealed.input_record_id.clone(),
            output_record_id: sealed.output_record_id.clone(),
            root_request_id: sealed.root_request_id.clone(),
            reply_status: sealed.reply_status.clone(),
            business_status: sealed.business_status.clone(),
            reused: sealed.reused,
            user_wait_ended: sealed.user_wait_ended,
        }
    }
}
