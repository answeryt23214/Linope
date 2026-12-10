//! Version-one host facts. Presentation remains outside the kernel.

use crate::Object;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::fmt;
use std::sync::Mutex;

pub const PROTOCOL_VERSION: u8 = 1;
pub type Result<T> = std::result::Result<T, KernelError>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct KernelError {
    pub code: String,
    pub message: String,
    #[serde(default)]
    pub details: Object,
}

impl KernelError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            details: Object::new(),
        }
    }
    pub fn value(message: impl Into<String>) -> Self {
        Self::new("ValueError", message)
    }
    pub fn runtime(message: impl Into<String>) -> Self {
        Self::new("RuntimeError", message)
    }
    pub fn permission(message: impl Into<String>) -> Self {
        Self::new("PermissionError", message)
    }
}
impl fmt::Display for KernelError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}
impl std::error::Error for KernelError {}
impl From<std::io::Error> for KernelError {
    fn from(error: std::io::Error) -> Self {
        Self::new("OSError", error.to_string())
    }
}
impl From<serde_json::Error> for KernelError {
    fn from(error: serde_json::Error) -> Self {
        Self::new("ValueError", error.to_string())
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct KernelEvent {
    pub version: u8,
    pub kind: String,
    pub seq: u64,
    pub data: Object,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub request_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub turn_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pid: Option<i64>,
}
impl KernelEvent {
    pub fn new(kind: impl Into<String>, data: Object) -> Self {
        Self {
            version: PROTOCOL_VERSION,
            kind: kind.into(),
            seq: 0,
            data,
            request_id: String::new(),
            turn_id: String::new(),
            pid: None,
        }
    }
}

pub trait EventSink: Send + Sync {
    fn emit(&self, event: KernelEvent);
}
#[derive(Default)]
pub struct NullEventSink;
impl EventSink for NullEventSink {
    fn emit(&self, _: KernelEvent) {}
}

#[derive(Default)]
pub struct CollectingEventSink(Mutex<Vec<KernelEvent>>);
impl CollectingEventSink {
    pub fn events(&self) -> Vec<KernelEvent> {
        self.0.lock().expect("event sink poisoned").clone()
    }
    pub fn take(&self) -> Vec<KernelEvent> {
        std::mem::take(&mut *self.0.lock().expect("event sink poisoned"))
    }
}
impl EventSink for CollectingEventSink {
    fn emit(&self, event: KernelEvent) {
        self.0.lock().expect("event sink poisoned").push(event);
    }
}

#[derive(Debug, Clone, Default)]
pub struct CommandResult {
    pub value: Value,
    pub error: Option<KernelError>,
}
impl CommandResult {
    pub fn ok(&self) -> bool {
        self.error.is_none()
    }
    pub fn payload(&self) -> Value {
        match &self.error {
            Some(error) => json!({"ok": false, "error": error}),
            None => json!({"ok": true, "value": self.value}),
        }
    }
}
