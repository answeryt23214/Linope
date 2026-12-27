//! JSON-RPC envelopes shared by live sessions and the archive.

use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;

// Budget the in-memory payload without serializing a second copy on the dispatch thread.
pub(crate) fn payload_bytes(value: &Value) -> usize {
    std::mem::size_of::<Value>()
        + match value {
            Value::String(s) => s.len(),
            Value::Array(v) => v.iter().map(payload_bytes).sum(),
            Value::Object(m) => m.iter().map(|(k, v)| k.len() + payload_bytes(v)).sum(),
            _ => 0,
        }
}

pub const PROTOCOL: u64 = 2;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Default)]
pub struct Provenance {
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub kind: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub capability: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub instance_id: String,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub pid: i64,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub request_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub revision: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub policy: String,
}

fn is_zero(value: &i64) -> bool {
    *value == 0
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FileError {
    pub code: i64,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct FileMessage {
    pub jsonrpc: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub method: Option<String>,
    #[serde(default)]
    pub params: Value,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[serde(deserialize_with = "present_result")]
    pub result: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<FileError>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub kernel_epoch: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pid: Option<i64>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub instance_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub task_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub request_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub producer: Option<Provenance>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub depends_on: Vec<Provenance>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub revision: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub body_ref: Option<String>,
}

// An explicit JSON null is a successful response, unlike a missing result.
fn present_result<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Value>, D::Error> {
    Value::deserialize(d).map(Some)
}
impl FileMessage {
    pub fn request(id: Value, method: &str, params: Value) -> Self {
        Self {
            jsonrpc: "2.0".into(),
            id: Some(id),
            method: Some(method.into()),
            params,
            result: None,
            error: None,
            kernel_epoch: String::new(),
            pid: None,
            instance_id: String::new(),
            task_id: String::new(),
            request_id: String::new(),
            producer: None,
            depends_on: Vec::new(),
            revision: String::new(),
            body_ref: None,
        }
    }
    pub fn success(id: Option<Value>, result: Value) -> Self {
        Self {
            jsonrpc: "2.0".into(),
            id,
            method: None,
            params: Value::Null,
            result: Some(result),
            error: None,
            kernel_epoch: String::new(),
            pid: None,
            instance_id: String::new(),
            task_id: String::new(),
            request_id: String::new(),
            producer: None,
            depends_on: Vec::new(),
            revision: String::new(),
            body_ref: None,
        }
    }
    pub fn failure(id: Option<Value>, code: i64, message: impl Into<String>) -> Self {
        Self {
            jsonrpc: "2.0".into(),
            id,
            method: None,
            params: Value::Null,
            result: None,
            error: Some(FileError {
                code,
                message: message.into(),
                data: None,
            }),
            kernel_epoch: String::new(),
            pid: None,
            instance_id: String::new(),
            task_id: String::new(),
            request_id: String::new(),
            producer: None,
            depends_on: Vec::new(),
            revision: String::new(),
            body_ref: None,
        }
    }
    pub fn validate_envelope(&self) -> Result<()> {
        if self.jsonrpc != "2.0" {
            return Err(KernelError::value("JSON-RPC version must be 2.0"));
        }
        if self.result.is_some() && self.error.is_some() {
            return Err(KernelError::value(
                "result and error are mutually exclusive",
            ));
        }
        if self.method.is_some() && (self.result.is_some() || self.error.is_some()) {
            return Err(KernelError::value(
                "a request cannot include result or error",
            ));
        }
        if self.method.is_none()
            && self.id.is_some()
            && self.result.is_none()
            && self.error.is_none()
        {
            return Err(KernelError::value("a response needs result or error"));
        }
        Ok(())
    }
    /// Business context is recorded. Heartbeats, credentials, and control stay on the original path.
    pub fn enters_context(&self) -> bool {
        if self.params.get("control").and_then(Value::as_bool) == Some(true) {
            return false;
        }
        match self.method.as_deref() {
            Some(
                "kernel.cancel" | "kernel.stop" | "kernel.ping" | "hello" | "session.close"
                | "stream.delta" | "secrets.set" | "kernel.events" | "kernel.snapshot"
                | "process.init" | "process.ready" | "process.launch" | "process.resolve"
                | "policy.changed" | "policy.install" | "policy.show" | "resource.request"
                | "resource.list" | "process.show" | "kernel.pollAnswer" | "process.progress",
            ) => false,
            Some("context.search" | "context.read")
                if self.params.get("view").and_then(Value::as_str) == Some("diagnostic") =>
            {
                false
            }
            Some(_) => true,
            None => self.id.is_some(),
        }
    }
    pub fn redact_secrets(&mut self) {
        let Some(object) = self.params.as_object_mut() else {
            return;
        };
        for key in ["credential", "api_key", "token", "password", "secret"] {
            if object.contains_key(key) {
                object.insert(key.into(), Value::String("[redacted]".into()));
            }
        }
    }
    pub fn encode(&self) -> Result<String> {
        serde_json::to_string(self).map_err(|error| KernelError::value(error.to_string()))
    }
    pub fn stamp(
        &mut self,
        epoch: &str,
        pid: Option<i64>,
        instance_id: &str,
        task_id: &str,
        request_id: &str,
    ) {
        self.kernel_epoch = epoch.into();
        self.pid = pid;
        self.instance_id = instance_id.into();
        self.task_id = task_id.into();
        self.request_id = request_id.into();
    }
}

pub fn decode_message(text: &str) -> Result<FileMessage> {
    let message: FileMessage = serde_json::from_str(text)
        .map_err(|error| KernelError::value(format!("Damaged message: {error}")))?;
    if message.jsonrpc != "2.0" {
        return Err(KernelError::value("JSON-RPC version must be 2.0"));
    }
    Ok(message)
}
